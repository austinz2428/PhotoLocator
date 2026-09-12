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
    each of the top-N candidates from Stage 1. Counts how many actual
    physical points line up. A high match count means the photos likely
    show the exact same real-world location, not just a similar-looking one.

  FINAL ANSWER:
    The candidate with the most verified keypoint matches wins, and its
    coordinates are returned as the predicted location.

Usage:
    python locate_photo.py --query my_photo.jpg --database database.json --candidates 5
"""

import argparse
import json
from pathlib import Path

import torch
import numpy as np

from build_database import load_embedding_model, get_fingerprint

from lightglue import LightGlue, SuperPoint
from lightglue.utils import load_image, rbd


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-8))


def stage1_retrieve_candidates(query_image_path: str, database: list, top_n: int):
    """Fast pass: rank every database entry by embedding similarity to the query."""
    print("Stage 1: Retrieving visually similar candidates...")
    embed_model, embed_transform = load_embedding_model()
    query_fingerprint = np.array(get_fingerprint(embed_model, embed_transform, query_image_path))

    scored = []
    for entry in database:
        score = cosine_similarity(query_fingerprint, np.array(entry["fingerprint"]))
        scored.append((score, entry))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_candidates = scored[:top_n]

    print(f"  Top {len(top_candidates)} candidate(s) by visual similarity:")
    for rank, (score, entry) in enumerate(top_candidates, 1):
        print(f"    {rank}. {entry['filename']}  (similarity: {score:.3f})")

    return top_candidates


def stage2_verify_with_keypoints(query_image_path: str, candidates: list, device: str):
    """Precise pass: run LightGlue between the query and each candidate."""
    print("\nStage 2: Verifying candidates with keypoint matching (LightGlue)...")

    extractor = SuperPoint(max_num_keypoints=2048).eval().to(device)
    matcher = LightGlue(features="superpoint").eval().to(device)

    query_image = load_image(query_image_path).to(device)
    query_feats = extractor.extract(query_image)

    verified = []

    for similarity_score, entry in candidates:
        candidate_image = load_image(entry["path"]).to(device)
        candidate_feats = extractor.extract(candidate_image)

        matches01 = matcher({"image0": query_feats, "image1": candidate_feats})
        feats0, feats1, matches01 = [rbd(x) for x in (query_feats, candidate_feats, matches01)]
        matches = matches01["matches"]

        num_matches = len(matches)
        print(f"  {entry['filename']}: {num_matches} verified keypoint matches")

        verified.append({
            "filename": entry["filename"],
            "lat": entry["lat"],
            "lon": entry["lon"],
            "similarity_score": similarity_score,
            "keypoint_matches": num_matches,
        })

    return verified


def check_mapillary_has_pictures(mapillary_dir: str = "data/mapillary") -> bool:
    """Check if the mapillary folder exists and contains at least one picture."""
    path = Path(mapillary_dir)
    if not path.exists() or not path.is_dir():
        return False
    valid_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    return any(p.is_file() and p.suffix.lower() in valid_exts for p in path.iterdir())


def locate_photo(query_image_path: str, database_file: str, top_n: int = 5, device: str = None, mapillary_dir: str = "data/mapillary"):
    if not check_mapillary_has_pictures(mapillary_dir):
        raise ValueError(
            f"Cannot locate photo: No pictures found in '{mapillary_dir}'. "
            f"There must be at least one picture in the mapillary folder."
        )

    with open(database_file) as f:
        database = json.load(f)

    if not database:
        print("Database is empty. Run build_database.py first.")
        return None

    if device is None:
        device = "cuda" if torch.cuda.is_available() else "cpu"

    # Stage 1: fast retrieval
    candidates = stage1_retrieve_candidates(query_image_path, database, top_n)

    # Stage 2: precise verification
    verified = stage2_verify_with_keypoints(query_image_path, candidates, device)

    # Final ranking: keypoint matches are the stronger signal, so rank by that first
    verified.sort(key=lambda x: x["keypoint_matches"], reverse=True)
    best = verified[0]

    maps_url = f"https://www.google.com/maps?q={best['lat']},{best['lon']}"

    print("\n" + "=" * 60)
    print("PREDICTED LOCATION")
    print("=" * 60)
    print(f"  Best match:        {best['filename']}")
    print(f"  Coordinates:       ({best['lat']:.6f}, {best['lon']:.6f})")
    print(f"  Visual similarity: {best['similarity_score']:.3f}")
    print(f"  Keypoint matches:  {best['keypoint_matches']}")
    print(f"  Map:               {maps_url}")

    if best["keypoint_matches"] < 20:
        print("\n  Note: low keypoint match count -- this prediction has low")
        print("  confidence. The database may not contain this location yet.")

    return best


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Predict a photo's location using your reference database")
    parser.add_argument("--query", "-q", required=True, help="Path to the photo to locate")
    parser.add_argument("--database", "-d", default="database.json", help="Path to database.json")
    parser.add_argument("--candidates", "-c", type=int, default=5, help="How many candidates to verify with LightGlue")
    parser.add_argument("--device", default=None, help="cuda, cpu, or leave blank to auto-detect")

    args = parser.parse_args()
    locate_photo(args.query, args.database, args.candidates, args.device)
