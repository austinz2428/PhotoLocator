"""
locate_photo.py

Given a query photo, this finds where it was taken by:

  STAGE 1 - RETRIEVAL (fast, coarse):
    Compares the query's visual "fingerprint" against every photo in your
    database using cosine similarity. Returns the top-N most visually
    similar candidates. This is fast but can be fooled by two different
    places that just happen to look similar (e.g. two brick houses).

  STAGE 2 - VERIFICATION (slower, precise):
    Runs SuperPoint + LightGlue keypoint matching between the query and
    each of the top-N candidates from Stage 1, then keeps only the matches
    that fit one consistent camera movement (epipolar geometry, RANSAC).
    Two photos of different places produce scattered matches that fail this
    test, so the count that survives says how sure the answer is.

  FINAL ANSWER:
    The candidate with the most verified keypoint matches wins, and its
    coordinates are returned as the predicted location.

Usage:
    python locate_photo.py --query my_photo.jpg --database database.json --candidates 5
"""

import argparse
import threading
from pathlib import Path

import numpy as np

from build_database import (
    get_fingerprint,
    list_photos,
    load_embedding_model,
    open_photo,
    read_json,
    resolve_photo_path,
)

# Verified matches needed before calling it a match. Measured with 21 Mapillary
# photos taken 0-49 m from the reference photos: 13 scored 90 or more on the
# right street, 3 scored 46-66, and 5 (mostly facing another way) found nothing.
# A wrong street never scored above 71.
STRONG_MATCHES = 90
POSSIBLE_MATCHES = 45
MAX_KEYPOINTS = 2048
MAX_SIDE = 1600

_matchers = {}
_reference_features = {}
_engine_lock = threading.Lock()


def confidence(matches: int) -> str:
    if matches >= STRONG_MATCHES:
        return "strong"
    return "possible" if matches >= POSSIBLE_MATCHES else "none"


def rank_by_similarity(query_fingerprint, database: list) -> list:
    """Every entry as (cosine similarity, entry), most similar first."""
    query = np.asarray(query_fingerprint, dtype=np.float32)
    bank = np.asarray([e["fingerprint"] for e in database], dtype=np.float32)
    scores = bank @ query / (np.linalg.norm(bank, axis=1) * np.linalg.norm(query) + 1e-8)
    return [(float(scores[i]), database[i]) for i in np.argsort(-scores)]


def pick_device(device=None) -> str:
    if device:
        return device
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


def load_matcher(device: str):
    """SuperPoint and LightGlue, loaded once and kept for later searches."""
    if device not in _matchers:
        from lightglue import LightGlue, SuperPoint

        _matchers[device] = (
            SuperPoint(max_num_keypoints=MAX_KEYPOINTS).eval().to(device),
            LightGlue(features="superpoint").eval().to(device),
        )
    return _matchers[device]


def extract_features(image_path, device: str):
    """Keypoints for one photo, plus the size of the image they were measured in."""
    import torch

    image = open_photo(image_path)
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    tensor = torch.from_numpy(np.array(image)).permute(2, 0, 1).float().div(255).to(device)
    extractor, _ = load_matcher(device)
    with torch.inference_mode():
        return extractor.extract(tensor), image.size


def reference_features(image_path: Path, device: str):
    """Same as extract_features, remembered between searches."""
    stat = image_path.stat()
    key = (str(image_path), stat.st_mtime_ns, stat.st_size, device)
    if key not in _reference_features:
        if len(_reference_features) >= 300:
            _reference_features.pop(next(iter(_reference_features)))
        _reference_features[key] = extract_features(image_path, device)
    return _reference_features[key]


def keep_consistent_matches(points0: np.ndarray, points1: np.ndarray) -> np.ndarray:
    """Mask of the matches that agree on one camera movement between the photos."""
    if len(points0) < 8:
        return np.zeros(len(points0), dtype=bool)
    import cv2

    cv2.setRNGSeed(0)
    _, mask = cv2.findFundamentalMat(points0, points1, cv2.USAC_MAGSAC, 2.0, 0.999, 5000)
    if mask is None:
        return np.zeros(len(points0), dtype=bool)
    return mask.ravel().astype(bool)


def fixed_to_camera(points0: np.ndarray, points1: np.ndarray) -> np.ndarray:
    """
    Mask of matches that belong to the camera, not the street: dashcam
    timestamps, logos and the car's own hood. They sit in exactly the same
    spot near the top or bottom edge of every photo from that camera, so two
    unrelated streets would otherwise "match". Points are 0-1 positions.
    """
    still = np.abs(points0 - points1).max(axis=1) < 0.006
    y = points0[:, 1]
    return still & ((y < 0.08) | (y > 0.86))


def match_photos(query, reference, device: str) -> dict:
    """Match two extract_features results. Lines are 0-1 positions, best first."""
    import torch
    from lightglue.utils import rbd

    (features0, size0), (features1, size1) = query, reference
    _, matcher = load_matcher(device)
    with torch.inference_mode():
        out = rbd(matcher({"image0": features0, "image1": features1}))
    pairs = out["matches"].cpu().numpy()
    scores = out["scores"].cpu().numpy()
    points0 = features0["keypoints"][0].cpu().numpy()[pairs[:, 0]]
    points1 = features1["keypoints"][0].cpu().numpy()[pairs[:, 1]]

    street = ~fixed_to_camera(points0 / size0, points1 / size1)
    points0, points1, scores = points0[street], points1[street], scores[street]
    keep = keep_consistent_matches(points0, points1)
    order = np.argsort(-scores[keep])
    lines = np.hstack([points0[keep] / size0, points1[keep] / size1])[order]
    return {
        "raw_matches": int(len(pairs)),
        "keypoint_matches": int(keep.sum()),
        "lines": np.round(lines, 4).tolist(),
    }


def search(query_image_path, database: list, database_file, top_n=5, device=None, images_dir=None):
    """
    Run both stages, yielding progress as it happens:
      {"type": "candidates", "candidates": [...]}   after stage 1
      {"type": "verified", ...one candidate...}     after each stage 2 comparison
      {"type": "result", "ranked": [...]}           best first
    """
    device = pick_device(device)
    with _engine_lock:
        usable = [(resolve_photo_path(e, database_file, images_dir), e) for e in database]
        paths = {e["filename"]: p for p, e in usable if p}
        entries = [e for p, e in usable if p]
        if not entries:
            raise ValueError(
                "None of the photos in the database could be found on this computer. "
                "Rebuild it with: python build_database.py"
            )

        fingerprint = get_fingerprint(*load_embedding_model(), query_image_path)
        candidates = [
            {"filename": e["filename"], "lat": e["lat"], "lon": e["lon"], "similarity_score": score}
            for score, e in rank_by_similarity(fingerprint, entries)[:max(1, top_n)]
        ]
        yield {"type": "candidates", "candidates": candidates}

        query = extract_features(query_image_path, device)
        verified = []
        for candidate in candidates:
            reference = reference_features(paths[candidate["filename"]], device)
            item = {**candidate, **match_photos(query, reference, device)}
            item["confidence"] = confidence(item["keypoint_matches"])
            verified.append(item)
            yield {"type": "verified", **item}

        verified.sort(key=lambda c: (c["keypoint_matches"], c["similarity_score"]), reverse=True)
        yield {"type": "result", "ranked": verified}


def check_mapillary_has_pictures(mapillary_dir: str = "data/mapillary") -> bool:
    """Check if the mapillary folder exists and contains at least one picture."""
    return bool(list_photos(mapillary_dir))


def locate_photo(query_image_path: str, database_file: str, top_n: int = 5, device: str = None, mapillary_dir: str = "data/mapillary"):
    """Search and print a report. Returns the best candidate, or None for an empty database."""
    if not Path(query_image_path).is_file():
        raise FileNotFoundError(f"No photo at '{query_image_path}'.")
    if not check_mapillary_has_pictures(mapillary_dir):
        raise ValueError(
            f"Cannot locate photo: No pictures found in '{mapillary_dir}'. "
            f"There must be at least one picture in the mapillary folder."
        )
    if not Path(database_file).is_file():
        raise FileNotFoundError(f"No database at '{database_file}'. Run build_database.py first.")
    database = read_json(database_file)
    if not database:
        print("Database is empty. Run build_database.py first.")
        return None

    print("Stage 1: Retrieving visually similar candidates...")
    best = None
    for event in search(query_image_path, database, database_file, top_n, device, mapillary_dir):
        if event["type"] == "candidates":
            print(f"  Top {len(event['candidates'])} candidate(s) by visual similarity:")
            for rank, c in enumerate(event["candidates"], 1):
                print(f"    {rank}. {c['filename']}  (similarity: {c['similarity_score']:.3f})")
            print("\nStage 2: Verifying candidates with keypoint matching (LightGlue)...")
        elif event["type"] == "verified":
            print(f"  {event['filename']}: {event['keypoint_matches']} verified keypoint matches "
                  f"({event['raw_matches']} before the geometry check)")
        else:
            best = event["ranked"][0]

    print("\n" + "=" * 60)
    print("PREDICTED LOCATION" if best["confidence"] != "none" else "NO MATCH -- CLOSEST PHOTO")
    print("=" * 60)
    print(f"  Best match:        {best['filename']}")
    print(f"  Coordinates:       ({best['lat']:.6f}, {best['lon']:.6f})")
    print(f"  Visual similarity: {best['similarity_score']:.3f}")
    print(f"  Keypoint matches:  {best['keypoint_matches']}")
    print(f"  Map:               https://www.google.com/maps?q={best['lat']},{best['lon']}")

    if best["confidence"] == "possible":
        print("\n  Note: few matching points. Compare the photos before trusting this.")
    elif best["confidence"] == "none":
        print("\n  Note: too few points line up. The database probably does not")
        print("  contain this location yet.")
    return best


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Predict a photo's location using your reference database")
    parser.add_argument("--query", "-q", required=True, help="Path to the photo to locate")
    parser.add_argument("--database", "-d", default="database.json", help="Path to database.json")
    parser.add_argument("--candidates", "-c", type=int, default=5, help="How many candidates to verify with LightGlue")
    parser.add_argument("--device", default=None, help="cuda, cpu, or leave blank to auto-detect")

    args = parser.parse_args()
    try:
        locate_photo(args.query, args.database, args.candidates, args.device)
    except (FileNotFoundError, ValueError) as error:
        raise SystemExit(f"Error: {error}")
