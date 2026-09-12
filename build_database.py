"""
build_database.py

Scans a folder of reference photos (with known coordinates) and builds a
searchable database: each photo gets a visual "fingerprint" (embedding)
computed with a pretrained CNN, stored alongside its lat/lon.

This is the "learning" step -- run it once, then again whenever you add
new reference photos.

Usage:
    python build_database.py --images data/mapillary --output database.json
"""

import argparse
import json
from pathlib import Path

import torch
from torchvision.models import resnet18, ResNet18_Weights
from PIL import Image


def load_embedding_model():
    """
    Pretrained ResNet18 with its classifier head removed, so it outputs a
    512-number visual fingerprint instead of a class label. Downloads
    weights automatically the first time (needs internet).
    """
    weights = ResNet18_Weights.DEFAULT
    model = resnet18(weights=weights)
    model.fc = torch.nn.Identity()
    model.eval()
    return model, weights.transforms()


def get_fingerprint(model, transform, image_path):
    img = Image.open(image_path).convert("RGB")
    tensor = transform(img).unsqueeze(0)
    with torch.no_grad():
        features = model(tensor)
    return features.squeeze(0).tolist()


def find_coords_for_image(image_path: Path, coords_lookup: dict):
    """
    Looks up lat/lon for an image. Supports multiple sources:
      1. An entry in coords.json (pano_id -> {lat, lon})
      2. A metadata JSON file in data/metadata/
      3. A metadata JSON file next to the image (legacy fallback)
    """
    # 1. Coords lookup table
    entry = coords_lookup.get(image_path.stem)
    if entry and "lat" in entry and "lon" in entry:
        return entry.get("lat"), entry.get("lon")

    # 2. Metadata file in data/metadata or adjacent metadata dirs
    candidate_metadata_files = [
        Path("data/metadata") / f"{image_path.stem}_metadata.json",
        image_path.parent.parent / "metadata" / f"{image_path.stem}_metadata.json",
        image_path.parent / "metadata" / f"{image_path.stem}_metadata.json",
        image_path.with_name(image_path.stem + "_metadata.json"),
    ]
    for meta_file in candidate_metadata_files:
        if meta_file.exists():
            try:
                with open(meta_file) as f:
                    data = json.load(f)
                lat = data.get("latitude") or data.get("lat")
                lon = data.get("longitude") or data.get("lon")
                if lat is not None and lon is not None:
                    return lat, lon
            except Exception:
                pass

    return None, None


def build_database(images_dir: str, output_file: str, coords_file: str = None):
    images_path = Path(images_dir)
    if not images_path.exists():
        raise FileNotFoundError(f"Image folder not found: {images_dir}")

    coords_lookup = {}
    if coords_file and Path(coords_file).exists():
        try:
            with open(coords_file) as f:
                coords_lookup = json.load(f)
        except Exception as e:
            print(f"Warning: could not read {coords_file}: {e}")
    elif Path("coords.json").exists():
        try:
            with open("coords.json") as f:
                coords_lookup = json.load(f)
        except Exception:
            pass

    valid_extensions = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    image_files = sorted(
        [p for p in images_path.iterdir() if p.is_file() and p.suffix.lower() in valid_extensions]
    )

    if not image_files:
        raise ValueError(
            f"Cannot build database: No pictures found in '{images_dir}'. "
            f"There must be at least one picture in the folder to build the database."
        )

    print("Loading embedding model (first run downloads weights, needs internet)...")
    model, transform = load_embedding_model()

    database = []
    skipped = []

    print(f"Processing {len(image_files)} image(s)...")
    for i, image_path in enumerate(image_files, 1):
        lat, lon = find_coords_for_image(image_path, coords_lookup)

        if lat is None or lon is None:
            skipped.append(image_path.name)
            continue

        fingerprint = get_fingerprint(model, transform, image_path)

        database.append({
            "filename": image_path.name,
            "path": str(image_path.resolve()),
            "lat": lat,
            "lon": lon,
            "fingerprint": fingerprint,
        })

        print(f"  [{i}/{len(image_files)}] {image_path.name} -> ({lat:.6f}, {lon:.6f})")

    with open(output_file, "w") as f:
        json.dump(database, f)

    print(f"\nDatabase saved to {output_file}")
    print(f"  Indexed: {len(database)} image(s)")
    if skipped:
        print(f"  Skipped (no coordinates found): {len(skipped)}")
        for name in skipped[:10]:
            print(f"    - {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build a visual-similarity location database")
    parser.add_argument("--images", "-i", default="data/mapillary", help="Folder of reference .jpg photos")
    parser.add_argument("--output", "-o", default="database.json", help="Where to save the database")
    parser.add_argument("--coords", "-c", default="coords.json", help="Optional coords.json fallback")

    args = parser.parse_args()
    build_database(args.images, args.output, args.coords)
