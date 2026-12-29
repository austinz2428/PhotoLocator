"""
Mapillary Detroit Street View Collector
Gets random street-level images from Detroit with exact GPS coordinates
FREE - No API key needed for basic access

This version automatically keeps a consolidated coords.json in sync after
every collection run, using the same {pano_id: {lat, lon}} schema as the
main Visual Place Recognition pipeline (post.py / dataset_retrieval.py).
"""

import os
import requests
import random
from pathlib import Path
from PIL import Image
import io
import json
import time
import math

# Detroit bounding box (lat/lon boundaries)
DETROIT_BBOX = {
    'min_lat': 42.255,
    'max_lat': 42.450,
    'min_lon': -83.288,
    'max_lon': -82.910
}

# Mapillary API endpoints
MAPILLARY_API_URL = "https://graph.mapillary.com"
# You can use this client token for testing (public, limited rate)
# For production, get your own free token at: https://www.mapillary.com/dashboard/developers
# and set it in the MAPILLARY_TOKEN environment variable.
CLIENT_TOKEN = os.environ.get("MAPILLARY_TOKEN") or "MLY|4142433049200173|72206abe5035850d6743b23a49c41333"

# Where the consolidated coords.json (pipeline format) gets written by default
DEFAULT_COORDS_JSON = "coords.json"
DEFAULT_METADATA_DIR = "data/metadata"
DEFAULT_MIN_DISTANCE_METERS = 350  # Minimum distance between downloaded photos

_last_nominatim_call = 0.0


def wait_for_nominatim():
    """Nominatim asks for at most one request per second."""
    global _last_nominatim_call
    pause = _last_nominatim_call + 1.0 - time.monotonic()
    if pause > 0:
        time.sleep(pause)
    _last_nominatim_call = time.monotonic()


def haversine_distance_meters(lat1, lon1, lat2, lon2) -> float:
    """Calculate the great-circle distance between two GPS coordinates in meters."""
    r = 6371000.0  # Earth radius in meters
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2.0)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0)**2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return r * c


def load_existing_photo_locations(coords_file=DEFAULT_COORDS_JSON, metadata_dir=DEFAULT_METADATA_DIR):
    """
    Load all known photo locations (lat, lon, landmark/street) from data/metadata/ and coords.json
    so new downloads do not overlap with existing images.
    """
    locations = []
    seen_stems = set()

    # 1. Read from metadata files for exact landmark / street names
    meta_path = Path(metadata_dir)
    if meta_path.exists():
        for mf in meta_path.glob('*_metadata.json'):
            try:
                with open(mf, 'r') as f:
                    data = json.load(f)
                lat = data.get('latitude') or data.get('lat')
                lon = data.get('longitude') or data.get('lon')
                landmark = data.get('landmark') or Path(data.get('filename', '')).stem
                if lat is not None and lon is not None:
                    stem = Path(mf).stem.replace('_metadata', '')
                    seen_stems.add(stem)
                    locations.append({
                        'name': data.get('filename', mf.name),
                        'lat': float(lat),
                        'lon': float(lon),
                        'landmark': str(landmark)
                    })
            except Exception:
                pass

    # 2. Check coords.json for any additional coordinates
    coords_path = Path(coords_file)
    if coords_path.exists():
        try:
            with open(coords_path, 'r') as f:
                data = json.load(f)
            for stem, val in data.items():
                if stem not in seen_stems and isinstance(val, dict) and 'lat' in val and 'lon' in val:
                    locations.append({
                        'name': f"{stem}.jpg",
                        'lat': float(val['lat']),
                        'lon': float(val['lon']),
                        'landmark': stem
                    })
        except Exception:
            pass

    return locations


def is_location_distinct(lat, lon, landmark, known_locations, min_distance_meters=DEFAULT_MIN_DISTANCE_METERS, allow_same_street=False):
    """
    Check if candidate (lat, lon, landmark) is far enough from all previously known locations,
    and not on the same street/landmark.
    """
    clean_cand_lm = landmark.lower().replace('_', ' ').strip()
    for loc in known_locations:
        dist = haversine_distance_meters(lat, lon, loc['lat'], loc['lon'])
        if dist < min_distance_meters:
            return False, f"Too close ({dist:.0f}m < {min_distance_meters}m) to {loc.get('name', 'existing photo')}"
        if not allow_same_street and loc.get('landmark'):
            loc_lm = loc['landmark'].lower().replace('_', ' ').strip()
            if loc_lm and clean_cand_lm and loc_lm == clean_cand_lm and loc_lm != "unknown location":
                return False, f"Same street ({landmark}) as {loc.get('name', 'existing photo')}"

    return True, "OK"


def get_metadata_dir_for_images(images_dir='data/mapillary'):
    """Return the dedicated metadata directory so image folders contain only pictures."""
    p = Path(images_dir)
    if p.parent.name == "data" or p.name in ("mapillary", "troy_mi", "diamond_drive_troy_mi"):
        meta = Path("data/metadata")
    else:
        meta = p.parent / "metadata"
    meta.mkdir(parents=True, exist_ok=True)
    return meta



def get_random_detroit_coordinates():
    """Generate random coordinates within Detroit"""
    lat = random.uniform(DETROIT_BBOX['min_lat'], DETROIT_BBOX['max_lat'])
    lon = random.uniform(DETROIT_BBOX['min_lon'], DETROIT_BBOX['max_lon'])
    return lat, lon


def find_nearby_images(lat, lon, limit=10, bbox_size=0.002):
    """
    Find street-level images near a coordinate using a simple bbox.
    bbox_size: half-width in degrees to build a bbox around the point (default 0.002 ~ 200m)
    Automatically narrows the bounding box if Mapillary triggers data-limit or timeout errors.
    """
    url = f"{MAPILLARY_API_URL}/images"

    # Try requested bbox size, then smaller sizes if dense area causes server errors
    sizes_to_try = [bbox_size]
    if bbox_size > 0.001:
        sizes_to_try.append(0.001)
    if bbox_size > 0.0005:
        sizes_to_try.append(0.0005)

    for current_bbox in sizes_to_try:
        params = {
            'access_token': CLIENT_TOKEN,
            'fields': 'id,captured_at,compass_angle,geometry,thumb_1024_url',
            'bbox': f"{lon-current_bbox},{lat-current_bbox},{lon+current_bbox},{lat+current_bbox}",
            'limit': limit
        }

        try:
            response = requests.get(url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()
            if 'error' in data:
                continue
            images = data.get('data', [])
            if images:
                return images
        except Exception:
            continue

    return []


def download_mapillary_image(image_id, output_path):
    """Download a Mapillary image by ID"""
    url = f"{MAPILLARY_API_URL}/{image_id}"

    params = {
        'access_token': CLIENT_TOKEN,
        'fields': 'thumb_1024_url'
    }

    try:
        # Get image URL
        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()

        image_url = data.get('thumb_1024_url')

        if not image_url:
            print("No image URL found")
            return False

        # Download image
        img_response = requests.get(image_url, timeout=15)
        img_response.raise_for_status()

        img = Image.open(io.BytesIO(img_response.content))
        img.save(output_path)
        return True

    except Exception as e:
        print(f"Error downloading image: {e}")
        return False



def get_location_details(lat, lon):
    """
    Find the nearest landmark and municipality/city details for given coordinates using Nominatim (OpenStreetMap).
    Returns (clean_landmark_name, city_name, display_name, address_dict)
    """
    try:
        # Use Nominatim API (free, no key required)
        url = "https://nominatim.openstreetmap.org/reverse"
        params = {
            'lat': lat,
            'lon': lon,
            'format': 'json',
            'zoom': 16  # Building level detail
        }
        headers = {
            'User-Agent': 'DetroitLocationML/1.0'  # Required by Nominatim
        }

        wait_for_nominatim()
        response = requests.get(url, params=params, headers=headers, timeout=5)
        response.raise_for_status()
        data = response.json()

        # Try to extract meaningful location name
        address = data.get('address', {})

        # Priority order for naming
        if 'building' in address:
            name = address['building']
        elif 'attraction' in address:
            name = address['attraction']
        elif 'amenity' in address:
            name = address['amenity']
        elif 'road' in address:
            name = address['road']
        elif 'neighbourhood' in address:
            name = address['neighbourhood']
        elif 'suburb' in address:
            name = address['suburb']
        else:
            name = data.get('display_name', '').split(',')[0]

        # Clean up the name for filename
        clean_name = name.strip()
        clean_name = clean_name.replace(' ', '_')
        clean_name = ''.join(c for c in clean_name if c.isalnum() or c == '_')
        clean_name = clean_name[:50]  # Limit length

        if not clean_name:
            clean_name = "unknown_location"

        city = (
            address.get('city') or
            address.get('town') or
            address.get('village') or
            address.get('municipality') or
            address.get('hamlet') or
            ''
        )
        return clean_name, city, data.get('display_name', ''), address

    except Exception as e:
        print(f"  Could not fetch landmark name: {e}")
        return "unknown_location", "", "", {}


def get_nearest_landmark(lat, lon):
    """Legacy helper returning just the landmark name."""
    clean_name, _, _, _ = get_location_details(lat, lon)
    return clean_name


def is_location_in_city(city_field, display_name, expected_city):
    """
    Verify that a location is strictly within the expected city boundary.
    Prevents rectangular bounding boxes from sampling photos in adjacent townships/cities.
    """
    if not expected_city:
        return True
    exp = expected_city.strip().lower()
    c = city_field.strip().lower()
    if exp in c:
        return True
    parts = [p.strip().lower() for p in display_name.split(',')]
    return exp in parts


def download_images_from_place(place_query='Troy, MI', num_images=10, output_dir='data/mapillary', min_distance_meters=DEFAULT_MIN_DISTANCE_METERS, on_photo=None, on_error=None, should_stop=None):
    """
    Download up to `num_images` Mapillary images from distinct streets and areas in `place_query`.
    Ensures photos are not taken from the same street or within `min_distance_meters` of each other,
    and strictly validates that every photo is inside the municipal boundary of the requested city.

    on_photo(metadata) is called after each download, on_error(message) when the search
    cannot run, and should_stop() is checked between requests so a caller can cancel.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    # Extract expected city name (e.g. "Troy" from "Troy, MI")
    expected_city = place_query.split(',')[0].strip() if place_query else None

    # Load existing locations so new downloads do not overlap with previous runs
    known_locations = load_existing_photo_locations()

    # Geocode place using Nominatim
    print(f"Geocoding place: {place_query}...")
    try:
        nom_url = 'https://nominatim.openstreetmap.org/search'
        params = {'q': place_query, 'format': 'json', 'limit': 1}
        headers = {'User-Agent': 'DetroitLocationML/1.0'}
        wait_for_nominatim()
        r = requests.get(nom_url, params=params, headers=headers, timeout=10)
        r.raise_for_status()
        results = r.json()

        if not results:
            print(f"No geocoding results for '{place_query}'")
            if on_error:
                on_error(f"No place called \u201c{place_query}\u201d was found. Try a city and state, like Troy, MI.")
            return []

        place = results[0]
        has_bbox = 'boundingbox' in place
        if has_bbox:
            try:
                bb = [float(x) for x in place['boundingbox']]
                south, north, west, east = bb[0], bb[1], bb[2], bb[3]
            except Exception:
                has_bbox = False

        if not has_bbox:
            center_lat = float(place['lat'])
            center_lon = float(place['lon'])
            south, north = center_lat - 0.05, center_lat + 0.05
            west, east = center_lon - 0.05, center_lon + 0.05

        print(f"  Search bounds: lat ({south:.4f}, {north:.4f}), lon ({west:.4f}, {east:.4f})")
        if expected_city:
            print(f"  Enforcing municipal boundary: strictly inside '{expected_city}'")
        print(f"  Ensuring distinct streets and at least {min_distance_meters}m distance between photos...")

    except Exception as e:
        print(f"Geocoding failed: {e}")
        if on_error:
            on_error("The place lookup did not answer. Check your internet connection and try again.")
        return []

    collected = []
    seen_ids = set()
    attempts = 0
    max_attempts = max(60, num_images * 15)
    allow_same_street = False

    while len(collected) < num_images and attempts < max_attempts:
        if should_stop and should_stop():
            break
        attempts += 1

        # If many attempts passed, relax street name uniqueness while preserving minimum distance
        if attempts > num_images * 8:
            allow_same_street = True

        # Sample a random coordinate across the city/place bounds
        sample_lat = random.uniform(south, north)
        sample_lon = random.uniform(west, east)

        images = find_nearby_images(sample_lat, sample_lon, limit=5, bbox_size=0.003)
        if not images:
            continue

        downloaded_at_this_spot = False
        for img in images:
            if should_stop and should_stop():
                break
            img_id = img.get('id')
            if not img_id or img_id in seen_ids:
                continue
            seen_ids.add(img_id)

            # Determine exact coordinates
            geometry = img.get('geometry', {})
            coords = geometry.get('coordinates') if geometry else None
            if coords and len(coords) >= 2:
                exact_lon, exact_lat = coords[0], coords[1]
            else:
                exact_lat, exact_lon = sample_lat, sample_lon

            landmark, city_name, display_name, _ = get_location_details(exact_lat, exact_lon)

            # Enforce municipal boundary verification
            if expected_city and not is_location_in_city(city_name, display_name, expected_city):
                border_info = f"'{city_name}'" if city_name else "outside city limits"
                print(f"  [Skipped] {landmark} ({exact_lat:.5f}, {exact_lon:.5f}) is in {border_info}, not in {expected_city}")
                continue

            # Verify that location is distinct (different street and >= min_distance_meters away)
            distinct, reason = is_location_distinct(
                exact_lat, exact_lon, landmark, known_locations,
                min_distance_meters=min_distance_meters,
                allow_same_street=allow_same_street
            )
            if not distinct:
                continue

            # Found a distinct photo from a new street inside expected city!
            filename = f"{landmark}_{img_id[:8]}.jpg"
            filepath = output_path / filename

            print(f"\n[Image {len(collected) + 1}/{num_images}] Found new distinct street in {expected_city or 'area'}: {landmark} ({exact_lat:.6f}, {exact_lon:.6f})")
            print(f"  Downloading {img_id} -> {filepath}...")
            ok = download_mapillary_image(img_id, filepath)
            if ok:
                metadata = {
                    'image_id': img_id,
                    'filename': filename,
                    'landmark': landmark.replace('_', ' '),
                    'city': city_name or expected_city,
                    'latitude': exact_lat,
                    'longitude': exact_lon,
                    'captured_at': img.get('captured_at')
                }
                metadata_dir = get_metadata_dir_for_images(output_path)
                with open(metadata_dir / f"{landmark}_{img_id[:8]}_metadata.json", 'w') as f:
                    json.dump(metadata, f, indent=2)

                collected.append(metadata)
                known_locations.append({
                    'name': filename,
                    'lat': exact_lat,
                    'lon': exact_lon,
                    'landmark': landmark
                })
                downloaded_at_this_spot = True
                if on_photo:
                    on_photo(metadata)

            time.sleep(0.5)

            # Move to a different spot after taking 1 photo from this location
            if downloaded_at_this_spot or len(collected) >= num_images:
                break

    print(f"\nDownloaded {len(collected)} images from distinct streets to: {output_path}")
    return collected


def get_random_detroit_image(output_dir='data/mapillary', known_locations=None, min_distance_meters=DEFAULT_MIN_DISTANCE_METERS):
    """
    Get a random street-level image from Detroit from a distinct street/location.
    Returns: image info with exact coordinates
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    if known_locations is None:
        known_locations = load_existing_photo_locations()

    max_attempts = 25
    attempt = 0

    while attempt < max_attempts:
        attempt += 1

        # Generate random coordinates
        lat, lon = get_random_detroit_coordinates()

        # Find nearby images
        images = find_nearby_images(lat, lon, limit=5, bbox_size=0.003)

        if images:
            for image_data in images:
                image_id = image_data['id']
                geometry = image_data['geometry']
                coords = geometry['coordinates']
                exact_lon, exact_lat = coords[0], coords[1]

                # Get nearest landmark name
                landmark = get_nearest_landmark(exact_lat, exact_lon)

                # Check if this location is far enough from existing photos and on a distinct street
                distinct, reason = is_location_distinct(
                    exact_lat, exact_lon, landmark, known_locations,
                    min_distance_meters=min_distance_meters
                )
                if not distinct:
                    continue

                print(f"\nFound distinct street: {landmark} ({exact_lat:.6f}, {exact_lon:.6f})")

                # Download image
                filename = f"{landmark}_{image_id[:8]}.jpg"
                filepath = output_path / filename

                if download_mapillary_image(image_id, filepath):
                    print(f"Success! Image saved to: {filepath}")

                    metadata = {
                        'image_id': image_id,
                        'filename': filename,
                        'landmark': landmark.replace('_', ' '),
                        'latitude': exact_lat,
                        'longitude': exact_lon,
                        'captured_at': image_data.get('captured_at'),
                        'compass_angle': image_data.get('compass_angle')
                    }

                    metadata_dir = get_metadata_dir_for_images(output_path)
                    metadata_file = metadata_dir / f"{landmark}_{image_id[:8]}_metadata.json"
                    with open(metadata_file, 'w') as f:
                        json.dump(metadata, f, indent=2)

                    maps_url = f"https://www.google.com/maps?q={exact_lat},{exact_lon}"
                    print(f"View location on Google Maps: {maps_url}")
                    return metadata

    print(f"\nCould not find an unused distinct street after {max_attempts} attempts.")
    return None


def collect_multiple_images(num_images=10, output_dir='data/mapillary', min_distance_meters=DEFAULT_MIN_DISTANCE_METERS):
    """Collect multiple random Detroit images from distinct streets"""
    print("=" * 80)
    print(f"COLLECTING {num_images} RANDOM DETROIT IMAGES (DISTINCT STREETS)")
    print("=" * 80)

    known_locations = load_existing_photo_locations()
    collected = []

    for i in range(num_images):
        print(f"\n{'='*80}")
        print(f"SEARCHING FOR DISTINCT IMAGE {i+1}/{num_images}")
        print(f"{'='*80}")

        result = get_random_detroit_image(output_dir, known_locations=known_locations, min_distance_meters=min_distance_meters)
        if result:
            collected.append(result)
            known_locations.append({
                'name': result['filename'],
                'lat': result['latitude'],
                'lon': result['longitude'],
                'landmark': result['landmark']
            })

        # Be nice to the API
        if i < num_images - 1:
            time.sleep(1)

    print("\n" + "=" * 80)
    print(f"COLLECTION COMPLETE")
    print("=" * 80)
    print(f"\nCollected {len(collected)} images from distinct streets out of {num_images} requested")
    print(f"Images saved to: {output_dir}/")

    # Summary
    if collected:
        print("\nSUMMARY (All on different streets/locations):")
        for idx, item in enumerate(collected, 1):
            print(f"  {idx}. {item['filename']}")
            print(f"     Location: ({item['latitude']:.6f}, {item['longitude']:.6f})")

    return collected


def organize_for_training(mapillary_dir='data/mapillary', metadata_dir=DEFAULT_METADATA_DIR, output_csv='data/mapillary_dataset.csv'):
    """
    Organize collected Mapillary images into a CSV for training
    """
    import pandas as pd

    meta_path = Path(metadata_dir)
    mapillary_path = Path(mapillary_dir)

    # Load all metadata files from metadata_dir and mapillary_dir
    metadata_files = []
    if meta_path.exists():
        metadata_files.extend(meta_path.glob('*_metadata.json'))
    if mapillary_path.exists():
        metadata_files.extend(mapillary_path.glob('*_metadata.json'))
    metadata_files = sorted(set(metadata_files))

    if not metadata_files:
        print(f"No metadata files found in {metadata_dir} or {mapillary_dir}.")
        return

    dataset = []
    for metadata_file in metadata_files:
        with open(metadata_file, 'r') as f:
            data = json.load(f)
            dataset.append({
                'image_path': data['filename'],
                'lat': data['latitude'],
                'lon': data['longitude'],
                'captured_at': data.get('captured_at', ''),
                'compass_angle': data.get('compass_angle', 0)
            })

    df = pd.DataFrame(dataset)

    # Split into train/val/test (70/15/15)
    df = df.sample(frac=1, random_state=42).reset_index(drop=True)
    train_size = int(0.7 * len(df))
    val_size = int(0.15 * len(df))

    train_df = df[:train_size]
    val_df = df[train_size:train_size + val_size]
    test_df = df[train_size + val_size:]

    # Save CSVs
    output_path = Path('data')
    train_df.to_csv(output_path / 'train.csv', index=False)
    val_df.to_csv(output_path / 'val.csv', index=False)
    test_df.to_csv(output_path / 'test.csv', index=False)

    print(f"\nDataset organized!")
    print(f"  Total images: {len(df)}")
    print(f"  Training: {len(train_df)}")
    print(f"  Validation: {len(val_df)}")
    print(f"  Test: {len(test_df)}")
    print(f"\nCSV files saved to data/")
    print("Ready to train with coordinate prediction!")


# ---------------------------------------------------------------------------
# Format bridge: keeps a consolidated coords.json (pipeline format) in sync
# with whatever *_metadata.json files the collector has written so far.
#
#   Mapillary per-image format:  {"filename": ..., "latitude": ..., "longitude": ...}
#   Pipeline coords.json format: {"<pano_id>": {"lat": ..., "lon": ...}}
# ---------------------------------------------------------------------------

def build_coords_json(mapillary_dir='data/mapillary', metadata_dir=DEFAULT_METADATA_DIR, output_file=DEFAULT_COORDS_JSON, verbose=True):
    """
    Scan a directory of Mapillary *_metadata.json files and merge them into
    a single coords.json matching the schema used by the main pipeline
    (post.py / dataset_retrieval.py). Existing entries in output_file are
    preserved; matching pano_ids are updated in place.
    """
    meta_path = Path(metadata_dir)
    mapillary_path = Path(mapillary_dir)

    metadata_files = []
    if meta_path.exists():
        metadata_files.extend(meta_path.glob('*_metadata.json'))
    if mapillary_path.exists():
        metadata_files.extend(mapillary_path.glob('*_metadata.json'))
    metadata_files = sorted(set(metadata_files))

    if not metadata_files:
        print(f"No *_metadata.json files found in {metadata_dir} or {mapillary_dir}")
        return {}

    coords = {}
    skipped = []

    for metadata_file in metadata_files:
        try:
            with open(metadata_file, 'r') as f:
                data = json.load(f)

            filename = data.get('filename')
            lat = data.get('latitude')
            lon = data.get('longitude')

            if filename is None or lat is None or lon is None:
                skipped.append((metadata_file.name, 'missing filename/latitude/longitude'))
                continue

            # "Cram_Street_29911435.jpg" -> "Cram_Street_29911435"
            pano_id = Path(filename).stem
            coords[pano_id] = {'lat': lat, 'lon': lon}

        except (json.JSONDecodeError, OSError) as e:
            skipped.append((metadata_file.name, str(e)))

    output_path = Path(output_file)

    # Merge with existing coords.json instead of overwriting it, so data
    # gathered by other collectors (e.g. the panorama scraper) is preserved.
    if output_path.exists():
        try:
            with open(output_path, 'r') as f:
                existing = json.load(f)
            existing.update(coords)
            coords = existing
        except (json.JSONDecodeError, OSError):
            pass  # existing file unreadable; overwrite with fresh data

    with open(output_path, 'w') as f:
        json.dump(coords, f, indent=2)

    if verbose:
        print(f"\n[coords.json sync] Read {len(metadata_files)} metadata file(s)")
        print(f"[coords.json sync] Wrote {len(coords)} total coordinate entries to {output_path}")
        if skipped:
            print(f"[coords.json sync] {len(skipped)} file(s) had issues:")
            for name, reason in skipped[:10]:
                print(f"  - {name}: {reason}")
            if len(skipped) > 10:
                print(f"  ... and {len(skipped) - 10} more")

    return coords


if __name__ == '__main__':
    print("\n" + "=" * 80)
    print("MAPILLARY DETROIT IMAGE COLLECTOR")
    print("=" * 80)
    print("\nMapillary is a free, crowdsourced street-level imagery platform.")
    print("No API key needed for basic usage!")
    print("\nThis will download real street photos from Detroit with exact GPS coordinates.")
    print("=" * 80)

    print("\nChoose an option:")
    print("1. Get 1 random image (test)")
    print("2. Get 10 random images")
    print("3. Get 50 random images (for training)")
    print("4. Get 100 random images (better training)")
    print("5. Custom amount")
    print("6. Organize collected images for training")
    print("7. Download 10 images from Troy, MI")
    print("8. Sync coords.json (merge Mapillary metadata into pipeline format)")

    choice = input("\nEnter choice (1-8): ").strip()

    ran_collection = False

    if choice == '1':
        get_random_detroit_image()
        ran_collection = True
    elif choice == '2':
        collect_multiple_images(10)
        ran_collection = True
    elif choice == '3':
        collect_multiple_images(50)
        ran_collection = True
    elif choice == '4':
        collect_multiple_images(100)
        ran_collection = True
    elif choice == '5':
        try:
            num = int(input("How many images? "))
            collect_multiple_images(num)
            ran_collection = True
        except ValueError:
            print("Invalid number!")
    elif choice == '6':
        organize_for_training()
    elif choice == '7':
        out_dir = input("Output folder (default data/mapillary): ").strip() or 'data/mapillary'
        download_images_from_place('Troy, MI', num_images=10, output_dir=out_dir)
        ran_collection = True
        if out_dir != 'data/mapillary':
            build_coords_json(mapillary_dir=out_dir)
            ran_collection = False
    elif choice == '8':
        in_dir = input("Mapillary data folder (default data/mapillary): ").strip() or 'data/mapillary'
        out_file = input(f"Output coords.json path (default {DEFAULT_COORDS_JSON}): ").strip() or DEFAULT_COORDS_JSON
        build_coords_json(mapillary_dir=in_dir, output_file=out_file)
    else:
        print("Invalid choice!")

    # Keep coords.json in sync automatically after any collection run that
    # wrote to the default data/mapillary folder.
    if ran_collection:
        build_coords_json()

    print("\nDone! Check the data/mapillary/ folder for your images.")
