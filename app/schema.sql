-- GO 24 AI Services Civic Grievance & Automated Complaint Platform Schema (PostgreSQL)

CREATE TABLE IF NOT EXISTS departments (
    id SERIAL PRIMARY KEY,
    code VARCHAR(32) UNIQUE NOT NULL,
    name VARCHAR(120) NOT NULL,
    sla_hours INTEGER NOT NULL DEFAULT 48,
    contact_email VARCHAR(160) NOT NULL,
    helpline VARCHAR(40) NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS officers (
    id SERIAL PRIMARY KEY,
    department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    designation VARCHAR(120) NOT NULL,
    email VARCHAR(160) NOT NULL,
    phone VARCHAR(40) NOT NULL,
    zone VARCHAR(64) NOT NULL DEFAULT 'Central Zone',
    is_available BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    email VARCHAR(160) UNIQUE NOT NULL,
    phone VARCHAR(40) NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    role VARCHAR(20) NOT NULL CHECK (role IN ('CITIZEN', 'AUTHORITY')),
    officer_id INTEGER REFERENCES officers(id) ON DELETE SET NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_sessions (
    token VARCHAR(128) PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS complaints (
    id SERIAL PRIMARY KEY,
    tracking_code VARCHAR(32) UNIQUE NOT NULL,
    submission_mode VARCHAR(20) NOT NULL CHECK (submission_mode IN ('AI_CAMERA', 'MANUAL')),
    issue_category VARCHAR(64) NOT NULL,
    title VARCHAR(200) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    severity VARCHAR(20) NOT NULL CHECK (severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    status VARCHAR(30) NOT NULL CHECK (status IN ('REGISTERED', 'VERIFIED', 'ASSIGNED', 'IN_PROGRESS', 'RESOLVED', 'REJECTED')),
    department_id INTEGER REFERENCES departments(id),
    assigned_officer_id INTEGER REFERENCES officers(id),
    citizen_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    citizen_name VARCHAR(120) NOT NULL DEFAULT 'Anonymous Citizen',
    citizen_phone VARCHAR(40) NOT NULL DEFAULT '',
    citizen_email VARCHAR(160) NOT NULL DEFAULT '',
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    address TEXT NOT NULL DEFAULT '',
    zone VARCHAR(64) NOT NULL DEFAULT 'Central Zone',
    ai_confidence REAL,
    ai_model_used VARCHAR(64),
    evidence_verified BOOLEAN NOT NULL DEFAULT FALSE,
    evidence_score INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_complaints_tracking ON complaints(tracking_code);
CREATE INDEX IF NOT EXISTS idx_complaints_status ON complaints(status);
CREATE INDEX IF NOT EXISTS idx_complaints_dept ON complaints(department_id);

-- Ensure existing databases created before auth get citizen_user_id cleanly
ALTER TABLE complaints ADD COLUMN IF NOT EXISTS citizen_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS complaint_evidence (
    id SERIAL PRIMARY KEY,
    complaint_id INTEGER NOT NULL REFERENCES complaints(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    media_type VARCHAR(20) NOT NULL DEFAULT 'IMAGE',
    sha256_hash VARCHAR(64) NOT NULL,
    file_size_bytes BIGINT NOT NULL,
    width INTEGER,
    height INTEGER,
    exif_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    capture_source VARCHAR(40) NOT NULL DEFAULT 'LIVE_CAMERA',
    captured_at TIMESTAMPTZ,
    gps_lat DOUBLE PRECISION,
    gps_lon DOUBLE PRECISION,
    gps_present BOOLEAN NOT NULL DEFAULT FALSE,
    timestamp_fresh BOOLEAN NOT NULL DEFAULT FALSE,
    tamper_check_passed BOOLEAN NOT NULL DEFAULT TRUE,
    duplicate_detected BOOLEAN NOT NULL DEFAULT FALSE,
    blur_score REAL,
    brightness_score REAL,
    verification_status VARCHAR(30) NOT NULL CHECK (verification_status IN ('VERIFIED', 'PARTIAL_WARNING', 'FAILED')),
    verification_notes JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_evidence_sha256 ON complaint_evidence(sha256_hash);

CREATE TABLE IF NOT EXISTS complaint_status_history (
    id SERIAL PRIMARY KEY,
    complaint_id INTEGER NOT NULL REFERENCES complaints(id) ON DELETE CASCADE,
    from_status VARCHAR(30),
    to_status VARCHAR(30) NOT NULL,
    changed_by VARCHAR(120) NOT NULL,
    remarks TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS officer_notifications (
    id SERIAL PRIMARY KEY,
    complaint_id INTEGER NOT NULL REFERENCES complaints(id) ON DELETE CASCADE,
    officer_id INTEGER NOT NULL REFERENCES officers(id) ON DELETE CASCADE,
    channel VARCHAR(40) NOT NULL DEFAULT 'IN_APP_ALERT',
    recipient VARCHAR(160) NOT NULL,
    subject VARCHAR(240) NOT NULL,
    message TEXT NOT NULL,
    delivery_status VARCHAR(30) NOT NULL DEFAULT 'SENT',
    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    acknowledged_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS citizen_feedback (
    id SERIAL PRIMARY KEY,
    complaint_id INTEGER NOT NULL REFERENCES complaints(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment TEXT NOT NULL DEFAULT '',
    reopen_requested BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
