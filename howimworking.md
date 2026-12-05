# GO 24 AI Services — Zero to Hero Guide (`howimworking`)

This guide explains **everything** about how **GO 24 AI Services** works internally—from setting it up on a brand-new laptop, to training the computer-vision AI model from scratch, to how every backend service, database table, and UI workflow operates end to end.

---

## 1. High-Level Architecture (How All Services Connect)

```text
+-------------------------------------------------------------------+
|               Web UI (app/static/index.html + app.js)             |
|  - Citizen Portal (AI Live Camera / Manual Form / My Complaints)  |
|  - Authority Command Center (Queue / Status Updates / Alerts)     |
|  - Public Quick Status Tracker (by GO24-YYYYMMDD-XXXX code)       |
+---------------------------------+---------------------------------+
                                  | HTTP / Multipart / JSON
                                  v
+-------------------------------------------------------------------+
|                   FastAPI Backend (app/main.py)                   |
|                                                                   |
|  1. Auth Service (app/services/auth.py)                           |
|     PBKDF2-SHA256 + 72h Bearer Tokens -> PostgreSQL user_sessions |
|                                                                   |
|  2. AI Issue Classifier (app/services/classifier.py + features.py)|
|     OpenCV 821-dim Feature Vector -> Voting Ensemble (.joblib)    |
|                                                                   |
|  3. Evidence Verifier (app/services/evidence_verifier.py)         |
|     SHA-256 Duplicate, EXIF/Tamper, GPS, 48h Freshness, Blur/Lux  |
|                                                                   |
|  4. Auto-Router (app/services/routing.py)                         |
|     Category -> Department SLA + Zone-Matched Least-Loaded Officer|
|                                                                   |
|  5. Notification Dispatcher (app/services/notifications.py)       |
|     Logs IN_APP_ALERT & EMAIL_SMS_GATEWAY alerts in PostgreSQL    |
+---------------------------------+---------------------------------+
                                  | psycopg2 Connection Pool
                                  v
+-------------------------------------------------------------------+
|          PostgreSQL Database + Local Disk (/uploads/)             |
|  9 tables: departments, officers, users, user_sessions,           |
|  complaints, complaint_evidence, complaint_status_history,        |
|  officer_notifications, citizen_feedback                          |
+-------------------------------------------------------------------+
```

---

## 2. Zero to Hero: Running on Any New Laptop

Follow these exact steps to run the entire project from scratch on a clean Windows (or macOS/Linux) laptop.

### Prerequisites
1. **Python 3.11 or 3.12+** (ensure `python` and `pip` work in your terminal; avoid mixing multiple Python installations like MSYS2 Python vs standard Python).
2. **PostgreSQL** (PostgreSQL 14+ / 18+ installed and running as a service on port `5432`, with a superuser/user password you know).
3. **(Optional) Webcam & Location Services** in your browser if you want to test live camera capture and browser GPS.

---

### Step 1: Get the Project & Install Dependencies

Open PowerShell in the project folder (`go24aiservices`) and create a dedicated virtual environment so dependencies never clash with other Python installs:

```powershell
cd C:\path\to\go24aiservices

# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install all required packages
pip install -r requirements.txt
```

What `requirements.txt` installs:
- **Web API:** `fastapi`, `uvicorn`, `python-multipart`, `python-dotenv`, `httpx`
- **Database:** `psycopg2-binary`
- **AI / Computer Vision:** `opencv-python`, `pillow`, `scikit-learn`, `scipy`, `numpy`, `joblib`
- **Optional / Testing:** `google-genai`, `pytest`

---

### Step 2: Configure Environment Variables (`.env`)

Copy `.env.example` to `.env`:

```powershell
Copy-Item .env.example .env
```

Edit `.env` with your laptop's PostgreSQL password:

```env
PGHOST=localhost
PGPORT=5432
PGDATABASE=go24_complaints
PGUSER=postgres
PGPASSWORD=your_postgres_password

# Optional (the core platform works 100% offline using OpenCV + scikit-learn)
GEMINI_API_KEY=

APP_HOST=127.0.0.1
APP_PORT=8000
UPLOAD_DIR=uploads
```

> **Note:** `app/config.py` loads `.env` automatically at startup. If you set `DATABASE_URL`, it takes precedence over individual `PG*` variables.

---

### Step 3: Train the AI Model from Scratch

If `models/civic_issue_model.joblib` does not exist yet—or if you add new training images to `dataset/`—run:

```powershell
python scripts/train_model.py
```

This extracts OpenCV features from `dataset/train` and `dataset/validation`, trains 5 candidate models plus a soft-voting ensemble, picks the highest-accuracy model, and writes:
- `models/civic_issue_model.joblib` (trained model + class list + metadata)
- `models/metrics.json` (validation accuracy, per-class precision/recall/F1, confusion matrix)

---

### Step 4: Initialize PostgreSQL Database & Seed Data

Make sure your PostgreSQL service is running, then run:

```powershell
python scripts/init_db.py
```

What this does automatically (`app/db.py` -> `init_schema_and_seed()`):
1. Connects to the `postgres` database and runs `CREATE DATABASE go24_complaints` if it does not exist yet.
2. Applies `app/schema.sql` to create all 9 tables and indexes idempotently (`CREATE TABLE IF NOT EXISTS`).
3. Seeds **5 municipal departments**, **9 field officers** across `Central Zone`, `North Zone`, and `South Zone`, **1 demo Citizen account**, and **9 Authority/Officer login accounts** (hashed with PBKDF2-SHA256).

---

### Step 5: Start the Web Server

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open **`http://127.0.0.1:8000`** in Chrome, Edge, or Firefox.

> **Important for Camera & GPS:** Browsers allow webcam (`navigator.mediaDevices.getUserMedia`) and geolocation only on **secure origins** (`http://127.0.0.1`, `http://localhost`, or `https://`). Always open `http://127.0.0.1:8000` or `http://localhost:8000` rather than a plain `http://192.168.x.x` IP address when testing the live camera.

---

### Step 6: Verify Everything with Automated Tests

```powershell
pytest -v
```

`tests/test_api.py` tests:
- Classifier predictions on validation images
- Evidence verification scoring (valid live image, duplicate SHA-256 flag, pitch-black failure)
- Department routing rules
- FastAPI endpoints (`/`, `/api/ai/analyze-frame`, `/api/evidence/verify`, and end-to-end DB workflows when PostgreSQL is reachable)

---

## 3. How the AI Model Works (Zero to Hero)

Rather than needing a heavy GPU or cloud API at inference time, GO 24 uses a fast, offline **OpenCV feature extraction + scikit-learn ensemble** pipeline that runs on any standard laptop CPU in milliseconds.

### 3.1 Dataset Structure (`dataset/`)

Images are organized into 6 civic issue folders under both `dataset/train/` and `dataset/validation/`:

| Class Folder | Train Images | Augmented Train Samples (×2 flip) | Validation Images |
|---|---:|---:|---:|
| `broken road` | 156 | 312 | 39 |
| `garbage dump` | 160 | 320 | 40 |
| `open manhole` | 150 | 300 | 37 |
| `pothole` | 156 | 312 | 39 |
| `road crack` | 177 | 354 | 45 |
| `waterlogging` | 156 | 312 | 40 |
| **Total** | **955** | **1,910** | **240** |

During training (`scripts/train_model.py`), every training image is horizontally flipped (`cv2.flip(img, 1)`) to double the training set to **1,910 samples** without distorting civic issue semantics.

---

### 3.2 Feature Extraction Pipeline (`app/services/features.py`)

Both training and live inference call the exact same `extract_features(bgr_image)` function so there is zero train/serve skew. Every image is resized to `160×160` and `128×128`, producing an **821-dimensional float32 vector**:

1. **Spatial Pyramid HSV Color Histograms (140 dims)**
   - 1 global + 4 quadrant (`2×2`) histograms using 12 Hue + 8 Saturation + 8 Value bins (`5 × 28 = 140`).
   - Captures color distribution and where colors appear (e.g., brownish water vs colorful plastic waste vs grey asphalt).
2. **CIE Lab Spatial Color Moments (60 dims)**
   - Global mean & std across L/a/b channels (`6` dims) + `3×3` grid mean & std (`9 × 6 = 54` dims).
3. **Edge & Gradient Spatial Grid (27 dims)**
   - Over a `3×3` grid on `160×160` grayscale: Canny edge density, Sobel gradient magnitude mean, and Sobel magnitude std (`9 × 3 = 27`).
4. **Luminance, Texture & Anisotropy Stats (15 dims)**
   - Global Canny edge density, Sobel magnitude mean/std/90th percentile, Laplacian variance.
   - Local Gaussian-blur residual (`|gray - blur|`) mean, std, and smoothness ratio (helps detect smooth/reflective waterlogging).
   - Horizontal vs vertical Sobel gradient means & ratio (`hv_ratio`) to distinguish directional road cracks from isotropic clutter.
   - Center (`40:120, 40:120`) vs border luminance & dark-pixel ratios (`< 0.25`) to detect dark central cavities like **open manholes** and **potholes**.
5. **Colorfulness / Saturation Stats (3 dims)**
   - Mean saturation, saturation std, and high-saturation pixel ratio (`sat > 0.4`)—strong signal for **garbage dumps**.
6. **HOG (Histogram of Oriented Gradients) Shape Descriptor (576 dims)**
   - Computed on `128×128` grayscale (`winSize=128×128`, `blockSize=32×32`, `blockStride=32×32`, `cellSize=16×16`, `9` orientation bins → `4×4` blocks × `4` cells × `9` = `576`).

---

### 3.3 Candidate Models & Ensemble Selection (`scripts/train_model.py`)

The trainer evaluates **5 individual models** and **1 weighted soft-voting ensemble** on the 240 validation images (`models/metrics.json`):

| Model | Configuration | Validation Accuracy |
|---|---|---:|
| `logreg` | `StandardScaler` → `LogisticRegression(C=0.5)` | 50.42% |
| `rbf_svm_pca` | `StandardScaler` → `PCA(128)` → `SVC(C=4.0, rbf)` | 62.50% |
| `mlp` | `StandardScaler` → `MLPClassifier(256, 128)` | 63.75% |
| `extratrees` | `ExtraTreesClassifier(n_estimators=300)` | 63.75% |
| `histgb` | `HistGradientBoostingClassifier(max_iter=150)` | 66.25% |
| **`voting_ensemble`** | Soft vote of `svm` (w=2), `mlp` (w=2), `et` (w=1), `hgb` (w=2) | **67.92%** *(Selected)* |

Per-class F1 scores of the selected `voting_ensemble`:
- `open manhole`: **0.82** (precision 85.3%, recall 78.4%)
- `garbage dump`: **0.77**
- `pothole`: **0.67**
- `road crack`: **0.66**
- `waterlogging`: **0.64**
- `broken road`: **0.53**

---

### 3.4 Inference & Severity Mapping (`app/services/classifier.py`)

`CivicIssueClassifier` lazy-loads `models/civic_issue_model.joblib` once in a thread-safe lock. Calling `predict_bytes(image_bytes)` returns:
- `detected_category` & human-readable `detected_label`
- `confidence` (top class probability) and `all_predictions` (all 6 classes ranked)
- `recommended_severity` via `ISSUE_SEVERITY_MAP`:
  - **CRITICAL:** `open manhole`
  - **HIGH:** `waterlogging`, `broken road`, `pothole`, `water_supply`
  - **MEDIUM:** `garbage dump`, `road crack`, `streetlight`
  - **LOW:** `other`

---

## 4. How All Backend Services Actually Work

### 4.1 Authentication & Roles (`app/services/auth.py`)
- **Passwords:** Hashed using `PBKDF2-HMAC-SHA256` with a random 16-byte salt and `120,000` iterations (`pbkdf2_sha256$<salt>$<hash>`).
- **Sessions:** Login/register creates a 48-byte URL-safe bearer token stored in `user_sessions` with a **72-hour expiration**.
- **Two Portals / Roles:**
  - `CITIZEN`: Can file complaints (AI Camera or Manual), view their own complaints (`mine=true`), track complaints, and submit ratings/reopen requests.
  - `AUTHORITY`: Linked to an `officers` row (`officer_id`). Can view the unified complaint queue, filter by department/status/`assigned_to_me`, inspect notification inbox, and update complaint statuses (`PATCH /api/complaints/{tracking_code}/status`).
- **Pre-seeded Demo Accounts** (created by `init_db.py`):
  - **Citizen:** `citizen@go24.gov.in` / `Citizen@123`
  - **Roads Officer (Central Zone):** `rajesh.verma@go24.gov.in` / `Officer@123`
  - **Drainage Officer (Central Zone):** `arjun.reddy@go24.gov.in` / `Officer@123`
  - *(All 9 seeded officers share the demo password `Officer@123`.)*

---

### 4.2 Evidence & Metadata Verification (`app/services/evidence_verifier.py`)

Every uploaded or live-captured image is scored on a **0–100 scale** across 6 forensic & quality checks:

| Check | Max Points | How It Works |
|---|---:|---|
| 1. Resolution & Readability | **20** | Decodes via OpenCV; ≥ `240×180` gets 20 pts, ≥ `120×120` gets 10 pts, smaller gets 0 pts. |
| 2. Sharpness & Exposure | **20** | Laplacian variance ≥ `35.0` → 12 pts; mean grayscale brightness between `25.0` and `235.0` → 8 pts. |
| 3. EXIF Tamper Check | **15** | Reads Pillow EXIF `Software` tag and flags editors/AI generators (`photoshop`, `gimp`, `lightroom`, `canva`, `snapseed`, `picsart`, `illustrator`, `paint.net`, `midjourney`, `dall-e`, `stable diffusion`). |
| 4. SHA-256 Duplicate Check | **15** | Computes SHA-256 hash and checks `complaint_evidence.sha256_hash` in PostgreSQL to catch re-submitted photos. |
| 5. GPS Location Metadata | **15** | Extracts EXIF `GPSInfo` coordinates (DMS → decimal) or falls back to live browser geolocation (`latitude`, `longitude`). |
| 6. Timestamp Freshness | **15** | Parses EXIF `DateTimeOriginal` or browser `captured_at` (auto-stamped if `LIVE_CAMERA`). Within **48 hours** → 15 pts (`LIVE_CAMERA`) or 12 pts (`FILE_UPLOAD`); older than 48h → 4 pts. |

**Final Verdict (`verification_status`):**
- **`FAILED`:** Corrupt image, extreme darkness (`brightness < 10.0`), flagged editing/AI software tag, or total score `< 40`.
- **`PARTIAL_WARNING`:** Duplicate SHA-256 detected, extreme overexposure (`brightness > 250.0`), or score `40–64`.
- **`VERIFIED`:** Score `≥ 65` with no critical flags.

Uploaded media is saved locally under `uploads/<tracking_code>_<sha256_prefix>.<ext>` and served at `/uploads/...`.

---

### 4.3 Automated Department & Officer Routing (`app/services/routing.py`)

When a complaint is analyzed or submitted:
1. **Category → Department Code:**
   - `pothole`, `broken road`, `road crack`, `other` → **`ROADS`** (48h SLA)
   - `garbage dump` → **`SANITATION`** (24h SLA)
   - `open manhole`, `waterlogging` → **`DRAINAGE`** (12h SLA)
   - `streetlight` → **`STREETLIGHT`** (36h SLA)
   - `water_supply` → **`WATER`** (24h SLA)
2. **Zone-Matched Load Balancing (SQL):**
   - Queries `officers` in that department where `is_available = TRUE`.
   - Orders by:
     1. Exact `zone` match first (`zone_priority = 0` vs `1`)
     2. Fewest active complaints (`status NOT IN ('RESOLVED', 'REJECTED')`)
     3. Lowest `officer.id` tie-breaker.

---

### 4.4 Officer Notification Service (`app/services/notifications.py`)

Immediately when an officer is assigned during `POST /api/complaints`, two notification records are written to `officer_notifications`:
- `IN_APP_ALERT` (to officer's email/inbox)
- `EMAIL_SMS_GATEWAY` (to `email / phone`)

When an authority officer later updates the complaint status via `PATCH /api/complaints/{tracking_code}/status`, any pending notifications for that complaint automatically get `acknowledged_at = NOW()`.

---

### 4.5 Complaint Lifecycle, Tracking & Citizen Feedback (`app/main.py`)

1. **Tracking Code:** Generated in format `GO24-YYYYMMDD-XXXX` (e.g., `GO24-20261205-A3F9`).
2. **Initial Status Logic:**
   - If evidence failed verification → `REGISTERED`
   - Else if an officer was assigned → `ASSIGNED`
   - Else if evidence verified → `VERIFIED`
   - Else → `REGISTERED`
3. **Audit Trail (`complaint_status_history`):** Every step (`REGISTERED`, AI verification check, `ASSIGNED`, officer `IN_PROGRESS` / `RESOLVED` / `REJECTED`, and citizen reopen) appends an immutable row with `from_status`, `to_status`, `changed_by`, `remarks`, and timestamp.
4. **Citizen Feedback & One-Click Reopen (`POST /api/complaints/{tracking_code}/feedback`):**
   - Citizens submit a `1–5` star rating and comment.
   - If `reopen_requested = true` on a `RESOLVED` or `REJECTED` complaint, the backend automatically resets `status` back to `IN_PROGRESS`, clears `resolved_at`, and appends a reopen entry to `complaint_status_history`.

---

## 5. Complete API Endpoint Map

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` | `/` | Public | Serves the web UI (`app/static/index.html`) |
| `GET` | `/api/health` | Public | Checks PostgreSQL connection + loaded AI model status & metrics |
| `POST` | `/api/auth/register` | Public | Register a new `CITIZEN` or `AUTHORITY` user (creates `officers` row for authorities) |
| `POST` | `/api/auth/login` | Public | Sign in and receive Bearer token + profile |
| `POST` | `/api/auth/logout` | Bearer | Invalidates current session token |
| `GET` | `/api/auth/me` | Bearer | Returns current logged-in user profile |
| `POST` | `/api/ai/analyze-frame` | Public | Classifies an image frame and previews auto-routed department & officer |
| `POST` | `/api/evidence/verify` | Public | Runs metadata, EXIF, GPS, freshness, blur, and SHA-256 duplicate checks |
| `POST` | `/api/complaints` | Bearer | Registers complaint (`AI_CAMERA` or `MANUAL`), saves media, verifies, routes & notifies |
| `GET` | `/api/complaints` | Bearer | Lists complaints (Citizens see their own; Authorities can filter across all/mine) |
| `GET` | `/api/complaints/{tracking_code}` | Public | Full complaint timeline, evidence report, notifications, and feedback |
| `PATCH` | `/api/complaints/{tracking_code}/status` | Authority | Updates status (`VERIFIED`, `IN_PROGRESS`, `RESOLVED`, `REJECTED`) + remarks |
| `POST` | `/api/complaints/{tracking_code}/feedback` | Bearer | Submits 1–5 star rating, comment, and optional reopen request |
| `GET` | `/api/departments` | Public | Lists departments with total/active/resolved complaint counts |
| `GET` | `/api/officers` | Public | Lists officers with current `active_load` and notification counts |
| `GET` | `/api/notifications` | Authority | Lists officer alerts (`mine=true` filters to logged-in officer) |
| `GET` | `/api/analytics` | Public | Overall counts, AI vs Manual split, average rating, breakdown by dept & category |

---

## 6. How End Users Operate the App (Step-by-Step)

### For Citizens
1. Open `http://127.0.0.1:8000`.
2. On the **Citizen Portal** tab, either click **Demo Citizen (Aarav)** + **Sign In**, or switch to **Create Account**.
3. **Option A — AI Live Camera Mode:**
   - Click **Open Camera** (or **Upload Photo** if testing without a webcam—e.g., pick any image from `dataset/validation/`).
   - Enable **Auto-detect** (or click **Analyze Frame**) to watch the HUD display the detected issue, confidence bars, and auto-assigned department/officer.
   - Select **Zone / Ward**, enter a **Street / Landmark**, and click **Capture, Verify & Register Complaint**.
   - Copy your generated tracking code (`GO24-...`).
4. **Option B — Manual Complaint Mode:**
   - Switch to **Manual Complaint Mode**, choose category/zone, enter title/description/photo, and click **Submit Complaint**.
5. **Track & Rate:**
   - Open **My Complaints** or **Track & Inspect** (or use **Quick Public Status Check** on the login page without signing in) to view the timeline, evidence verification score, and submit a 1–5 star rating or reopen request once resolved.

### For Municipal Authorities / Officers
1. On the login page, switch to the **Authority / Officer** tab.
2. Click **Roads Officer (Rajesh)** or **Drainage Officer (Arjun)** + **Sign In** (or register a new officer account).
3. In the **Authority Command Center**, review incoming complaints (toggle **Assigned to me only** or filter by department/status).
4. Click **Update Status** on a complaint to move it through `VERIFIED` → `IN_PROGRESS` → `RESOLVED` (or `REJECTED`) with transparent remarks.
5. Check the **Officer Notification Inbox** tab to inspect automated alerts generated upon complaint registration.

---

## 7. Common Laptop Troubleshooting

- **`ModuleNotFoundError: No module named 'fastapi'` (wrong Python on PATH):**
  If a laptop has multiple Pythons (e.g., MSYS2, Python 3.11, 3.12, 3.14), always create and activate `.venv` with the exact Python where you installed `requirements.txt`, or run explicitly via `.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload`.
- **PostgreSQL connection refused / password authentication failed:**
  Verify the PostgreSQL Windows service is running (`services.msc` -> `postgresql-x64-...`) and `PGPASSWORD` / `PGPORT` in `.env` match your local PostgreSQL setup.
- **Camera or GPS blocked in browser:**
  Ensure you access the app via `http://127.0.0.1:8000` or `http://localhost:8000` (not `file://` or an unencrypted LAN IP) and grant browser Camera + Location permissions when prompted.
- **Model not found error (`/api/ai/analyze-frame` returns 503):**
  Run `python scripts/train_model.py` to generate `models/civic_issue_model.joblib`.
