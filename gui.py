"""
gui.py

The Photo Locator app. Runs a small server on this computer only and opens
the interface (the web/ folder) in its own window. Photos you search with are
never uploaded anywhere: they go to this process, are matched, and deleted.

Usage:
    python gui.py                 open the app
    python gui.py --no-window     only start the server, and print its address
"""

import argparse
import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from PIL import Image, UnidentifiedImageError

import build_database as db
import locate_photo as locator

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
PHOTOS = ROOT / "data" / "mapillary"
METADATA = ROOT / "data" / "metadata"
REMOVED = ROOT / "data" / "removed"
DATABASE = ROOT / "database.json"
COORDS = ROOT / "coords.json"

MAX_UPLOAD = 60 * 1024 * 1024
UNREADABLE = "That file isn't a picture this app can read. Use a JPG, PNG, WebP or BMP."

library_lock = threading.RLock()
collect_lock = threading.Lock()
thumbnails = {}

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("font/woff2", ".woff2")


class UserError(Exception):
    """A problem worth showing to the person using the app, in plain words."""


# ── Reference photos ─────────────────────────────────────────────────────────

def read_metadata(name: str) -> dict:
    return db.read_json(METADATA / f"{Path(name).stem}_metadata.json", {}) or {}


def street_name(filename: str, metadata: dict) -> str:
    if metadata.get("landmark"):
        return metadata["landmark"].replace("_", " ")
    stem = Path(filename).stem
    return re.sub(r"_\d+$", "", stem).replace("_", " ").strip() or stem


def describe_photo(path: Path, coords: dict) -> dict:
    metadata = read_metadata(path.name)
    lat, lon = db.find_coords_for_image(path, coords)
    return {
        "filename": path.name,
        "street": street_name(path.name, metadata),
        "city": metadata.get("city") or "",
        "capturedAt": metadata.get("captured_at"),
        "lat": lat,
        "lon": lon,
    }


def library() -> list:
    coords = db.read_json(COORDS, {}) or {}
    return [describe_photo(p, coords) for p in db.list_photos(PHOTOS)]


def photo_path(name: str) -> Path:
    """A reference photo by name, refusing anything outside the folder."""
    path = PHOTOS / name
    if path.name != name or path.suffix.lower() not in db.VALID_EXTENSIONS:
        raise UserError("That photo is not in the reference folder.")
    return path


def existing_photo(name: str) -> Path:
    path = photo_path(name)
    if not path.is_file():
        raise UserError("That photo is no longer in the reference folder.")
    return path


def ensure_index(progress=None) -> list:
    """The database, brought up to date first if photos were added, moved or removed."""
    with library_lock:
        located = {
            (p["filename"], (PHOTOS / p["filename"]).stat().st_size, p["lat"], p["lon"])
            for p in library() if p["lat"] is not None
        }
        if not located:
            return []
        database = db.read_json(DATABASE, []) or []
        indexed = {(e["filename"], e.get("size"), e["lat"], e["lon"]) for e in database}
        if located != indexed:
            database, _ = db.build_database(str(PHOTOS), str(DATABASE), str(COORDS), progress=progress)
        return database


def gps_from_photo(image: Image.Image):
    """Coordinates the camera stored in the file, or None."""
    try:
        gps = image.getexif().get_ifd(0x8825)
        lat, lon = (float(d) + float(m) / 60 + float(s) / 3600 for d, m, s in (gps[2], gps[4]))
        lat, lon = (-lat if gps.get(1) == "S" else lat), (-lon if gps.get(3) == "W" else lon)
        if (lat or lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pass
    return None


def open_upload(body: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(body))
        image.load()
        return image
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise UserError(UNREADABLE)


def set_location(name: str, lat: float, lon: float, landmark="", city="") -> dict:
    path = existing_photo(name)
    with library_lock:
        metadata = read_metadata(name)
        metadata.update(filename=name, latitude=lat, longitude=lon)
        if landmark:
            metadata["landmark"] = landmark
        if city:
            metadata["city"] = city
        db.write_json(METADATA / f"{path.stem}_metadata.json", metadata, indent=2)
        coords = db.read_json(COORDS, {}) or {}
        coords[path.stem] = {"lat": lat, "lon": lon}
        db.write_json(COORDS, coords, indent=2)
        return describe_photo(path, coords)


def name_and_set_location(name: str, lat: float, lon: float) -> dict:
    """Save coordinates, with the street name looked up when the internet allows."""
    from main import get_location_details

    landmark, city, _, _ = get_location_details(lat, lon)
    landmark = "" if landmark == "unknown_location" else landmark.replace("_", " ")
    return set_location(name, lat, lon, landmark, city)


def add_photo(name: str, body: bytes) -> dict:
    image = open_upload(body)
    stem = re.sub(r"[^\w\- ]+", "_", Path(name).stem).strip() or "photo"
    suffix = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "BMP": ".bmp"}.get(image.format)
    if not suffix:
        raise UserError(UNREADABLE)
    with library_lock:
        PHOTOS.mkdir(parents=True, exist_ok=True)
        # Names must be unused by photos and by leftover coordinates, which are found by name.
        coords = db.read_json(COORDS, {}) or {}
        used = {p.stem for p in db.list_photos(PHOTOS)} | set(coords)
        used |= {p.name[: -len("_metadata.json")] for p in METADATA.glob("*_metadata.json")}
        unique, n = stem, 2
        while unique in used:
            unique, n = f"{stem} {n}", n + 1
        path = PHOTOS / (unique + suffix)
        path.write_bytes(body)
    gps = gps_from_photo(image)
    return name_and_set_location(path.name, *gps) if gps else describe_photo(path, {})


def move_photo(name: str, restore: bool):
    """Removing only moves the picture and its metadata to data/removed, so it can be undone."""
    photo_path(name)
    meta = f"{Path(name).stem}_metadata.json"
    with library_lock:
        for home, filename in ((PHOTOS, name), (METADATA, meta)):
            source, target = (REMOVED, home) if restore else (home, REMOVED)
            if (source / filename).is_file():
                target.mkdir(parents=True, exist_ok=True)
                os.replace(source / filename, target / filename)


def thumbnail(path: Path) -> bytes:
    key = (path.name, path.stat().st_mtime_ns)
    if key not in thumbnails:
        image = db.open_photo(path)
        image.thumbnail((480, 480))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=82)
        thumbnails[key] = out.getvalue()
    return thumbnails[key]


# ── Long jobs, sent to the page one JSON line at a time ──────────────────────

def locate_job(body: bytes, candidates: int, send):
    image = open_upload(body)
    if not any(p["lat"] is not None for p in library()):
        raise UserError("There are no reference photos to compare with yet. Collect some first.")
    database = ensure_index(lambda done, total, name: send({"type": "indexing", "done": done, "total": total}))
    names = {p["filename"]: p for p in library()}

    handle, temporary = tempfile.mkstemp(suffix="." + (image.format or "jpg").lower())
    events = None
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(body)
        events = locator.search(temporary, database, DATABASE, candidates, images_dir=PHOTOS)
        for event in events:
            for item in event.get("candidates") or event.get("ranked") or [event]:
                known = names.get(item["filename"], {})
                item.update({k: known.get(k) for k in ("street", "city", "capturedAt")})
            if event["type"] == "result":
                event["librarySize"] = len(database)
            send(event)
    finally:
        if events:
            events.close()
        os.unlink(temporary)


def collect_job(place: str, count: int, send):
    from main import build_coords_json, download_images_from_place

    if not collect_lock.acquire(blocking=False):
        raise UserError("Photos are already being collected. Wait for that to finish, or stop it.")
    failures, disconnected = [], threading.Event()

    def try_send(event):
        try:
            send(event)
        except OSError:
            disconnected.set()

    def still_there():
        try_send({"type": "searching"})
        return disconnected.is_set()

    try:
        found = download_images_from_place(
            place, count, output_dir=str(PHOTOS),
            on_photo=lambda m: try_send({"type": "photo", "street": m["landmark"]}),
            on_error=failures.append,
            should_stop=still_there,
        )
        if failures:
            raise UserError(failures[0])
        if found:
            build_coords_json(str(PHOTOS), str(METADATA), str(COORDS), verbose=False)
            ensure_index(lambda done, total, name: try_send({"type": "indexing", "done": done, "total": total}))
        try_send({"type": "done", "found": len(found)})
    finally:
        collect_lock.release()


# ── Server ───────────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    server_version = "PhotoLocator"

    def log_message(self, *args):
        pass

    def reply(self, status, body, content_type="application/json", cache="no-store"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            self.close_connection = True
            raise UserError("That file is over 60 MB. Use a smaller copy.")
        return self.rfile.read(length)

    def json_body(self) -> dict:
        data = json.loads(self.body() or b"{}")
        return data if isinstance(data, dict) else {}

    def stream(self, job, *args):
        """Run a job, sending each event as one line. A closed page stops the job."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        def send(event):
            self.wfile.write(json.dumps(event).encode() + b"\n")
            self.wfile.flush()

        try:
            job(*args, send)
        except OSError as error:
            if not isinstance(error, ConnectionError):
                self.report(send, error)
        except Exception as error:
            self.report(send, error)

    def report(self, send, error):
        try:
            send({"type": "error", "message": explain(error)})
        except OSError:
            pass

    def allowed(self) -> bool:
        """Only this app's own page may talk to the server, not other websites."""
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (not origin or urlsplit(origin).netloc in hosts)

    def handle_request(self):
        if not self.allowed():
            return self.reply(403, {"error": "Not allowed."})
        url = urlsplit(self.path)
        parts = [unquote(p) for p in url.path.strip("/").split("/") if p]
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            self.route(self.command, parts, query)
        except ConnectionError:
            pass
        except Exception as error:
            self.reply(400 if isinstance(error, (UserError, ValueError)) else 500, {"error": explain(error)})

    do_GET = do_POST = do_PUT = do_DELETE = handle_request

    def route(self, method, parts, query):
        if parts[:1] != ["api"]:
            return self.static(parts) if method == "GET" else self.reply(404, {"error": "Not found."})
        call = (method, *parts[1:2], len(parts))
        name = parts[2] if len(parts) > 2 else ""

        if call == ("GET", "library", 2):
            return self.reply(200, {"photos": library()})
        if call == ("POST", "locate", 2):
            return self.stream(locate_job, self.body(), min(50, max(1, int(query.get("candidates", 5)))))
        if call == ("POST", "collect", 2):
            data = self.json_body()
            place = str(data.get("place", "")).strip()
            if not place:
                raise UserError("Type a city to collect from.")
            return self.stream(collect_job, place, min(100, max(1, int(data.get("count", 10)))))
        if call == ("POST", "photos", 2):
            return self.reply(200, add_photo(query.get("name", "photo"), self.body()))
        if call == ("GET", "photos", 3):
            path = existing_photo(name)
            if "thumb" in query:
                return self.reply(200, thumbnail(path), "image/jpeg")
            return self.reply(200, path.read_bytes(), mimetypes.guess_type(path.name)[0] or "image/jpeg")
        if call == ("PUT", "photos", 3):
            data = self.json_body()
            lat, lon = float(data["lat"]), float(data["lon"])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise UserError("Those coordinates are not on the map.")
            return self.reply(200, name_and_set_location(name, lat, lon))
        if call == ("DELETE", "photos", 3) or (call == ("POST", "photos", 4) and parts[3] == "restore"):
            move_photo(name, restore=method == "POST")
            return self.reply(200, {"photos": library()})
        self.reply(404, {"error": "Not found."})

    def static(self, parts):
        path = (WEB / Path(*parts)).resolve() if parts else WEB / "index.html"
        if WEB not in path.parents or not path.is_file():
            return self.reply(404, b"Not found", "text/plain")
        self.reply(200, path.read_bytes(), mimetypes.guess_type(path.name)[0] or "application/octet-stream", "no-cache")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows this option would let two copies share one port.
    allow_reuse_address = sys.platform != "win32"


def explain(error: Exception) -> str:
    if isinstance(error, UserError):
        return str(error)
    print(f"{type(error).__name__}: {error}", file=sys.stderr)
    if isinstance(error, ModuleNotFoundError):
        return f"The Python package \u201c{error.name}\u201d is missing. Run: pip install -r requirements.txt"
    if "urlopen" in str(error):
        return "The matching models could not be downloaded. Connect to the internet and try again."
    return f"Something went wrong: {error}"


def warm_up():
    """Load the models while the person is choosing a photo, so the first search is quicker."""
    try:
        db.load_embedding_model()
        locator.load_matcher(locator.pick_device())
    except Exception as error:
        explain(error)


def open_window(url: str):
    """A window without browser buttons where Edge or Chrome is installed, else a browser tab."""
    folders = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    options = [Path(f) / p for f in folders if f for p in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe")]
    options += [Path(p) for p in (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    )]
    options += [Path(p) for p in map(shutil.which, ("google-chrome", "chromium", "microsoft-edge")) if p]
    for browser in options:
        if browser.is_file():
            try:
                subprocess.Popen([str(browser), f"--app={url}", "--window-size=1440,920"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except OSError:
                continue
    webbrowser.open(url)


def main():
    parser = argparse.ArgumentParser(description="Open the Photo Locator app")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-window", action="store_true", help="Start the server without opening a window")
    args = parser.parse_args()

    os.chdir(ROOT)
    try:
        server = Server(("127.0.0.1", args.port), Handler)
    except OSError:
        server = Server(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}/"

    threading.Thread(target=warm_up, daemon=True).start()
    print(f"Photo Locator is running at {url}")
    print("Close this window or press Ctrl+C to quit.")
    if not args.no_window:
        open_window(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
