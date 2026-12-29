"""
build_database.py

Scans a folder of reference photos (with known coordinates) and builds a
searchable database: each photo gets a visual "fingerprint" (embedding)
computed with a pretrained CNN, stored alongside its lat/lon.

This is the "learning" step -- run it once, then again whenever you add
new reference photos. Photos that are already in the database and have not
changed keep their fingerprint, so re-running is quick.

Usage:
    python build_database.py --images data/mapillary --output database.json
"""

import argparse
import json
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VALID_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

# Windows terminals can't show every character a filename may hold (macOS puts a
# special space in screenshot names). Print a "?" for those instead of crashing.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="replace")

_embedding = None
_embedding_lock = threading.Lock()


def load_embedding_model():
    """
    Pretrained ResNet18 with its classifier head removed, so it outputs a
    512-number visual fingerprint instead of a class label. Downloads
    weights automatically the first time (needs internet), then stays loaded.
    """
    global _embedding
    with _embedding_lock:
        if _embedding is None:
            import torch
            from torchvision.models import resnet18, ResNet18_Weights

            weights = ResNet18_Weights.DEFAULT
            model = resnet18(weights=weights)
            model.fc = torch.nn.Identity()
            model.eval()
            _embedding = (model, weights.transforms())
    return _embedding


def open_photo(image_path):
    """Open a photo the way a person sees it: phone rotation applied, RGB."""
    from PIL import Image, ImageOps

    with Image.open(image_path) as img:
        return ImageOps.exif_transpose(img).convert("RGB")


def get_fingerprint(model, transform, image_path):
    import torch

    tensor = transform(open_photo(image_path)).unsqueeze(0)
    with torch.inference_mode():
        features = model(tensor)
    return features.squeeze(0).tolist()


def list_photos(images_dir) -> list:
    """Every picture directly inside a folder, sorted by name."""
    folder = Path(images_dir)
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VALID_EXTENSIONS)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data, **kwargs):
    """Write through a temporary file, so a crash never leaves a half-written one."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(data, f, **kwargs)
    os.replace(temporary, path)


def metadata_files_for(image_path: Path) -> list:
    name = f"{image_path.stem}_metadata.json"
    return [
        image_path.parent.parent / "metadata" / name,
        image_path.parent / "metadata" / name,
        image_path.with_name(name),
        ROOT / "data" / "metadata" / name,
    ]


def find_coords_for_image(image_path: Path, coords_lookup: dict):
    """
    Looks up lat/lon for an image. Supports multiple sources:
      1. An entry in coords.json (pano_id -> {lat, lon})
      2. A metadata JSON file in data/metadata/
      3. A metadata JSON file next to the image (legacy fallback)
    """
    sources = [coords_lookup.get(image_path.stem)]
    sources += [read_json(f) for f in metadata_files_for(image_path)]
    for data in sources:
        if not isinstance(data, dict):
            continue
        lat = data.get("latitude", data.get("lat"))
        lon = data.get("longitude", data.get("lon"))
        if lat is not None and lon is not None:
            return float(lat), float(lon)
    return None, None


def portable_path(image_path: Path, output_file: Path) -> str:
    """Path relative to the database when possible, so the folder can move between computers."""
    try:
        return Path(image_path).resolve().relative_to(Path(output_file).resolve().parent).as_posix()
    except ValueError:
        return str(Path(image_path).resolve())


def resolve_photo_path(entry: dict, database_file, images_dir=None):
    """
    Find the picture a database entry refers to on this computer. Older
    databases stored absolute paths from whichever machine built them, so
    fall back to looking the filename up in the reference folder.
    """
    base = Path(database_file).resolve().parent
    options = [base / entry.get("path", entry["filename"])]
    if images_dir:
        options.append(Path(images_dir) / entry["filename"])
    options += [base / "data" / "mapillary" / entry["filename"], ROOT / "data" / "mapillary" / entry["filename"]]
    return next((p for p in options if p.is_file()), None)


def build_database(images_dir: str, output_file: str, coords_file: str = None, rebuild=False, progress=None):
    """
    Index every located photo in images_dir. Returns (database, skipped names).
    progress(done, total, filename) is called after each photo.
    """
    images_path = Path(images_dir)
    if not images_path.exists():
        raise FileNotFoundError(f"Image folder not found: {images_dir}")

    if not (coords_file and Path(coords_file).exists()):
        coords_file = "coords.json"
    coords_lookup = read_json(coords_file, {}) or {}

    image_files = list_photos(images_path)
    if not image_files:
        raise ValueError(
            f"Cannot build database: No pictures found in '{images_dir}'. "
            f"There must be at least one picture in the folder to build the database."
        )

    previous = {} if rebuild else {e["filename"]: e for e in read_json(output_file, []) or []}
    database, skipped, computed = [], [], 0

    print(f"Processing {len(image_files)} image(s)...")
    for i, image_path in enumerate(image_files, 1):
        lat, lon = find_coords_for_image(image_path, coords_lookup)
        if lat is None or lon is None:
            skipped.append(image_path.name)
        else:
            size = image_path.stat().st_size
            old = previous.get(image_path.name)
            if old and old.get("size") == size and old.get("fingerprint"):
                fingerprint = old["fingerprint"]
            else:
                try:
                    fingerprint = get_fingerprint(*load_embedding_model(), image_path)
                except OSError as e:
                    print(f"  Could not read {image_path.name}: {e}")
                    skipped.append(image_path.name)
                    continue
                computed += 1
            database.append({
                "filename": image_path.name,
                "path": portable_path(image_path, output_file),
                "size": size,
                "lat": lat,
                "lon": lon,
                "fingerprint": fingerprint,
            })
            print(f"  [{i}/{len(image_files)}] {image_path.name} -> ({lat:.6f}, {lon:.6f})")
        if progress:
            progress(i, len(image_files), image_path.name)

    write_json(output_file, database)

    print(f"\nDatabase saved to {output_file}")
    print(f"  Indexed: {len(database)} image(s), {computed} new or changed")
    if skipped:
        print(f"  Skipped (no coordinates found): {len(skipped)}")
        for name in skipped[:10]:
            print(f"    - {name}")
    return database, skipped


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build a visual-similarity location database")
    parser.add_argument("--images", "-i", default="data/mapillary", help="Folder of reference .jpg photos")
    parser.add_argument("--output", "-o", default="database.json", help="Where to save the database")
    parser.add_argument("--coords", "-c", default="coords.json", help="Optional coords.json fallback")
    parser.add_argument("--rebuild", action="store_true", help="Recompute every fingerprint from scratch")

    args = parser.parse_args()
    build_database(args.images, args.output, args.coords, rebuild=args.rebuild)
