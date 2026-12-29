<p align="center">
  <img src="assets/logo.svg" width="96" alt="Photo Locator logo">
</p>

<h1 align="center">Photo Locator</h1>

Given a street-level photo, this program predicts where it was taken —
returning GPS coordinates and a clickable Google Maps link.

![Photo Locator showing a match on West Wattles Road, with matching points drawn between the two photos and the place marked on a map](assets/screenshot.jpg)

## Visual Geolocation using SuperPoint + LightGlue

It works by comparing a query photo against a database of reference photos
with known GPS coordinates, using a two-stage pipeline:

1. **Stage 1 — Retrieval (fast):** A pretrained CNN (ResNet18) converts every
   photo into a 512-number visual fingerprint. The query fingerprint is
   compared against every entry in the database using cosine similarity, and
   the top candidates are shortlisted.

2. **Stage 2 — Verification (precise):** SuperPoint detects distinctive
   physical keypoints (window corners, edges, textures) in both the query and
   each candidate. LightGlue matches those keypoints across the two images.
   Matches are then checked for geometry (they must fit one camera movement)
   and dashcam text and car hoods are ignored. The candidate with the most
   surviving points wins — its GPS coordinates become the predicted location.

<p align="center">
  <img src="assets/lightglue_matching.jpg" alt="LightGlue Keypoint Matching Demo" width="750"/>
  <br>
  <em>Figure: Local feature matching with SuperPoint + LightGlue across varying viewpoints and difficulty levels (Credit: Lindenberger et al., ETH Zürich / <a href="https://github.com/cvg/LightGlue">cvg/LightGlue</a>).</em>
</p>

---

## What's in this folder

| File | What it does |
|---|---|
| `main.py` | Collects street photos + GPS coordinates from Mapillary |
| `build_database.py` | Builds a searchable database from your collected photos |
| `locate_photo.py` | Predicts a photo's location using the database (command line) |
| `gui.py` | The app — the easiest way to use the program |
| `web/` | The app's interface (HTML, CSS, JavaScript, map, fonts) |
| `tests/` | Quick checks: `python -m unittest discover tests` |
| `run_gui.bat` | 1-click launcher for Windows |
| `run_gui.command` | 1-click launcher for Mac |
| `assets/` | Logo, screenshot and illustrations (e.g. LightGlue keypoint matching) |
| `data/mapillary/` | Where collected reference photos get saved (pictures only) |
| `data/metadata/` | Where image GPS coordinates and metadata JSON files get saved |

---

## Requirements

- **Python 3.9 or higher**
- **git** installed on your machine (needed to install LightGlue from GitHub)
  — download at https://git-scm.com/downloads if you don't have it
- An internet connection for the first run (downloads model weights, cached after that)

---

## Setup — do this once

**1. Open PowerShell (Windows) or Terminal (Mac/Linux) in this folder:**

```powershell
cd path\to\PhotoLocator
```

**2. (Recommended) Create a virtual environment to keep packages isolated:**

```powershell
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # Mac / Linux
```

**3. Install all dependencies:**

```powershell
pip install -r requirements.txt
```

This will take a few minutes — it installs PyTorch, LightGlue, and the other
packages. LightGlue is cloned directly from GitHub, so `git` must be
installed.

---

## Step 1 — Collect reference photos

The program needs a library of reference photos with known GPS coordinates
to match against. Run:

```powershell
python main.py
```

You'll see a menu:

```
1. Get 1 random image (test)
2. Get 10 random images
3. Get 50 random images (for training)
4. Get 100 random images (better training)
5. Custom amount
6. Organize collected images for training
7. Download 10 images from Troy, MI
8. Sync coords.json (merge Mapillary metadata into pipeline format)
```

- **Start with option 1 or 2** to confirm everything works.
- For useful predictions, **option 4 (100 images) or higher** is recommended
  — the more reference photos you have of an area, the more accurately the
  program can identify locations.
- Photos are saved to `data/mapillary/` (strictly images, no JSON files).
- Metadata and GPS coordinates are stored in `data/metadata/` and synced into `coords.json`.

---

## Step 2 — Build the searchable database

Once you have collected photos (or whenever you add new ones), build the database:

**Windows (PowerShell / Command Prompt):**
```powershell
python build_database.py --images data\mapillary --output database.json
```

**Mac / Linux (Terminal):**
```bash
python build_database.py --images data/mapillary --output database.json
```
*(or simply `python build_database.py`)*

This runs every photo through a pretrained image model to generate a visual
fingerprint, and saves everything (fingerprint + coordinates) into
`database.json`.

The app does this for you whenever the photos change. On the command line,
re-run it after collecting. Photos already indexed are reused, so it is quick.

Options:
```
--images   Folder of reference photos  (default: data/mapillary)
--output   Where to save the database  (default: database.json)
--coords   Optional coords.json path   (default: coords.json)
--rebuild  Recompute every fingerprint from scratch
```

---

## Step 3 — Predict a photo's location

### Option A — The app (recommended)

**Windows:** double-click `run_gui.bat` (or run `python gui.py`)

**Mac / Linux:** double-click `run_gui.command` (or run `python gui.py`)

The app opens in its own window (or a browser tab if Chrome or Edge isn't
installed). It runs only on your computer, and the photos you search with are
not uploaded or kept. The map background is loaded from OpenFreeMap.

1. **Drop, paste or choose a street photo.** The search starts right away and
   shows each comparison as it happens.
2. **Read the sign.**
   - **Green**: 90 or more points line up. This is the street.
   - **Yellow, "Maybe"**: 45 to 89 points. Compare the two photos yourself.
   - **White, "No match"**: the place isn't in your reference photos yet.
3. **Check the evidence.** Lines join the matching points. Point at one to
   single it out, or pick another photo below to compare it.
4. **Open in Google Maps**, or click the coordinates to copy them.

**Reference photos** (top of the window) is where you collect photos from any
city, add your own (their GPS is used if they have it, otherwise you place them
on the map), move a pin, or remove a photo. Removed photos go to
`data/removed/`, so nothing is lost.

### Option B — Command line

**Windows:**
```powershell
python locate_photo.py --query data\mapillary\Crooks_Road_12147434.jpg --database database.json --candidates 5
```

**Mac / Linux:**
```bash
python locate_photo.py --query data/mapillary/Crooks_Road_12147434.jpg --database database.json --candidates 5
```

Options:
```
--query       Path to the photo you want to locate  (required)
--database    Path to database.json                 (default: database.json)
--candidates  Number of candidates to verify        (default: 5)
--device      cuda / cpu / leave blank to auto-detect
```

Example output:
```
Stage 1: Retrieving visually similar candidates...
  Top 5 candidate(s) by visual similarity:
    1. Michigan_Avenue_19440208.jpg  (similarity: 1.000)
    ...

Stage 2: Verifying candidates with keypoint matching (LightGlue)...
  Michigan_Avenue_19440208.jpg: 2041 verified keypoint matches
  ...

============================================================
PREDICTED LOCATION
============================================================
  Best match:        Michigan_Avenue_19440208.jpg
  Coordinates:       (42.297790, -83.285133)
  Visual similarity: 1.000
  Keypoint matches:  2041
  Map:               https://www.google.com/maps?q=42.2977,-83.2851
```

---

## Sanity check — confirming everything works

A quick way to confirm the pipeline is working correctly: query with a
photo that's already in your database. You should get:

- Similarity: **1.000** (identical match — the same file)
- A **very high keypoint count** (1000+)
- The **exact correct coordinates** back

```powershell
python locate_photo.py --query data\mapillary\<any_filename>.jpg --database database.json
```

If that works, the full pipeline is wired correctly.

---

## How accurate is it?

Tested with 21 Mapillary photos taken within 50 m of the five included
reference photos, which were not in the database themselves:

| Result | Photos | Correct street |
|---|---|---|
| Green | 13 | 13 |
| Yellow, "Maybe" | 3 | 3 |
| No match | 5 | — |

Most of the misses were facing the other way, so they share nothing with the
reference photo. This is a small test in one city: treat it as a guide. The
location given is where the reference photo was taken, not the exact spot of
yours.

Accuracy depends almost entirely on the size and coverage of your database:

| Database size | Expected accuracy |
|---|---|
| 2–5 photos | Only works for those exact photos |
| 10–50 photos | Can match photos taken very close to reference locations |
| 100+ photos | Starting to generalize to new angles/times of the same spots |
| 1000+ photos | Genuinely useful for identifying unknown street photos |

A **high keypoint match count (90+)** generally means a reliable prediction.
A **low count (under 45)** means the location probably isn't well-represented
in your database yet — collect more reference photos of that area.

---

## Troubleshooting

**`ModuleNotFoundError: No module named 'build_database'`**
→ `build_database.py` and `locate_photo.py` must be in the same folder.
   Make sure you haven't moved one without the other.

**`FileNotFoundError: No such file or directory: 'my_photo.jpg'`**
→ The path after `--query` must point to a real file that exists on your
   computer. Use the full path if the file isn't in the PhotoLocator folder,
   e.g. `--query "C:\Users\you\Pictures\photo.jpg"`

**The map has no streets**
→ The map background needs internet. Matching works without it.

**"None of the photos in the database could be found"**
→ Run `python build_database.py` to index the photos on this computer.

**First run is very slow**
→ Normal — PyTorch and LightGlue download pretrained model weights on first
   use (roughly 50MB total). This is cached and won't happen again.

**500 errors from Mapillary in `main.py`**
→ The default API token is a shared public token that can get rate-limited.
   Get your own free token at https://www.mapillary.com/dashboard/developers
   and set it as the `MAPILLARY_TOKEN` environment variable.

**`pip install` fails on `git+https://github.com/cvg/LightGlue.git`**
→ `git` is not installed. Download and install it from https://git-scm.com
   then re-run `pip install -r requirements.txt`.

---

## Technology used

| Component | What it is |
|---|---|
| **Mapillary API** | Free, open street-level imagery platform — the data source |
| **ResNet18** (torchvision) | Pretrained CNN for generating visual fingerprints (Stage 1) |
| **SuperPoint** | Keypoint detector from Magic Leap Research (Stage 2) |
| **LightGlue** | Keypoint matcher from ETH Zurich CVG lab (Stage 2) |
| **PyTorch** | Deep learning framework — runs all the models |
| **Pillow** | Image loading and processing |
| **NumPy** | Math operations for similarity scoring |
| **OpenCV** | Geometry check on the matched points |
| **MapLibre GL + OpenFreeMap** | The map |
| **Overpass** | Typeface based on US highway signs |
| **Nominatim / OpenStreetMap** | Free reverse geocoding for landmark names |

---

## Credits & Acknowledgements

- **LightGlue:**
  - **Paper:** *"LightGlue: Local Feature Matching at Light Speed"* (ICCV 2023)
  - **Authors:** Philipp Lindenberger, Paul-Edouard Sarlin, and Marc Pollefeys
  - **Affiliation:** Computer Vision and Geometry Lab (CVG), ETH Zürich
  - **Repository:** [https://github.com/cvg/LightGlue](https://github.com/cvg/LightGlue)
  - **Feature Matching Diagram:** The visual demonstration diagram in this documentation is credited to **Philipp Lindenberger, Paul-Edouard Sarlin, and Marc Pollefeys** from the official LightGlue research repository.

- **SuperPoint:**
  - **Paper:** *"SuperPoint: Self-Supervised Interest Point Detection and Description"* (CVPRW 2018)
  - **Authors:** Daniel DeTone, Tomasz Malisiewicz, and Andrew Rabinovich (Magic Leap)

---

## Project structure

```
PhotoLocator/
├── main.py               ← Step 1: collect photos from Mapillary
├── build_database.py     ← Step 2: build the searchable database
├── locate_photo.py       ← Step 3: predict a location (command line)
├── gui.py                ← Step 3: predict a location (the app)
├── run_gui.bat           ← 1-click Windows launcher
├── run_gui.command       ← 1-click Mac launcher
├── web/                  ← the app's interface
├── tests/                ← quick checks
├── requirements.txt      ← pip install -r requirements.txt
├── README.md             ← this file
├── QUICKSTART.txt        ← quick start & testing checklist
├── database.json         ← created by build_database.py
├── coords.json           ← created by main.py
├── assets/
│   └── lightglue_matching.jpg   ← LightGlue demonstration image (Credit: Lindenberger et al.)
└── data/
    ├── mapillary/
    │   └── *.jpg                ← collected reference photos (pictures only)
    └── metadata/
        └── *_metadata.json      ← GPS coordinates and metadata per photo
```
