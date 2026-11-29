# GO 24 AI Services — Civic Grievance & Evidence Verification Platform

Unified AI-powered civic complaint platform built with **FastAPI**, **OpenCV + scikit-learn**, **PostgreSQL**, and an interactive **Live Camera Web UI**.

## Capabilities
- **Dual Complaint Filing**:
  - **AI Live Camera Mode**: Opens the device camera (or tests with an uploaded image), automatically detects civic issues (`broken road`, `garbage dump`, `open manhole`, `pothole`, `road crack`, `waterlogging`), previews severity, and routes to the right department & officer.
  - **Manual Mode**: Structured complaint form with optional photo upload.
- **AI Evidence & Metadata Verification**:
  - SHA-256 duplicate-submission detection against PostgreSQL `complaint_evidence`
  - EXIF metadata extraction (device make/model, editing software tamper detection, GPS coordinates, capture timestamp)
  - Live browser GPS & capture timestamp freshness validation
  - Visual clarity checks (resolution, Laplacian blur variance, exposure/brightness)
- **Automated Department & Officer Routing + Notification**:
  - Single unified PostgreSQL database replacing fragmented department systems
  - Automatic zone-matched, load-balanced officer assignment
  - Immediate officer notification dispatch logged in `officer_notifications`
- **Transparent Tracking & Citizen Feedback**:
  - Step-by-step timestamped `complaint_status_history`
  - Citizen star rating (1–5), comments, and one-click reopen requests

## Setup & Run

1. **Configure PostgreSQL** in `.env` (copy `.env.example` to `.env` and set `PGPASSWORD`):
   ```powershell
   Copy-Item .env.example .env
   ```

2. **Train the AI Civic Issue Classifier** (uses `dataset/train` and `dataset/validation`):
   ```powershell
   python scripts/train_model.py
   ```

3. **Initialize PostgreSQL Schema & Seed Departments/Officers**:
   ```powershell
   python scripts/init_db.py
   ```

4. **Start the Web Application**:
   ```powershell
   uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
   ```
   Open `http://127.0.0.1:8000` in your browser.

5. **Run Automated Tests**:
   ```powershell
   pytest -v
   ```
