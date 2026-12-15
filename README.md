# 🛡️ AI Exam & Office Guardian
### Intelligent Edge-Vision Integrity Monitoring & Proctoring System

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.1.3-000000?style=flat&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![YOLOv8](https://img.shields.io/badge/YOLOv8-Ultralytics-00FFFF?style=flat&logo=opencv&logoColor=black)](https://github.com/ultralytics/ultralytics)
[![OpenCV](https://img.shields.io/badge/OpenCV-4.13-5C3EE8?style=flat&logo=opencv&logoColor=white)](https://opencv.org/)
[![SQLite](https://img.shields.io/badge/SQLite-3.0-003B57?style=flat&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## Repository Layout

- `frontend/` contains the HTML templates and static CSS/JavaScript assets.
- `backend/` contains the Flask application, Python scripts, dependencies, and ML model weights.
- `render.yaml` and `.env.example` remain at the repository root as deployment/configuration files.

The backend serves the frontend templates and assets by default. To point a separately hosted frontend at the API, set `VITE_API_URL` or `NEXT_PUBLIC_API_URL` on the backend, allow the frontend origin in `GUARDIAN_CORS_ORIGINS`, and set `GUARDIAN_COOKIE_SAMESITE=None` for cross-site login cookies.

## 📌 Executive Overview

**AI Exam & Office Guardian** is a full-stack, enterprise-grade AI monitoring and proctoring platform engineered for academic examinations and compliance-critical workplace environments.

By marrying high-speed edge computer vision (**Ultralytics YOLOv8n + ByteTrack**) with an asynchronous **Flask REST API** and a dark-themed **SaaS Dashboard**, Guardian provides non-intrusive, real-time candidate awareness, tracking multiple individuals, detecting potential electronic devices (smartphones), and recording time-stamped visual evidence for authorized human review.

> **Responsible Monitoring Philosophy:** Guardian treats automated detections as *review signals*, never as automated verdicts of cheating or misconduct. The system enforces strict multi-frame temporal consistency checks to eliminate transient false alarms and requires human proctor verification for all disciplinary decisions.

---

## 🌟 Key Features

### 1. Computer Vision & Edge AI Pipeline (`backend/face_monitor.py`)
- **YOLOv8 Real-Time Inference**: Powered by lightweight `yolov8n.pt` running CPU inference at 416x416 resolution, achieving smooth real-time tracking on standard laptops without requiring a discrete GPU.
- **Stable Multi-Person Tracking**: Combines ByteTrack tracking IDs with spatial IoU and centroid distance matching to persist candidate identity across temporary occlusions.
- **Dual-Cascade Head-Pose & Gaze Analysis**: Embedded OpenCV dual-cascade analysis (`haarcascade_frontalface_default.xml` & `haarcascade_profileface.xml`) evaluates cropped head ROIs in 2–5ms, flagging persistent looking-away ($>3$s) while tolerating natural brief blinks and head shifts.
- **Temporal Verification Filter**: Rejects momentary camera noise by requiring candidate objects (e.g. mobile phones) to be detected across $\ge 3$ of 8 consecutive frames before signaling an alert.
- **Score Decay & Event Cooldown**: Dynamically computes candidate risk index (0–100) with a 15-second cooldown and continuous score decay during normal activity.
- **Non-Blocking Network Worker**: Captures and enqueues snapshots into an asynchronous background queue, ensuring video capture never stutters or drops frames during HTTP transmissions.

### 2. Enterprise Monitoring Dashboard (`frontend/templates/index.html`)
- **Modern Dark Glassmorphism**: Designed with an ultra-sleek dark palette (`#080c16`), electric cyan accents (`#00f2fe`), crisp typography, and responsive layouts.
- **7 Dedicated Management Panes**:
  1. **Overview**: Executive metrics, real-time radar state, candidate cards, live BLE RF scanner stats, and latest review signals.
  2. **Live Monitor**: Live telemetry HUD, camera parameters, and model architecture status.
  3. **Review Events**: Filterable, searchable data grid with status toggles (`PENDING`, `REVIEWED`, `DISMISSED`).
  4. **Evidence Gallery**: Visual thumbnail grid with click-to-open lightbox preview and safe JPEG download.
  5. **Sessions Manager**: Multi-session switching and history tracker.
  6. **Reports & Analytics**: One-click PDF audit report export, category frequency charts, and risk distributions.
  7. **System Health**: Real-time diagnostic probes for database connection, evidence write permissions, ESP32 BLE telemetry, and server heartbeat.
- **Live Toast Notification Engine**: Immediate auditory and visual chime alerts when high-risk events occur.
- **Responsive Architecture**: Fully usable across desktop monitors, laptops, tablets, and mobile devices.

### 3. Backend & Data Architecture (`backend/server.py`)
- **Production WSGI Active**: Powered by [Waitress](https://docs.pylonsproject.org/projects/waitress/en/stable/) running 16 high-concurrency worker threads, fully optimized for Windows production environments.
- **Idempotent Schema Migrations**: Automatically detects and migrates legacy SQLite tables without loss of historical records or evidence files.
- **Safe Static Evidence Delivery**: Implements path-traversal protection and secure filename sanitization for all evidence screenshots.
- **Concurrency Locking Prevention**: SQLite connections configured with write timeouts and thread safety for multi-user access.
- **Faculty Management & Candidate Portal**: Server-side role-based sessions, PBKDF2-SHA256 password hashes, candidate enrollment, and online test portals.

### 4. Automated Incident & Audit PDF Reports (`backend/report_generator.py`)
- **One-Click Formal Audit Dossiers**: Generates publication-ready PDF reports via `GET /api/report/<session_id>/pdf` complete with:
  - Institutional header and compliance metadata (Session ID, Generation Timestamp, Total Review Events).
  - Risk classification breakdown with visual color-coded priority ratings.
  - Comprehensive chronological event log with proctor verification status.
  - High-resolution photographic evidence exhibits embedded directly into the report.
  - Official proctor / examination administrator signature block.

### 5. Hardware IoT RF Proximity Scanner (`backend/ESP32_code.c++`)
- **Microcontroller Edge Scanner**: ESP32 firmware continuously scans the 2.4 GHz Bluetooth Low Energy (BLE) spectrum using `BLEScan`.
- **Rogue Wireless Device Detection**: Detects smartwatches, hidden smartphones, and wireless transmitters by MAC address and Received Signal Strength (RSSI).
- **Proximity Threshold Warning**: Automatically flags devices with immediate proximity ($RSSI \ge -50\text{ dBm}$) and sends real-time telemetry to `POST /api/device`.

---

## 📐 System Architecture

```mermaid
flowchart TD
    subgraph Client ["Client Browser Layer"]
        A[Proctor Dashboard<br/>index.html / dashboard.js]
        B[Candidate Session / Exam Portal<br/>login.html / exam.html]
    end

    subgraph Backend ["Waitress WSGI Backend Layer (:5000)"]
        C[REST API Router<br/>backend/server.py]
        D[In-Memory Session Registry]
        E[(SQLite DB<br/>exam_guardian.db)]
        F[Isolated Storage<br/>evidence/*.jpg]
        R[PDF Report Engine<br/>backend/report_generator.py]
    end

    subgraph Vision ["Edge AI Vision Subsystem"]
        G[Webcam / DirectShow Device] --> H[OpenCV Capture Loop]
        H --> I[YOLOv8n + ByteTrack Inference]
        H --> HP[Dual-Cascade Head-Pose Analysis]
        I --> J[Temporal Consistency Check<br/>3/8 Hits & Cooldown]
        HP --> J
        J --> K[Async Network Worker Queue]
    end

    subgraph Hardware ["Hardware IoT Scanner"]
        ESP[ESP32 Microcontroller<br/>backend/ESP32_code.c++] -- "BLEScan (2.4 GHz)" --> BLE[Rogue Smartwatch/Phone]
        ESP -- "POST /api/device" --> C
    end

    K -- "POST /api/state & /api/violation" --> C
    A -- "GET /api/state & /api/stats (2.5s poll)" --> C
    A -- "PATCH /api/violations/:id" --> C
    A -- "GET /api/report/:sid/pdf" --> R
    B -- "POST /api/login & /api/submit_exam" --> C
    C --> D
    C --> E
    C --> F
    C --> R
    F -- "GET /api/evidence/:file" --> A
```

---

## 🚀 Quick Start Guide (Windows)

### Prerequisites
- Windows 10/11
- Python 3.10+ (installed and added to PATH)
- Standard USB Webcam or integrated laptop camera

### 1. Activate Virtual Environment
Open PowerShell or Command Prompt in the repository root:
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\activate
```

### 2. Verify / Install Dependencies
```powershell
pip install -r requirements.txt
```

### 3. One-Click System Launcher
Before the first start, configure an initial Faculty account and a shared monitor/device token in the environment:

```powershell
$env:GUARDIAN_ADMIN_USER_ID="faculty-id"
$env:GUARDIAN_ADMIN_PASSWORD="<choose-a-strong-password>"
$env:GUARDIAN_API_TOKEN="<generate-a-long-random-token>"
```

The initial Faculty user is created only if that ID does not already exist. Configure the same `GUARDIAN_API_TOKEN` for `face_monitor.py` and the ESP32 firmware. Do not commit these values. Configure a persistent `GUARDIAN_SECRET_KEY` in production; an unset key is generated randomly at startup and invalidates browser sessions on restart.

Run the automated system launcher:
```powershell
python run_project.py
```
This script will:
1. Boot the Flask backend server.
2. Verify server health on `http://127.0.0.1:5000/health`.
3. Open the Enterprise Dashboard in your default web browser.
4. Launch the AI Computer Vision monitor (`backend/face_monitor.py`) with on-screen HUD.

---

## 🛠️ Manual Component Launch

If you prefer launching components in separate terminal windows:

### Terminal 1: Start Backend Server (Production WSGI - Waitress)
```powershell
cd backend
.\.venv\Scripts\activate

# Method A: Automatic Waitress WSGI runner
python server.py

# Method B: Direct Waitress CLI
waitress-serve --port=5000 server:app
```
- **Dashboard URL**: [http://127.0.0.1:5000/](http://127.0.0.1:5000/)
- **Health Check**: [http://127.0.0.1:5000/health](http://127.0.0.1:5000/health)
- **Admin Panel**: [http://127.0.0.1:5000/admin](http://127.0.0.1:5000/admin)
- **Candidate Login**: [http://127.0.0.1:5000/login](http://127.0.0.1:5000/login)

### Terminal 2: Start Camera Monitor
```powershell
cd backend
.\.venv\Scripts\activate
python face_monitor.py --session DEMO_SESSION --camera 0
```
- Press **Q** in the camera window to stop monitoring.
- To run headless or in test mode:
  ```powershell
  python face_monitor.py --session DEMO_SESSION --headless --test-frames 50
  ```

---

## 📡 API Reference Documentation

| Method | Endpoint | Description | Status Codes |
|---|---|---|---|
| `GET` | `/health` | Application status, database probe, and session counts | `200` |
| `GET` | `/api/state?session_id=<ID>` | Retrieves current live camera telemetry and tracked people | `200` |
| `POST` | `/api/state` | Receives state payload from vision monitor (bearer token required) | `200`, `400`, `401`, `503` |
| `POST` | `/api/violation` | Records a review event and stores base64 screenshot evidence (bearer token required) | `201`, `400`, `401`, `503` |
| `GET` | `/api/violations?session_id=<ID>` | Retrieves recent violations with filtering and evidence URLs | `200` |
| `PATCH` | `/api/violations/<id>` | Updates review status (`PENDING`, `REVIEWED`, `DISMISSED`) | `200`, `400`, `404` |
| `GET` | `/api/stats?session_id=<ID>` | Summary statistics, category breakdowns, and risk index | `200` |
| `GET` | `/api/sessions` | Lists all active and historical monitoring sessions | `200` |
| `GET` | `/api/evidence/<filename>` | Securely serves stored evidence JPEG images | `200`, `404` |
| `GET` | `/api/evidence_list?session_id=<ID>` | Returns gallery metadata for all saved snapshots | `200` |
| `GET` | `/api/users` | Lists enrolled student and faculty accounts | `200` |
| `POST` | `/api/add_user` | Enrolls a new user with PBKDF2-SHA256 password hash | `201`, `400`, `409` |
| `DELETE`| `/api/delete_user/<uid>` | Deletes an enrolled user account | `200`, `404` |
| `POST` | `/api/login` | Authenticates Student, Faculty, or Employee credentials and starts a browser session | `200`, `401` |
| `POST` | `/api/logout` | Ends the current browser session | `200` |
| `POST` | `/api/device` | Receives ESP32 BLE telemetry (bearer token required) | `200`, `401`, `503` |
| `POST` | `/api/submit_exam` | Records candidate assessment responses | `200`, `400` |

Management/dashboard APIs and pages require a Faculty or Employee login. Candidate `/session` and browser-stream APIs require an authenticated browser session. `POST /api/state`, `POST /api/violation`, `POST /api/device`, and monitor session-config reads require `Authorization: Bearer <GUARDIAN_API_TOKEN>`; they fail closed when the token is unset. `GET /health`, login/logout, and static assets remain public.

---

## 🧪 Testing & Verification

Comprehensive automated test suites are included in the repository:

### 1. Backend & Schema Test Suite
```powershell
cd backend
python test_backend.py
```
- Verifies public-route access, Student/Staff authorization, legacy-hash upgrade, PBKDF2 enrollment, session logout, and fail-closed bearer-token ingestion.

### 2. End-to-End Live Network Test Suite
```powershell
# Configure GUARDIAN_ADMIN_USER_ID, GUARDIAN_ADMIN_PASSWORD, and
# GUARDIAN_API_TOKEN; run while server.py is running.
cd backend
python verify_e2e.py
```
- Asserts live HTTP delivery of HTML templates, CSS tokens, and JS controllers.
- Tests multi-part base64 image decoding and evidence file retrieval.
- Validates candidate exam submission and session telemetry.

---

## ⚙️ Configuration Reference

Important configuration settings are centralized at the top of `backend/face_monitor.py` and `backend/server.py`:

| Parameter | Default | Location | Description |
|---|---|---|---|
| `SERVER_URL` | `http://127.0.0.1:5000` | `backend/face_monitor.py` | Target backend API server |
| `MODEL_PATH` | `yolov8n.pt` | `backend/face_monitor.py` | Path to YOLO model weights |
| `CAMERA_INDEX` | `0` | `backend/face_monitor.py` | Video capture device index |
| `PERSON_CONFIDENCE` | `0.35` | `backend/face_monitor.py` | Minimum detection confidence for person class |
| `PHONE_CONFIDENCE` | `0.25` | `backend/face_monitor.py` | Minimum detection confidence for cell phone class |
| `PHONE_HITS_REQUIRED` | `3` | `backend/face_monitor.py` | Number of hits in 8-frame window to trigger review |
| `EVENT_COOLDOWN_SECONDS` | `15.0` | `backend/face_monitor.py` | Cooldown period between duplicate event alerts |
| `MAX_CONTENT_LENGTH` | `12 MB` | `backend/server.py` | Maximum allowed HTTP request body size |

---

## 🔒 Security, Privacy & Compliance

- **No Remote Video Cloud Upload**: Raw camera feeds are analyzed strictly on the local machine at the edge. Only lightweight telemetry states and low-resolution evidence snapshots of flagged moments are transmitted to the server.
- **Evidence Storage Isolation**: Evidence screenshots are stored in `/evidence` using sanitized filenames (`secure_filename`). Direct filesystem paths are never exposed over public API endpoints.
- **Human-in-the-Loop Safeguards**: Detections are explicitly titled as **Review Candidates**. Proctors can mark events as **Verified** or **Dismissed** through the dashboard interface.
- **Credential Protection**: Passwords are stored with Werkzeug PBKDF2-SHA256 hashes; legacy SHA-256 hashes are upgraded after successful login. Only the exact known legacy demo accounts with their unchanged default digests are removed at startup.
- **Server-side authorization**: Faculty and Employee roles can access monitoring and management APIs; Student accounts are limited to the candidate page and authenticated browser-stream APIs. Socket.IO accepts authenticated staff only and sends live events to the staff room.
- **Device/monitor authentication**: Sensor and monitor submissions require the configured bearer token. Same-origin Socket.IO is used by default; configure `GUARDIAN_CORS_ORIGINS` only for explicit trusted origins.
- **Session security**: Set a persistent random `GUARDIAN_SECRET_KEY` for deployments. Cookies are HttpOnly and SameSite=Lax, and Secure for HTTPS requests or when `GUARDIAN_COOKIE_SECURE=1`.

---

## 🩺 Troubleshooting Guide

### 1. Camera Could Not Be Opened
- **Symptom**: `face_monitor.py` logs `Camera index 0 could not be opened.`
- **Fix**: Check if another application (Zoom, Teams, Camera app) is using the webcam. Alternatively, try passing `--camera 1` or `--camera 2`.
- You can also run in synthetic test mode using:
  ```powershell
  cd backend
  python face_monitor.py --test-frames 20 --headless
  ```

### 2. SQLite Database Locking
- **Symptom**: `OperationalError: database is locked`.
- **Fix**: The backend initializes SQLite with `timeout=10.0` and utilizes short-lived transaction contexts. Avoid opening the `.db` file in external locking GUI editors while tests are actively executing.

### 3. Port 5000 Already in Use
- **Fix**: Run `server.py` on an alternative port:
  ```powershell
  $env:PORT="5001"
  python server.py
  ```

---

## 🚀 Deployment & Production Readiness
1. **Production WSGI Active**: The system now utilizes [Waitress](https://docs.pylonsproject.org/projects/waitress/en/stable/) as its high-performance, multi-threaded production WSGI server. It serves requests concurrently on Windows across 16 worker threads without requiring Gunicorn/POSIX dependencies.
2. **Reverse Proxy Configuration (Optional)**: For public production domains, place Nginx or Caddy in front of Waitress (`http://127.0.0.1:5000`) for SSL/TLS termination and HTTP/2 support.

### Docker

Build from the repository root so the backend image can include the frontend templates and assets:

```sh
docker build -f backend/Dockerfile -t ai-exam-office-guardian .
docker run --rm -p 7860:7860 --env-file .env ai-exam-office-guardian
```

The backend container listens on port `7860`.
