"""Fast checks that need no model downloads. Run: python -m unittest discover tests"""

import http.client
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build_database as db
import gui
import locate_photo as locator


def picture(gps=None) -> bytes:
    image, out = Image.new("RGB", (64, 36), "gray"), io.BytesIO()
    exif = Image.Exif()
    if gps:
        exif[0x8825] = gps
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


class Matching(unittest.TestCase):
    def test_dashcam_text_is_ignored_but_street_points_are_kept(self):
        before = np.array([[.2, .97], [.5, .5], [.4, .96]])
        after = np.array([[.2, .97], [.5, .5], [.6, .90]])
        self.assertEqual(locator.fixed_to_camera(before, after).tolist(), [True, False, False])

    def test_random_matches_mostly_fail_the_geometry_check(self):
        rng = np.random.default_rng(1)
        a, b = rng.uniform(0, 1000, (2, 100, 2)).astype(np.float32)
        self.assertLess(locator.keep_consistent_matches(a, b).sum(), locator.POSSIBLE_MATCHES)

    def test_ranking_and_confidence(self):
        entries = [{"fingerprint": [0, 1]}, {"fingerprint": [2, 0]}]
        self.assertIs(locator.rank_by_similarity([1, 0], entries)[0][1], entries[1])
        self.assertEqual([locator.confidence(n) for n in (0, 45, 90)], ["none", "possible", "strong"])


class Paths(unittest.TestCase):
    def test_database_from_another_computer_still_finds_its_photos(self):
        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / "data" / "mapillary" / "A_1.jpg"
            photo.parent.mkdir(parents=True)
            photo.write_bytes(picture())
            database = Path(folder) / "database.json"
            old = {"filename": "A_1.jpg", "path": "/Users/someone/PhotoLocator/data/mapillary/A_1.jpg"}
            self.assertEqual(db.resolve_photo_path(old, database), photo.resolve())
            self.assertEqual(db.portable_path(photo, database), "data/mapillary/A_1.jpg")


class App(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = root = Path(folder.name)
        places = dict(PHOTOS=root / "photos", METADATA=root / "metadata", REMOVED=root / "removed",
                      COORDS=root / "coords.json", DATABASE=root / "database.json")
        for patch in (mock.patch.multiple(gui, **places),
                      mock.patch("main.get_location_details", return_value=("Main_Street", "Troy", "", {}))):
            patch.start()
            self.addCleanup(patch.stop)
        self.server = gui.Server(("127.0.0.1", 0), gui.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def test_add_place_remove_and_undo(self):
        status, body = self.call("POST", "/api/photos?name=corner.jpg", picture())
        self.assertEqual((status, json.loads(body)["lat"]), (200, None))
        _, body = self.call("PUT", "/api/photos/corner.jpg", json.dumps({"lat": 42.5, "lon": -83.1}))
        self.assertEqual((json.loads(body)["street"], json.loads(body)["lat"]), ("Main Street", 42.5))
        _, body = self.call("DELETE", "/api/photos/corner.jpg")
        self.assertEqual(json.loads(body)["photos"], [])
        _, body = self.call("POST", "/api/photos/corner.jpg/restore")
        self.assertEqual(json.loads(body)["photos"][0]["lat"], 42.5)

    def test_location_is_read_from_the_photo(self):
        gps = {1: "N", 2: (42.0, 30.0, 0.0), 3: "W", 4: (83.0, 6.0, 0.0)}
        _, body = self.call("POST", "/api/photos?name=phone.jpg", picture(gps))
        self.assertAlmostEqual(json.loads(body)["lat"], 42.5)
        self.assertAlmostEqual(json.loads(body)["lon"], -83.1)

    def test_unreadable_files_are_refused(self):
        status, body = self.call("POST", "/api/photos?name=a.jpg", b"not a picture")
        self.assertEqual((status, json.loads(body)["error"]), (400, gui.UNREADABLE))

    def test_other_websites_and_folders_are_refused(self):
        self.assertEqual(self.call("GET", "/api/library", Host="evil.example")[0], 403)
        self.assertEqual(self.call("DELETE", "/api/photos/a.jpg", Origin="http://evil.example")[0], 403)
        self.assertEqual(self.call("GET", "/..%2Fgui.py")[0], 404)
        self.assertEqual(self.call("GET", "/api/photos/..%2Fcoords.json")[0], 400)


if __name__ == "__main__":
    unittest.main()
