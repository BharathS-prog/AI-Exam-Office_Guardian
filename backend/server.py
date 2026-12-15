import os
import sys
import time
import json
import hashlib
import hmac
import secrets
import atexit
import signal
import base64
import logging
import sqlite3
import threading
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from flask import Flask, jsonify, render_template, request, send_from_directory, Response, session, redirect, url_for, has_request_context
from flask.sessions import SecureCookieSessionInterface
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from flask_cors import CORS
from report_generator import generate_session_pdf

try:
    import psutil
except ImportError:
    psutil = None

# ---------------------------------------------------------------------------
# Configuration & Paths (Supports Persistent Disk via GUARDIAN_DATA_DIR)
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"
DATA_DIR = Path(os.environ.get("GUARDIAN_DATA_DIR") or BASE_DIR)
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "exam_guardian.db"
EVIDENCE_DIR = DATA_DIR / "evidence"
EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

# Logging configuration
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("GuardianServer")

app = Flask(
    __name__,
    template_folder=str(FRONTEND_DIR / "templates"),
    static_folder=str(FRONTEND_DIR / "static")
)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024  # 12 MB max request body
cors_origins = [origin.strip() for origin in os.environ.get("GUARDIAN_CORS_ORIGINS", "").split(",") if origin.strip()]
if "*" in cors_origins:
    raise ValueError("GUARDIAN_CORS_ORIGINS must contain explicit origins, not '*'.")
if cors_origins:
    CORS(app, origins=cors_origins, supports_credentials=True)
secret_key = os.environ.get("GUARDIAN_SECRET_KEY")
if not secret_key:
    secret_key = secrets.token_urlsafe(32)
    logger.warning("GUARDIAN_SECRET_KEY is unset; using an ephemeral session secret. Sessions will not survive restarts.")
app.config["SECRET_KEY"] = secret_key
app.config["SESSION_COOKIE_HTTPONLY"] = True
cookie_samesite = os.environ.get("GUARDIAN_COOKIE_SAMESITE", "Lax").strip()
app.config["SESSION_COOKIE_SAMESITE"] = cookie_samesite
app.config["SESSION_COOKIE_SECURE"] = (
    cookie_samesite.lower() == "none"
    or os.environ.get("GUARDIAN_COOKIE_SECURE", "").strip().lower() in ("1", "true", "yes", "on")
)
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=12)
API_TOKEN = os.environ.get("GUARDIAN_API_TOKEN", "")
STAFF_SOCKET_ROOM = "guardian_staff"
_SOCKET_LOCK = threading.Lock()
ACTIVE_STAFF_SOCKETS = {}


class HTTPSAwareSessionInterface(SecureCookieSessionInterface):
    def get_cookie_secure(self, app):
        return app.config["SESSION_COOKIE_SECURE"] or (
            has_request_context() and request.is_secure
        )


app.session_interface = HTTPSAwareSessionInterface()
API_BASE_URL = (
    os.environ.get("VITE_API_URL")
    or os.environ.get("NEXT_PUBLIC_API_URL")
    or ""
).rstrip("/")

try:
    from flask_socketio import SocketIO
    socketio = SocketIO(app, cors_allowed_origins=cors_origins or None, async_mode="threading", logger=False, engineio_logger=False)
except ImportError:
    socketio = None

STARTUP_STAGES = {
    "dependencies": "READY",
    "database": "PENDING",
    "models": "ON_DEMAND",
    "realtime_ws": "READY" if socketio is not None else "HTTP_POLLING",
    "server": "INITIALIZING"
}

_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMIT_BUCKETS = {}


def _check_rate_limit(key, max_calls=30, window_sec=10.0):
    now = time.monotonic()
    with _RATE_LIMIT_LOCK:
        bucket = _RATE_LIMIT_BUCKETS.get(key, [])
        bucket = [t for t in bucket if now - t < window_sec]
        if len(bucket) >= max_calls:
            _RATE_LIMIT_BUCKETS[key] = bucket
            return False
        bucket.append(now)
        _RATE_LIMIT_BUCKETS[key] = bucket
        return True


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.context_processor
def inject_frontend_config():
    return {"api_base_url": API_BASE_URL}


def _is_staff_role(role):
    return str(role or "").strip().lower() in ("faculty", "employee")


def _valid_api_token():
    if not API_TOKEN:
        return False, "GUARDIAN_API_TOKEN is not configured"
    auth_header = request.headers.get("Authorization", "")
    scheme, _, supplied = auth_header.partition(" ")
    if scheme.lower() != "bearer" or not supplied:
        return False, "Bearer token required"
    return hmac.compare_digest(supplied.encode("utf-8"), API_TOKEN.encode("utf-8")), "Invalid bearer token"


@app.before_request
def enforce_access_control():
    endpoint = request.endpoint
    if endpoint in ("static", "health", "login_page", "login_api", "logout"):
        return None

    if endpoint in ("update_state", "add_violation", "record_device_scan", "get_monitor_session_config"):
        valid, reason = _valid_api_token()
        if valid:
            return None
        if not API_TOKEN:
            return jsonify({"ok": False, "error": reason}), 503
        return jsonify({"ok": False, "error": reason}), 401

    user_role = session.get("role")
    if endpoint == "session_page":
        if user_role and str(user_role).lower() == "student":
            return None
        if user_role:
            return jsonify({"ok": False, "error": "Student account required"}), 403
    elif endpoint in ("process_browser_frame", "stop_browser_stream"):
        if user_role:
            if str(user_role).lower() == "student":
                data = request.get_json(silent=True) or {}
                requested_session = str(data.get("session_id") or "DEMO_SESSION").strip().upper()
                expected_session = f"STU_{session.get('user_id', '')}".upper()
                if requested_session != expected_session:
                    return jsonify({"ok": False, "error": "Candidate session access denied"}), 403
            return None
    elif _is_staff_role(user_role):
        return None

    if endpoint in ("dashboard_page", "proctor_dashboard_page", "admin_page") and user_role:
        return redirect(url_for("session_page"))
    if endpoint in ("dashboard_page", "proctor_dashboard_page", "admin_page", "session_page"):
        return redirect(url_for("login_page", next=request.full_path))
    if user_role:
        return jsonify({"ok": False, "error": "Staff account required"}), 403
    return jsonify({"ok": False, "error": "Authentication required"}), 401


if socketio is not None:
    @socketio.on("connect")
    def authorize_socket_connection(auth=None):
        if not _is_staff_role(session.get("role")):
            return False
        from flask_socketio import join_room
        join_room(STAFF_SOCKET_ROOM)
        with _SOCKET_LOCK:
            ACTIVE_STAFF_SOCKETS.setdefault(session.get("user_id"), set()).add(request.sid)


    @socketio.on("disconnect")
    def remove_socket_connection():
        with _SOCKET_LOCK:
            for user_sids in ACTIVE_STAFF_SOCKETS.values():
                user_sids.discard(request.sid)
            for user_id in [uid for uid, sids in ACTIVE_STAFF_SOCKETS.items() if not sids]:
                ACTIVE_STAFF_SOCKETS.pop(user_id, None)


def _disconnect_user_sockets(user_id):
    if socketio is None or not user_id:
        return
    with _SOCKET_LOCK:
        socket_sids = list(ACTIVE_STAFF_SOCKETS.pop(user_id, set()))
    for sid in socket_sids:
        try:
            socketio.server.disconnect(sid, namespace="/")
        except Exception:
            logger.debug("Unable to disconnect expired Socket.IO client")

# In-memory live state registry per session ID
# Format: { session_id: { "timestamp": iso, "people": [...], "people_count": int, "camera_active": bool, ... } }
live_sessions = {}
SERVER_START_TIME = time.monotonic()
API_ERRORS_COUNT = 0


# ---------------------------------------------------------------------------
# Managed Camera Subprocess Controller (Phase 1)
# ---------------------------------------------------------------------------
class CameraManager:
    """Thread-safe singleton managing the face_monitor.py child process."""
    def __init__(self):
        self._lock = threading.Lock()
        self.proc = None
        self.session_id = "DEMO_SESSION"
        self.desired_running = False
        self.status = "STOPPED"
        self.restart_count = 0
        self.max_restarts = 3
        self.last_error = None
        self.started_at = None
        self._supervisor_started = False

    def _ensure_supervisor(self):
        if self._supervisor_started:
            return
        self._supervisor_started = True
        t = threading.Thread(target=self._supervisor_loop, daemon=True)
        t.start()

    def _supervisor_loop(self):
        while True:
            time.sleep(2.5)
            with self._lock:
                if not self.desired_running or self.proc is None:
                    continue
                rc = self.proc.poll()
                if rc is not None:
                    # Process exited
                    if rc == 0:
                        logger.info("[CameraManager] Camera monitor exited cleanly (code 0).")
                        self.desired_running = False
                        self.status = "STOPPED"
                        self.proc = None
                    else:
                        self.last_error = f"Monitor exited unexpectedly with code {rc}"
                        logger.warning("[CameraManager] %s", self.last_error)
                        if self.restart_count < self.max_restarts:
                            self.restart_count += 1
                            self.status = "RESTARTING"
                            logger.info("[CameraManager] Restarting camera monitor (attempt %d/%d)...",
                                        self.restart_count, self.max_restarts)
                            self._spawn_locked(self.session_id)
                        else:
                            self.status = "ERROR"
                            self.desired_running = False
                            self.proc = None
                            logger.error("[CameraManager] Max restarts (%d) reached. Stopped.", self.max_restarts)

    def _spawn_locked(self, session_id, headless=None):
        venv_py = BASE_DIR / ".venv" / "Scripts" / "python.exe"
        if not venv_py.is_file():
            venv_py = BASE_DIR / "venv" / "Scripts" / "python.exe"
        py_exec = str(venv_py) if venv_py.is_file() else sys.executable
        script_path = str(BASE_DIR / "face_monitor.py")
        cmd = [py_exec, script_path, "--session", session_id, "--managed"]
        if headless is None:
            headless = os.environ.get("GUARDIAN_HEADLESS", "0") == "1"
        if headless:
            cmd.append("--headless")

        self.proc = subprocess.Popen(
            cmd,
            cwd=str(BASE_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
        self.session_id = session_id
        self.status = "RUNNING"
        self.started_at = datetime.now().isoformat(timespec="seconds")
        logger.info("[CameraManager] Started face_monitor.py (PID %d, session=%s)", self.proc.pid, session_id)

    def start(self, session_id="DEMO_SESSION", headless=None):
        sid = str(session_id or "DEMO_SESSION").strip().upper()
        if sid == "ALL":
            sid = "DEMO_SESSION"
        with self._lock:
            self._ensure_supervisor()
            if self.proc is not None and self.proc.poll() is None:
                if self.session_id == sid:
                    return {
                        "ok": True,
                        "already_running": True,
                        "pid": self.proc.pid,
                        "session_id": self.session_id,
                        "status": self.status
                    }
                # Switching session: stop old cleanly first
                self._terminate_locked()

            self.desired_running = True
            self.restart_count = 0
            self.last_error = None
            try:
                self._spawn_locked(sid, headless=headless)
                return {
                    "ok": True,
                    "already_running": False,
                    "pid": self.proc.pid,
                    "session_id": self.session_id,
                    "status": self.status
                }
            except Exception as exc:
                self.status = "ERROR"
                self.last_error = str(exc)
                self.desired_running = False
                logger.exception("[CameraManager] Failed to start camera monitor: %s", exc)
                return {"ok": False, "error": str(exc), "status": "ERROR"}

    def _terminate_locked(self):
        if self.proc is not None:
            try:
                if self.proc.poll() is None:
                    self.proc.terminate()
                    try:
                        self.proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        self.proc.kill()
            except Exception as exc:
                logger.warning("[CameraManager] Error terminating camera process: %s", exc)
            finally:
                self.proc = None

    def stop(self):
        with self._lock:
            self.desired_running = False
            self._terminate_locked()
            self.status = "STOPPED"
            if self.session_id in live_sessions:
                live_sessions[self.session_id]["camera_active"] = False
                live_sessions[self.session_id]["status"] = "STOPPED"
            logger.info("[CameraManager] Camera monitor stopped.")
            return {"ok": True, "status": "STOPPED", "session_id": self.session_id}

    def get_status(self):
        with self._lock:
            alive = self.proc is not None and self.proc.poll() is None
            pid = self.proc.pid if alive else None
            if not alive and self.status == "RUNNING" and not self.desired_running:
                self.status = "STOPPED"
            live = live_sessions.get(self.session_id, {})
            return {
                "running": alive,
                "pid": pid,
                "session_id": self.session_id,
                "status": "RUNNING" if alive else self.status,
                "restart_count": self.restart_count,
                "last_error": self.last_error,
                "started_at": self.started_at,
                "camera_active": bool(alive and live.get("camera_active", False)),
                "camera_backend": live.get("camera_backend", "UNKNOWN"),
                "camera_index": live.get("camera_index", 0),
                "is_black_screen": live.get("is_black_screen", False),
                "inference_ready": live.get("inference_ready", False),
                "display_fps": live.get("display_fps", 0.0),
                "inference_fps": live.get("inference_fps", 0.0),
                "inference_latency_ms": live.get("inference_latency_ms", 0.0),
                "models": live.get("models", {}),
                "last_heartbeat": live.get("received_at")
            }


camera_manager = CameraManager()
atexit.register(camera_manager.stop)

# ---------------------------------------------------------------------------
# Centralized Session-Type Configuration (Phase 6)
# ---------------------------------------------------------------------------
SESSION_TYPE_CONFIGS = {
    "EXAM": {
        "session_type": "EXAM",
        "label": "Exam Session",
        "subject_label": "Candidate",
        "reviewer_label": "Proctor",
        "description": "Strict academic proctoring: monitors smartphones, books/notes, head turns, hand-to-ear gestures, and unauthorized persons.",
        "rules": {
            "detect_phone": True,
            "detect_book_notes": True,
            "detect_head_turn": True,
            "detect_hand_to_ear": True,
            "detect_multi_person": True,
            "detect_ble": True
        },
        "thresholds": {
            "phone_conf": 0.60,
            "phone_hits_required": 4,
            "head_turn_seconds": 3.0
        }
    },
    "OFFICE": {
        "session_type": "OFFICE",
        "label": "Office Session",
        "subject_label": "Employee",
        "reviewer_label": "Supervisor",
        "description": "Workplace compliance monitoring: tracks presence and unauthorized mobile device usage while permitting notebooks and normal collaboration.",
        "rules": {
            "detect_phone": True,
            "detect_book_notes": False,
            "detect_head_turn": False,
            "detect_hand_to_ear": False,
            "detect_multi_person": False,
            "detect_ble": True
        },
        "thresholds": {
            "phone_conf": 0.65,
            "phone_hits_required": 5,
            "head_turn_seconds": 5.0
        }
    }
}


def normalize_session_type(val):
    st = str(val or "EXAM").strip().upper()
    return st if st in SESSION_TYPE_CONFIGS else "EXAM"


def get_session_config(session_type):
    return SESSION_TYPE_CONFIGS[normalize_session_type(session_type)]

# ---------------------------------------------------------------------------
# Database Utilities & Migration
# ---------------------------------------------------------------------------
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA temp_store=MEMORY;")
    except Exception:
        pass
    return conn

def init_db():
    """Initializes tables and performs idempotent schema migrations."""
    logger.info("Verifying and migrating database schema...")
    with get_db() as conn:
        cur = conn.cursor()
        
        # 1. Violations table
        cur.execute("""
            CREATE TABLE IF NOT EXISTS violations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT DEFAULT 'DEMO_SESSION',
                user_id TEXT NOT NULL,
                violation_type TEXT NOT NULL,
                score INTEGER DEFAULT 0,
                status TEXT DEFAULT 'PENDING',
                timestamp TEXT NOT NULL,
                evidence_path TEXT
            )
        """)
        
        # Inspect columns for existing violations table
        cur.execute("PRAGMA table_info(violations)")
        existing_cols = {row["name"] for row in cur.fetchall()}
        
        if "session_id" not in existing_cols:
            logger.info("Migrating violations: Adding session_id column")
            cur.execute("ALTER TABLE violations ADD COLUMN session_id TEXT DEFAULT 'DEMO_SESSION'")
        if "score" not in existing_cols:
            logger.info("Migrating violations: Adding score column")
            cur.execute("ALTER TABLE violations ADD COLUMN score INTEGER DEFAULT 0")
        if "status" not in existing_cols:
            logger.info("Migrating violations: Adding status column")
            cur.execute("ALTER TABLE violations ADD COLUMN status TEXT DEFAULT 'PENDING'")

        # 2. Users table
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                role TEXT DEFAULT 'Student',
                password TEXT NOT NULL
            )
        """)
        
        # 3. Exam submissions table
        cur.execute("""
            CREATE TABLE IF NOT EXISTS exam_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                student_id TEXT NOT NULL,
                answers_json TEXT,
                submitted_at TEXT NOT NULL
            )
        """)

        # 4. BLE Hardware RF Scans table (for ESP32 microcontroller scanner integration)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS ble_devices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT DEFAULT 'DEMO_SESSION',
                device_id TEXT NOT NULL,
                signal_strength INTEGER NOT NULL,
                proximity_level TEXT,
                last_seen TEXT NOT NULL
            )
        """)

        # 5. Sessions metadata & configuration table (Phase 3 & 6)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT UNIQUE NOT NULL,
                session_name TEXT,
                session_type TEXT DEFAULT 'EXAM',
                duration_minutes INTEGER DEFAULT 60,
                status TEXT DEFAULT 'ACTIVE',
                rules_json TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                ended_at TEXT
            )
        """)

        # Safe indexes for query performance (Phase 9)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_violations_session ON violations(session_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_violations_timestamp ON violations(timestamp)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_violations_status ON violations(status)")

        # Backfill existing historical violation sessions without altering existing records
        cur.execute("""
            SELECT session_id, MIN(timestamp) as first_ts, MAX(timestamp) as last_ts
            FROM violations
            WHERE session_id IS NOT NULL AND session_id != ''
            GROUP BY session_id
        """)
        for row in cur.fetchall():
            sid = row["session_id"]
            default_rules = json.dumps(SESSION_TYPE_CONFIGS["EXAM"]["rules"])
            cur.execute("""
                INSERT OR IGNORE INTO sessions
                (session_id, session_name, session_type, duration_minutes, status, rules_json, created_at, started_at)
                VALUES (?, ?, 'EXAM', 60, 'COMPLETED', ?, ?, ?)
            """, (sid, f"Session {sid}", default_rules, row["first_ts"] or datetime.now().isoformat(timespec="seconds"), row["first_ts"]))

        # Ensure DEMO_SESSION always exists as a valid session row
        cur.execute("""
            INSERT OR IGNORE INTO sessions
            (session_id, session_name, session_type, duration_minutes, status, rules_json, created_at, started_at)
            VALUES ('DEMO_SESSION', 'Default Demo Exam Session', 'EXAM', 60, 'ACTIVE', ?, ?, ?)
        """, (json.dumps(SESSION_TYPE_CONFIGS["EXAM"]["rules"]), datetime.now().isoformat(timespec="seconds"), datetime.now().isoformat(timespec="seconds")))
        
        # Remove only the two known legacy demo accounts if they still use
        # their exact weak default password digests.
        cur.execute(
            "DELETE FROM users WHERE (user_id = ? AND password = ?) OR (user_id = ? AND password = ?)",
            (
                "001", hashlib.sha256(b"1234").hexdigest(),
                "admin", hashlib.sha256(b"admin123").hexdigest()
            )
        )

        admin_user_id = os.environ.get("GUARDIAN_ADMIN_USER_ID", "").strip()
        admin_password = os.environ.get("GUARDIAN_ADMIN_PASSWORD", "")
        if admin_user_id and admin_password:
            cur.execute("SELECT 1 FROM users WHERE user_id = ?", (admin_user_id,))
            if not cur.fetchone():
                admin_name = os.environ.get("GUARDIAN_ADMIN_NAME", "Guardian Administrator").strip() or "Guardian Administrator"
                cur.execute(
                    "INSERT INTO users (user_id, name, role, password) VALUES (?, ?, 'Faculty', ?)",
                    (admin_user_id, admin_name, generate_password_hash(admin_password, method="pbkdf2:sha256"))
                )

        conn.commit()
    logger.info("Database initialized successfully.")

def safe_name(value):
    clean = "".join(ch for ch in str(value or "unknown") if ch.isalnum() or ch in ("-", "_"))
    return clean[:60] if clean else "unknown"

# ---------------------------------------------------------------------------
# Template / Page Routes
# ---------------------------------------------------------------------------
@app.get("/")
def dashboard_page():
    return render_template("index.html")

@app.get("/dashboard")
def proctor_dashboard_page():
    return render_template("index.html")

@app.get("/admin")
def admin_page():
    return render_template("admin.html")

@app.get("/login")
def login_page():
    return render_template("login.html")

@app.get("/session")
def session_page():
    return render_template(
        "session.html",
        current_user_id=session.get("user_id"),
        current_user_name=session.get("name")
    )


@app.get("/api/monitor/sessions/<session_id>/config")
def get_monitor_session_config(session_id):
    sid = str(session_id).strip().upper()
    with get_db() as conn:
        row = conn.execute(
            "SELECT session_type, status, rules_json FROM sessions WHERE session_id = ?",
            (sid,)
        ).fetchone()
    session_type = normalize_session_type(row["session_type"]) if row else "EXAM"
    config = dict(get_session_config(session_type))
    if row and row["rules_json"]:
        try:
            config["rules"] = json.loads(row["rules_json"])
        except (TypeError, ValueError):
            pass
    return jsonify({
        "ok": True,
        "session_type": session_type,
        "status": row["status"] if row else "ACTIVE",
        "config": config,
        "rules": config["rules"],
        "thresholds": config["thresholds"]
    })

# ---------------------------------------------------------------------------
# Health & Status API
# ---------------------------------------------------------------------------
@app.get("/health")
def health():
    db_ok = False
    violation_count = 0
    db_size_kb = 0.0
    try:
        if DB_PATH.is_file():
            db_size_kb = round(DB_PATH.stat().st_size / 1024.0, 1)
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM violations")
            violation_count = cur.fetchone()[0]
            db_ok = True
    except Exception as exc:
        logger.error("Health check database probe failed: %s", exc)

    # Evidence storage stats
    ev_files = 0
    ev_size_mb = 0.0
    try:
        if EVIDENCE_DIR.exists():
            jpgs = list(EVIDENCE_DIR.glob("*.jpg"))
            ev_files = len(jpgs)
            ev_size_mb = round(sum(f.stat().st_size for f in jpgs) / (1024.0 * 1024.0), 2)
    except Exception:
        pass

    # System CPU, RAM, and Disk telemetry
    cpu_pct = None
    ram_pct = None
    ram_used_mb = None
    disk_free_gb = None
    disk_total_gb = None
    disk_used_pct = None
    if psutil is not None:
        try:
            cpu_pct = round(psutil.cpu_percent(interval=None), 1)
            vm = psutil.virtual_memory()
            ram_pct = round(vm.percent, 1)
            ram_used_mb = round(vm.used / (1024.0 * 1024.0), 0)
            du = psutil.disk_usage(str(BASE_DIR))
            disk_free_gb = round(du.free / (1024.0 ** 3), 1)
            disk_total_gb = round(du.total / (1024.0 ** 3), 1)
            disk_used_pct = round(du.percent, 1)
        except Exception:
            pass

    cam_status = camera_manager.get_status()
    ve_models = {}
    try:
        from vision_engine import vision_engine
        ve_models = vision_engine.models_status
    except Exception:
        pass
    models_on_disk = {
        "detector": {"name": "yolov8s.pt" if (BASE_DIR / "yolov8s.pt").is_file() else "yolov8n.pt",
                     "exists": (BASE_DIR / "yolov8s.pt").is_file() or (BASE_DIR / "yolov8n.pt").is_file(),
                     "loaded": bool(cam_status.get("models", {}).get("detector", {}).get("loaded") or ve_models.get("detector", {}).get("loaded"))},
        "pose": {"name": "yolov8n-pose.pt",
                 "exists": (BASE_DIR / "yolov8n-pose.pt").is_file(),
                 "loaded": bool(cam_status.get("models", {}).get("pose", {}).get("loaded") or ve_models.get("pose", {}).get("loaded"))},
        "classifier": {"name": "guardian_classifier.pt",
                       "exists": (BASE_DIR / "guardian_classifier.pt").is_file(),
                       "loaded": bool(cam_status.get("models", {}).get("classifier", {}).get("loaded") or ve_models.get("classifier", {}).get("loaded"))}
    }

    return jsonify({
        "ok": True,
        "service": "AI Exam & Office Guardian Backend",
        "status": "healthy" if db_ok else "degraded",
        "uptime_seconds": round(time.monotonic() - SERVER_START_TIME, 1),
        "api_errors_count": API_ERRORS_COUNT,
        "database": {
            "connected": db_ok,
            "path": str(DB_PATH.name),
            "size_kb": db_size_kb,
            "wal_mode": True,
            "total_violations": violation_count
        },
        "startup_stages": STARTUP_STAGES,
        "evidence_dir_accessible": EVIDENCE_DIR.exists(),
        "evidence_storage": {
            "accessible": EVIDENCE_DIR.exists(),
            "file_count": ev_files,
            "total_size_mb": ev_size_mb
        },
        "system": {
            "cpu_percent": cpu_pct,
            "ram_percent": ram_pct,
            "ram_used_mb": ram_used_mb,
            "disk_free_gb": disk_free_gb,
            "disk_total_gb": disk_total_gb,
            "disk_used_percent": disk_used_pct
        },
        "camera": cam_status,
        "models": models_on_disk,
        "active_sessions": list(live_sessions.keys()),
        "timestamp": datetime.now().isoformat(timespec="seconds")
    })


# ---------------------------------------------------------------------------
# Camera Service Control API (Phase 1)
# ---------------------------------------------------------------------------
@app.get("/api/camera/status")
def get_camera_status():
    return jsonify({"ok": True, **camera_manager.get_status()})


@app.post("/api/camera/start")
def start_camera_service():
    data = request.get_json(silent=True) or {}
    session_id = data.get("session_id") or request.args.get("session_id") or "DEMO_SESSION"
    headless = data.get("headless")
    res = camera_manager.start(session_id=session_id, headless=headless)
    code = 200 if res.get("ok") else 500
    return jsonify(res), code


@app.post("/api/camera/stop")
def stop_camera_service():
    res = camera_manager.stop()
    return jsonify(res), 200

# ---------------------------------------------------------------------------
# Live Monitoring State API
# ---------------------------------------------------------------------------
@app.get("/api/state")
def get_state():
    session_id = request.args.get("session_id", "DEMO_SESSION").strip().upper()
    if session_id in live_sessions:
        return jsonify(live_sessions[session_id])
    
    return jsonify({
        "session_id": session_id,
        "timestamp": None,
        "people": [],
        "people_count": 0,
        "camera_active": False,
        "status": "AWAITING_MONITOR"
    })

@app.post("/api/state")
def update_state():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "JSON payload required"}), 400

    session_id = str(data.get("session_id") or "DEMO_SESSION").strip().upper()
    people = data.get("people", [])
    if not isinstance(people, list):
        return jsonify({"ok": False, "error": "'people' must be a list"}), 400

    people_count = data.get("people_count")
    if people_count is None:
        people_count = len(people)
    else:
        try:
            people_count = int(people_count)
        except (TypeError, ValueError):
            people_count = len(people)

    now_iso = datetime.now().isoformat(timespec="seconds")
    live_sessions[session_id] = {
        "session_id": session_id,
        "timestamp": str(data.get("timestamp") or now_iso),
        "people": people,
        "people_count": max(0, people_count),
        "camera_active": bool(data.get("camera_active", True)),
        "camera_index": data.get("camera_index", 0),
        "camera_backend": data.get("camera_backend", "UNKNOWN"),
        "is_black_screen": bool(data.get("is_black_screen", False)),
        "inference_ready": bool(data.get("inference_ready", True)),
        "detector_failed": bool(data.get("detector_failed", False)),
        "display_fps": float(data.get("display_fps", 0.0) or 0.0),
        "inference_fps": float(data.get("inference_fps", 0.0) or 0.0),
        "inference_latency_ms": float(data.get("inference_latency_ms", 0.0) or 0.0),
        "models": data.get("models") or {},
        "status": "ACTIVE" if people else "NO_PERSON_DETECTED",
        "received_at": now_iso
    }
    if socketio is not None:
        try:
            socketio.emit("state_update", live_sessions[session_id], to=STAFF_SOCKET_ROOM)
        except Exception:
            pass
    return jsonify({"ok": True, "session_id": session_id})


# ---------------------------------------------------------------------------
# Browser WebRTC/MediaDevices Frame Streaming API (Single-Link Mode)
# ---------------------------------------------------------------------------
@app.post("/api/stream/frame")
def process_browser_frame():
    """
    Receives a compressed JPEG frame from the browser getUserMedia() stream,
    runs shared VisionEngine (YOLOv8s + Pose + Classifier) with session rules,
    persists triggered events & evidence to SQLite/disk, and returns detections.
    """
    client_ip = request.remote_addr or "unknown"
    if not _check_rate_limit(f"stream:{client_ip}", max_calls=120, window_sec=10.0):
        return jsonify({"ok": False, "error": "Stream rate limit exceeded"}), 429

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "JSON payload required"}), 400

    session_id = str(data.get("session_id") or "DEMO_SESSION").strip().upper()
    if session_id == "ALL":
        session_id = "DEMO_SESSION"

    encoded = data.get("image")
    if not encoded or not isinstance(encoded, str):
        return jsonify({"ok": False, "error": "Missing 'image' base64 payload"}), 400

    try:
        if "," in encoded and "base64" in encoded:
            encoded = encoded.split(",", 1)[1]
        img_bytes = base64.b64decode(encoded.strip(), validate=False)
        if len(img_bytes) < 100 or len(img_bytes) > 2 * 1024 * 1024:
            return jsonify({"ok": False, "error": "Frame size out of bounds (100B - 2MB)"}), 400

        import cv2
        import numpy as np
        arr = np.frombuffer(img_bytes, dtype=np.uint8)
        frame_bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame_bgr is None or frame_bgr.size == 0:
            return jsonify({"ok": False, "error": "Invalid JPEG frame"}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Frame decode failed: {exc}"}), 400

    # Fetch session config from SQLite
    session_cfg = get_session_config("EXAM")
    session_status = "ACTIVE"
    try:
        with get_db() as conn:
            row = conn.execute("SELECT session_type, status, rules_json FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
            if row:
                stype = normalize_session_type(row["session_type"])
                session_cfg = dict(get_session_config(stype))
                session_status = row["status"] or "ACTIVE"
                if row["rules_json"]:
                    try:
                        session_cfg["rules"] = json.loads(row["rules_json"])
                    except Exception:
                        pass
            else:
                now_iso = datetime.now().isoformat(timespec="seconds")
                conn.execute("""
                    INSERT OR IGNORE INTO sessions
                    (session_id, session_name, session_type, duration_minutes, status, rules_json, created_at, started_at)
                    VALUES (?, ?, 'EXAM', 60, 'ACTIVE', ?, ?, ?)
                """, (session_id, f"Session {session_id}", json.dumps(session_cfg["rules"]), now_iso, now_iso))
                conn.commit()
    except Exception as exc:
        logger.warning("Could not load session config for %s: %s", session_id, exc)

    session_cfg["status"] = session_status

    from vision_engine import vision_engine
    res = vision_engine.process_frame(frame_bgr, session_id=session_id, session_config=session_cfg)
    if not res.get("ok"):
        return jsonify(res), 500

    now_iso = datetime.now().isoformat(timespec="seconds")
    people = res["people"]
    live_sessions[session_id] = {
        "session_id": session_id,
        "timestamp": now_iso,
        "people": people,
        "people_count": len(people),
        "camera_active": True,
        "camera_index": 0,
        "camera_backend": "BROWSER_MEDIA",
        "is_black_screen": False,
        "inference_ready": True,
        "detector_failed": False,
        "display_fps": float(data.get("display_fps", 0.0) or 0.0),
        "inference_fps": res["inference_fps"],
        "inference_latency_ms": res["inference_latency_ms"],
        "models": res["models"],
        "status": "ACTIVE" if people else "NO_PERSON_DETECTED",
        "received_at": now_iso,
    }

    # Persist any triggered events + evidence screenshot to disk & SQLite
    saved_events = []
    if res["events_triggered"]:
        try:
            with get_db() as conn:
                cur = conn.cursor()
                for ev in res["events_triggered"]:
                    file_ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                    fname = f"{safe_name(session_id)}_{safe_name(ev['user_id'])}_{file_ts}.jpg"
                    (EVIDENCE_DIR / fname).write_bytes(img_bytes)
                    ev_path = f"evidence/{fname}"
                    cur.execute("""
                        INSERT INTO violations
                        (session_id, user_id, violation_type, score, status, timestamp, evidence_path)
                        VALUES (?, ?, ?, ?, 'PENDING', ?, ?)
                    """, (session_id, ev["user_id"], ev["violation_type"], ev["score"], now_iso, ev_path))
                    saved_events.append({"id": cur.lastrowid, **ev, "evidence_path": ev_path, "evidence_url": f"/api/evidence/{fname}", "session_id": session_id, "timestamp": now_iso, "status": "PENDING"})
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to save browser stream event: %s", exc)

    STARTUP_STAGES["models"] = "LOADED"
    if socketio is not None:
        try:
            socketio.emit("state_update", live_sessions[session_id], to=STAFF_SOCKET_ROOM)
            for sev in saved_events:
                socketio.emit("violation_event", sev, to=STAFF_SOCKET_ROOM)
        except Exception:
            pass

    return jsonify({
        "ok": True,
        "session_id": session_id,
        "session_type": session_cfg.get("session_type", "EXAM"),
        "frame_w": res["frame_w"],
        "frame_h": res["frame_h"],
        "people": people,
        "objects": res["objects"],
        "events_triggered": saved_events,
        "inference_latency_ms": res["inference_latency_ms"],
        "inference_fps": res["inference_fps"],
        "models": res["models"],
    })


@app.post("/api/stream/stop")
def stop_browser_stream():
    data = request.get_json(silent=True) or {}
    session_id = str(data.get("session_id") or "DEMO_SESSION").strip().upper()
    if session_id in live_sessions:
        live_sessions[session_id]["camera_active"] = False
        live_sessions[session_id]["status"] = "STOPPED"
    try:
        from vision_engine import vision_engine
        vision_engine.clear_session(session_id)
    except Exception:
        pass
    return jsonify({"ok": True, "session_id": session_id, "status": "STOPPED"})

# ---------------------------------------------------------------------------
# Review Events & Violations API
# ---------------------------------------------------------------------------
@app.post("/api/violation")
def add_violation():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Invalid or missing JSON payload"}), 400

    session_id = str(data.get("session_id") or "DEMO_SESSION").strip().upper()
    user_id = str(data.get("user_id") or "Unknown").strip()
    violation_type = str(data.get("violation_type") or "REVIEW_REQUIRED").strip()

    try:
        score = int(float(data.get("score", 0)))
    except (TypeError, ValueError):
        score = 0

    timestamp = str(data.get("timestamp") or datetime.now().isoformat(timespec="seconds"))
    evidence_path = None

    # Handle optional base64 screenshot evidence
    encoded = data.get("screenshot")
    if encoded and isinstance(encoded, str):
        try:
            if "," in encoded and "base64" in encoded:
                encoded = encoded.split(",", 1)[1]
            image_bytes = base64.b64decode(encoded.strip(), validate=False)
            
            # Basic sanity check: image should be >= 100 bytes and <= 8MB
            if 100 <= len(image_bytes) <= 8 * 1024 * 1024:
                file_ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                fname = f"{safe_name(session_id)}_{safe_name(user_id)}_{file_ts}.jpg"
                full_path = EVIDENCE_DIR / fname
                full_path.write_bytes(image_bytes)
                # Store normalized path using forward slashes
                evidence_path = f"evidence/{fname}"
                logger.info("Saved evidence screenshot: %s (%d bytes)", fname, len(image_bytes))
            else:
                logger.warning("Rejected screenshot: size %d bytes out of acceptable bounds", len(image_bytes))
        except Exception as exc:
            logger.error("Failed to decode and save screenshot: %s", exc)
            evidence_path = None

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT OR IGNORE INTO sessions
                (session_id, session_name, session_type, duration_minutes, status, rules_json, created_at, started_at)
                VALUES (?, ?, 'EXAM', 60, 'ACTIVE', ?, ?, ?)
            """, (session_id, f"Session {session_id}", json.dumps(SESSION_TYPE_CONFIGS["EXAM"]["rules"]), timestamp, timestamp))
            cur.execute("""
                INSERT INTO violations
                (session_id, user_id, violation_type, score, status, timestamp, evidence_path)
                VALUES (?, ?, ?, ?, 'PENDING', ?, ?)
            """, (session_id, user_id, violation_type, score, timestamp, evidence_path))
            new_id = cur.lastrowid
            conn.commit()

        logger.info("Recorded violation #%d [%s] for %s in %s (score=%d)",
                    new_id, violation_type, user_id, session_id, score)

        event_obj = {
            "id": new_id,
            "session_id": session_id,
            "user_id": user_id,
            "violation_type": violation_type,
            "score": score,
            "status": "PENDING",
            "timestamp": timestamp,
            "evidence_path": evidence_path,
            "evidence_url": f"/api/evidence/{Path(evidence_path).name}" if evidence_path else None
        }
        if socketio is not None:
            try:
                socketio.emit("violation_event", event_obj, to=STAFF_SOCKET_ROOM)
            except Exception:
                pass

        return jsonify({
            "ok": True,
            **event_obj
        }), 201

    except Exception as exc:
        logger.exception("Database error while adding violation: %s", exc)
        return jsonify({"ok": False, "error": f"Database error: {str(exc)}"}), 500

@app.get("/api/violations")
def get_violations():
    session_id = request.args.get("session_id", "").strip().upper()
    limit = request.args.get("limit", 100, type=int)
    status_filter = request.args.get("status", "").strip().upper()
    category = request.args.get("category", "").strip()

    limit = max(1, min(limit, 500))

    query = "SELECT id, session_id, user_id, violation_type, score, status, timestamp, evidence_path FROM violations WHERE 1=1"
    params = []

    if session_id and session_id != "ALL":
        query += " AND session_id = ?"
        params.append(session_id)

    if status_filter:
        query += " AND status = ?"
        params.append(status_filter)

    if category:
        query += " AND violation_type LIKE ?"
        params.append(f"%{category}%")

    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    try:
        with get_db() as conn:
            rows = conn.execute(query, params).fetchall()
            results = []
            for r in rows:
                d = dict(r)
                if d.get("evidence_path"):
                    # Normalize backslashes if any remain
                    d["evidence_path"] = str(d["evidence_path"]).replace("\\", "/")
                    d["evidence_url"] = f"/api/evidence/{Path(d['evidence_path']).name}"
                else:
                    d["evidence_url"] = None
                results.append(d)
        return jsonify(results)
    except Exception as exc:
        logger.exception("Failed to query violations: %s", exc)
        return jsonify({"ok": False, "error": str(exc)}), 500

@app.patch("/api/violations/<int:violation_id>")
def update_violation_status(violation_id):
    data = request.get_json(silent=True) or {}
    new_status = str(data.get("status") or "").strip().upper()
    if new_status not in ("PENDING", "REVIEWED", "DISMISSED"):
        return jsonify({"ok": False, "error": "status must be PENDING, REVIEWED, or DISMISSED"}), 400

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE violations SET status = ? WHERE id = ?", (new_status, violation_id))
            if cur.rowcount == 0:
                return jsonify({"ok": False, "error": "Violation not found"}), 404
            conn.commit()
        return jsonify({"ok": True, "id": violation_id, "status": new_status})
    except Exception as exc:
        logger.exception("Failed to update violation #%d: %s", violation_id, exc)
        return jsonify({"ok": False, "error": str(exc)}), 500

# ---------------------------------------------------------------------------
# Sessions & Summary Stats API (Phase 3 & 6)
# ---------------------------------------------------------------------------
@app.get("/api/session_configs")
def get_all_session_configs():
    return jsonify({"ok": True, "configs": SESSION_TYPE_CONFIGS})


@app.get("/api/sessions")
def get_sessions():
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT id, session_id, session_name, session_type, duration_minutes, status, rules_json, created_at, started_at, ended_at
                FROM sessions
                ORDER BY created_at DESC
            """)
            meta_rows = {row["session_id"]: dict(row) for row in cur.fetchall()}

            cur.execute("""
                SELECT
                    session_id,
                    COUNT(*) as violation_count,
                    COUNT(DISTINCT user_id) as candidate_count,
                    MAX(timestamp) as last_activity,
                    MIN(timestamp) as first_activity
                FROM violations
                GROUP BY session_id
            """)
            viol_rows = {row["session_id"]: dict(row) for row in cur.fetchall()}

        merged = []
        all_ids = set(meta_rows.keys()) | set(viol_rows.keys()) | set(live_sessions.keys())

        for sid in sorted(all_ids):
            meta = meta_rows.get(sid, {})
            v_info = viol_rows.get(sid, {})
            live_info = live_sessions.get(sid, {})
            is_live = bool(sid in live_sessions and live_info.get("camera_active"))

            stype = normalize_session_type(meta.get("session_type", "EXAM"))
            cfg = get_session_config(stype)
            try:
                rules = json.loads(meta["rules_json"]) if meta.get("rules_json") else cfg["rules"]
            except Exception:
                rules = cfg["rules"]

            db_status = (meta.get("status") or ("ACTIVE" if is_live else "COMPLETED")).upper()
            if is_live and db_status not in ("PAUSED", "COMPLETED"):
                db_status = "ACTIVE"

            merged.append({
                "session_id": sid,
                "session_name": meta.get("session_name") or f"Session {sid}",
                "session_type": stype,
                "session_type_label": cfg["label"],
                "subject_label": cfg["subject_label"],
                "duration_minutes": meta.get("duration_minutes") or 60,
                "status": db_status,
                "rules": rules,
                "thresholds": cfg["thresholds"],
                "is_active": is_live,
                "people_count": live_info.get("people_count", 0) if is_live else 0,
                "candidate_count": v_info.get("candidate_count", 0),
                "violation_count": v_info.get("violation_count", 0),
                "created_at": meta.get("created_at") or v_info.get("first_activity"),
                "started_at": meta.get("started_at") or v_info.get("first_activity"),
                "ended_at": meta.get("ended_at"),
                "first_activity": v_info.get("first_activity") or meta.get("created_at"),
                "last_activity": live_info.get("timestamp") or v_info.get("last_activity") or meta.get("created_at")
            })

        # Sort active first, then most recent activity
        merged.sort(key=lambda x: (x["status"] == "ACTIVE", x["last_activity"] or ""), reverse=True)
        return jsonify(merged)
    except Exception as exc:
        logger.exception("Failed to retrieve sessions: %s", exc)
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.post("/api/sessions")
def create_session():
    data = request.get_json(silent=True) or {}
    raw_sid = str(data.get("session_id") or "").strip().upper()
    session_name = str(data.get("session_name") or "").strip()
    if not raw_sid:
        base_slug = safe_name(session_name or "SESSION").upper()[:16]
        raw_sid = f"{base_slug}_{datetime.now().strftime('%H%M%S')}"

    if not session_name:
        session_name = f"Session {raw_sid}"

    stype = normalize_session_type(data.get("session_type", "EXAM"))
    cfg = get_session_config(stype)
    try:
        duration = max(5, min(480, int(data.get("duration_minutes", 60))))
    except (TypeError, ValueError):
        duration = 60

    rules = data.get("rules") if isinstance(data.get("rules"), dict) else cfg["rules"]
    start_now = bool(data.get("start_now", False))
    status = "ACTIVE" if start_now else "SCHEDULED"
    now_iso = datetime.now().isoformat(timespec="seconds")
    started_at = now_iso if start_now else None

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id FROM sessions WHERE session_id = ?", (raw_sid,))
            if cur.fetchone():
                return jsonify({"ok": False, "error": f"Session '{raw_sid}' already exists."}), 409

            cur.execute("""
                INSERT INTO sessions
                (session_id, session_name, session_type, duration_minutes, status, rules_json, created_at, started_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (raw_sid, session_name, stype, duration, status, json.dumps(rules), now_iso, started_at))
            conn.commit()

        if start_now:
            camera_manager.start(session_id=raw_sid)

        return jsonify({
            "ok": True,
            "session_id": raw_sid,
            "session_name": session_name,
            "session_type": stype,
            "duration_minutes": duration,
            "status": status,
            "rules": rules
        }), 201
    except Exception as exc:
        logger.exception("Failed to create session: %s", exc)
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.get("/api/sessions/<session_id>")
def get_session_detail(session_id):
    sid = str(session_id).strip().upper()
    try:
        with get_db() as conn:
            cur = conn.cursor()
            meta = cur.execute("SELECT * FROM sessions WHERE session_id = ?", (sid,)).fetchone()
            v_rows = cur.execute("""
                SELECT id, user_id, violation_type, score, status, timestamp, evidence_path
                FROM violations WHERE session_id = ? ORDER BY id DESC LIMIT 100
            """, (sid,)).fetchall()
            v_stats = cur.execute("""
                SELECT COUNT(*) as total, COUNT(DISTINCT user_id) as candidates, MIN(timestamp) as first_ts, MAX(timestamp) as last_ts
                FROM violations WHERE session_id = ?
            """, (sid,)).fetchone()

        if not meta and not v_rows and sid not in live_sessions:
            return jsonify({"ok": False, "error": "Session not found"}), 404

        meta_d = dict(meta) if meta else {}
        stype = normalize_session_type(meta_d.get("session_type", "EXAM"))
        cfg = get_session_config(stype)
        try:
            rules = json.loads(meta_d["rules_json"]) if meta_d.get("rules_json") else cfg["rules"]
        except Exception:
            rules = cfg["rules"]

        events = []
        for r in v_rows:
            d = dict(r)
            if d.get("evidence_path"):
                d["evidence_path"] = str(d["evidence_path"]).replace("\\", "/")
                d["evidence_url"] = f"/api/evidence/{Path(d['evidence_path']).name}"
            else:
                d["evidence_url"] = None
            events.append(d)

        return jsonify({
            "ok": True,
            "session_id": sid,
            "session_name": meta_d.get("session_name") or f"Session {sid}",
            "session_type": stype,
            "config": cfg,
            "rules": rules,
            "duration_minutes": meta_d.get("duration_minutes") or 60,
            "status": meta_d.get("status") or ("ACTIVE" if sid in live_sessions else "COMPLETED"),
            "created_at": meta_d.get("created_at") or (v_stats["first_ts"] if v_stats else None),
            "started_at": meta_d.get("started_at") or (v_stats["first_ts"] if v_stats else None),
            "ended_at": meta_d.get("ended_at"),
            "violation_count": v_stats["total"] if v_stats else 0,
            "candidate_count": v_stats["candidates"] if v_stats else 0,
            "events": events
        })
    except Exception as exc:
        logger.exception("Failed to get session detail %s: %s", sid, exc)
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.patch("/api/sessions/<session_id>")
def update_session_state(session_id):
    sid = str(session_id).strip().upper()
    data = request.get_json(silent=True) or {}
    action = str(data.get("action") or "").strip().lower()
    new_status = str(data.get("status") or "").strip().upper()
    now_iso = datetime.now().isoformat(timespec="seconds")

    if action == "start" or action == "resume":
        new_status = "ACTIVE"
    elif action == "pause":
        new_status = "PAUSED"
    elif action == "stop" or action == "complete":
        new_status = "COMPLETED"

    try:
        with get_db() as conn:
            cur = conn.cursor()
            row = cur.execute("SELECT * FROM sessions WHERE session_id = ?", (sid,)).fetchone()
            if not row:
                # Auto-create if referencing an existing legacy/live session
                stype = normalize_session_type(data.get("session_type", "EXAM"))
                cfg = get_session_config(stype)
                cur.execute("""
                    INSERT INTO sessions (session_id, session_name, session_type, duration_minutes, status, rules_json, created_at)
                    VALUES (?, ?, ?, 60, ?, ?, ?)
                """, (sid, f"Session {sid}", stype, new_status or "ACTIVE", json.dumps(cfg["rules"]), now_iso))
                row = cur.execute("SELECT * FROM sessions WHERE session_id = ?", (sid,)).fetchone()

            updates = []
            params = []
            if new_status in ("SCHEDULED", "ACTIVE", "PAUSED", "COMPLETED"):
                updates.append("status = ?")
                params.append(new_status)
                if new_status == "ACTIVE" and not row["started_at"]:
                    updates.append("started_at = ?")
                    params.append(now_iso)
                if new_status == "COMPLETED":
                    updates.append("ended_at = ?")
                    params.append(now_iso)

            if "session_type" in data:
                stype = normalize_session_type(data["session_type"])
                updates.append("session_type = ?")
                params.append(stype)
            if isinstance(data.get("rules"), dict):
                updates.append("rules_json = ?")
                params.append(json.dumps(data["rules"]))
            if "duration_minutes" in data:
                updates.append("duration_minutes = ?")
                params.append(max(5, min(480, int(data["duration_minutes"]))))

            if updates:
                params.append(sid)
                cur.execute(f"UPDATE sessions SET {', '.join(updates)} WHERE session_id = ?", params)
                conn.commit()

        # Sync camera manager on start/stop actions
        if action == "start":
            camera_manager.start(session_id=sid)
        elif action in ("stop", "complete") and camera_manager.session_id == sid:
            camera_manager.stop()

        return jsonify({"ok": True, "session_id": sid, "status": new_status or row["status"]})
    except Exception as exc:
        logger.exception("Failed to update session %s: %s", sid, exc)
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.get("/api/analytics")
def get_analytics():
    session_id = request.args.get("session_id", "").strip().upper()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()
    event_type = request.args.get("event_type", "").strip()

    try:
        with get_db() as conn:
            cur = conn.cursor()
            where_clauses = []
            params = []
            if session_id and session_id != "ALL":
                where_clauses.append("session_id = ?")
                params.append(session_id)
            if start_date:
                where_clauses.append("substr(timestamp, 1, 10) >= ?")
                params.append(start_date[:10])
            if end_date:
                where_clauses.append("substr(timestamp, 1, 10) <= ?")
                params.append(end_date[:10])
            if event_type:
                where_clauses.append("violation_type LIKE ?")
                params.append(f"%{event_type}%")

            where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

            # Session aggregates
            total_sessions = cur.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            completed_sessions = cur.execute("SELECT COUNT(*) FROM sessions WHERE status = 'COMPLETED'").fetchone()[0]
            avg_duration = cur.execute("SELECT COALESCE(AVG(duration_minutes), 60) FROM sessions").fetchone()[0]

            # Filtered event aggregates
            total_events = cur.execute(f"SELECT COUNT(*) FROM violations {where_sql}", params).fetchone()[0]
            total_candidates = cur.execute(f"SELECT COUNT(DISTINCT user_id) FROM violations {where_sql}", params).fetchone()[0]

            # Categories
            cat_rows = cur.execute(
                f"SELECT violation_type as type, COUNT(*) as count FROM violations {where_sql} GROUP BY violation_type ORDER BY count DESC",
                params
            ).fetchall()

            # Risk distribution
            and_or = "AND" if where_sql else "WHERE"
            risk_high = cur.execute(f"SELECT COUNT(*) FROM violations {where_sql} {and_or} score >= 40", params).fetchone()[0]
            risk_medium = cur.execute(f"SELECT COUNT(*) FROM violations {where_sql} {and_or} score >= 20 AND score < 40", params).fetchone()[0]
            risk_low = cur.execute(f"SELECT COUNT(*) FROM violations {where_sql} {and_or} score < 20", params).fetchone()[0]

            # Review status counts
            reviewed_cnt = cur.execute(f"SELECT COUNT(*) FROM violations {where_sql} {and_or} status = 'REVIEWED'", params).fetchone()[0]
            pending_cnt = cur.execute(f"SELECT COUNT(*) FROM violations {where_sql} {and_or} status = 'PENDING'", params).fetchone()[0]
            dismissed_cnt = cur.execute(f"SELECT COUNT(*) FROM violations {where_sql} {and_or} status = 'DISMISSED'", params).fetchone()[0]

            # Evidence count
            with_ev = cur.execute(f"SELECT COUNT(*) FROM violations {where_sql} {and_or} evidence_path IS NOT NULL AND evidence_path != ''", params).fetchone()[0]

            # Daily activity trend
            daily_rows = cur.execute(
                f"SELECT substr(timestamp, 1, 10) as day, COUNT(*) as count FROM violations {where_sql} GROUP BY day ORDER BY day DESC LIMIT 14",
                params
            ).fetchall()

            # Session-wise breakdown
            sess_rows = cur.execute(
                f"SELECT session_id, COUNT(*) as count, COUNT(DISTINCT user_id) as candidates, MAX(score) as max_score FROM violations {where_sql} GROUP BY session_id ORDER BY count DESC",
                params
            ).fetchall()

            # Candidate-wise breakdown
            cand_rows = cur.execute(
                f"SELECT user_id, COUNT(*) as events, SUM(CASE WHEN status='REVIEWED' THEN 1 ELSE 0 END) as reviewed, MAX(score) as max_score FROM violations {where_sql} GROUP BY user_id ORDER BY events DESC LIMIT 15",
                params
            ).fetchall()

            # Filtered timeline
            timeline_rows = cur.execute(
                f"SELECT id, session_id, user_id, violation_type, score, status, timestamp FROM violations {where_sql} ORDER BY id DESC LIMIT 20",
                params
            ).fetchall()

        return jsonify({
            "ok": True,
            "filters": {
                "session_id": session_id or "ALL",
                "start_date": start_date,
                "end_date": end_date,
                "event_type": event_type
            },
            "summary": {
                "total_sessions": total_sessions,
                "completed_sessions": completed_sessions,
                "avg_duration_minutes": round(avg_duration, 1),
                "total_candidates": total_candidates,
                "total_events": total_events,
                "reviewed_count": reviewed_cnt,
                "pending_count": pending_cnt,
                "dismissed_count": dismissed_cnt,
                "with_evidence": with_ev,
                "evidence_retention_pct": round((with_ev / total_events) * 100.0, 1) if total_events > 0 else 100.0
            },
            "category_distribution": [dict(r) for r in cat_rows],
            "risk_distribution": {"high": risk_high, "medium": risk_medium, "low": risk_low},
            "daily_trends": [dict(r) for r in reversed(daily_rows)],
            "session_stats": [dict(r) for r in sess_rows],
            "candidate_stats": [dict(r) for r in cand_rows],
            "timeline": [dict(r) for r in timeline_rows]
        })
    except Exception as exc:
        logger.exception("Failed to build analytics: %s", exc)
        return jsonify({"ok": False, "error": str(exc)}), 500

@app.get("/api/stats")
def get_stats():
    session_id = request.args.get("session_id", "").strip().upper()
    try:
        with get_db() as conn:
            cur = conn.cursor()
            
            filter_sql = " WHERE session_id = ?" if (session_id and session_id != "ALL") else ""
            params = [session_id] if (session_id and session_id != "ALL") else []

            # Total violations
            cur.execute(f"SELECT COUNT(*) FROM violations {filter_sql}", params)
            total_violations = cur.fetchone()[0]

            # High priority (score >= 50 or review-required)
            cur.execute(
                f"SELECT COUNT(*) FROM violations {filter_sql} " + 
                ("AND" if filter_sql else "WHERE") + " (score >= 50 OR violation_type LIKE '%REVIEW%')",
                params
            )
            high_priority_count = cur.fetchone()[0]

            # Pending / Reviewed / Dismissed counts
            and_or_where = "AND" if filter_sql else "WHERE"
            cur.execute(
                f"SELECT COUNT(*) FROM violations {filter_sql} {and_or_where} status = 'PENDING'",
                params
            )
            pending_count = cur.fetchone()[0]

            cur.execute(
                f"SELECT COUNT(*) FROM violations {filter_sql} {and_or_where} status = 'REVIEWED'",
                params
            )
            reviewed_count = cur.fetchone()[0]

            cur.execute(
                f"SELECT COUNT(*) FROM violations {filter_sql} {and_or_where} status = 'DISMISSED'",
                params
            )
            dismissed_count = cur.fetchone()[0]

            # Risk distribution (High >= 40, Medium 20-39, Low < 20)
            cur.execute(
                f"SELECT COUNT(*) FROM violations {filter_sql} {and_or_where} score >= 40",
                params
            )
            risk_high = cur.fetchone()[0]

            cur.execute(
                f"SELECT COUNT(*) FROM violations {filter_sql} {and_or_where} score >= 20 AND score < 40",
                params
            )
            risk_medium = cur.fetchone()[0]

            cur.execute(
                f"SELECT COUNT(*) FROM violations {filter_sql} {and_or_where} score < 20",
                params
            )
            risk_low = cur.fetchone()[0]

            # Evidence retention count from DB
            cur.execute(
                f"SELECT COUNT(*) FROM violations {filter_sql} {and_or_where} evidence_path IS NOT NULL AND evidence_path != ''",
                params
            )
            with_evidence_count = cur.fetchone()[0]

            # Category distribution
            cur.execute(
                f"SELECT violation_type, COUNT(*) as count FROM violations {filter_sql} GROUP BY violation_type ORDER BY count DESC",
                params
            )
            categories = [{"type": row["violation_type"], "count": row["count"]} for row in cur.fetchall()]

            # Timeline of recent 15 events
            cur.execute(
                f"SELECT id, session_id, user_id, violation_type, score, status, timestamp FROM violations {filter_sql} ORDER BY id DESC LIMIT 15",
                params
            )
            recent_events = [dict(r) for r in cur.fetchall()]

            # BLE RF devices count (ESP32 scanner)
            cur.execute(f"SELECT COUNT(*) FROM ble_devices {filter_sql}", params)
            ble_count = cur.fetchone()[0]

        # Live stats
        if session_id and session_id != "ALL":
            active_people = live_sessions.get(session_id, {}).get("people_count", 0)
        else:
            active_people = sum(s.get("people_count", 0) for s in live_sessions.values())

        retention_pct = round((with_evidence_count / total_violations) * 100.0, 1) if total_violations > 0 else 100.0

        return jsonify({
            "ok": True,
            "session_id": session_id or "ALL",
            "people_currently_detected": active_people,
            "active_sessions_count": len(live_sessions),
            "total_review_events": total_violations,
            "high_priority_events": high_priority_count,
            "pending_review_count": pending_count,
            "reviewed_count": reviewed_count,
            "dismissed_count": dismissed_count,
            "ble_devices_count": ble_count,
            "risk_distribution": {
                "high": risk_high,
                "medium": risk_medium,
                "low": risk_low
            },
            "evidence_stats": {
                "with_evidence": with_evidence_count,
                "total_events": total_violations,
                "retention_pct": retention_pct
            },
            "category_distribution": categories,
            "recent_events": recent_events,
            "system_health": "ONLINE"
        })
    except Exception as exc:
        logger.exception("Failed to build stats: %s", exc)
        return jsonify({"ok": False, "error": str(exc)}), 500

# ---------------------------------------------------------------------------
# Evidence Storage & Gallery API
# ---------------------------------------------------------------------------
@app.get("/api/evidence/<path:filename>")
def serve_evidence(filename):
    clean_name = secure_filename(Path(filename).name)
    target = EVIDENCE_DIR / clean_name
    if not target.is_file():
        return jsonify({"ok": False, "error": "Evidence image not found"}), 404
    return send_from_directory(str(EVIDENCE_DIR), clean_name)

@app.get("/api/evidence_list")
def list_evidence():
    session_id = request.args.get("session_id", "").strip().upper()
    user_id = request.args.get("user_id", "").strip()
    limit = request.args.get("limit", 60, type=int)

    items = []
    try:
        with get_db() as conn:
            cur = conn.cursor()
            query = "SELECT id, session_id, user_id, violation_type, score, timestamp, evidence_path FROM violations WHERE evidence_path IS NOT NULL"
            params = []
            if session_id and session_id != "ALL":
                query += " AND session_id = ?"
                params.append(session_id)
            if user_id:
                query += " AND user_id = ?"
                params.append(user_id)
            query += " ORDER BY id DESC LIMIT ?"
            params.append(limit)

            rows = cur.execute(query, params).fetchall()
            for r in rows:
                raw_path = str(r["evidence_path"]).replace("\\", "/")
                fname = Path(raw_path).name
                file_path = EVIDENCE_DIR / fname
                exists = file_path.is_file()
                size = file_path.stat().st_size if exists else 0
                
                items.append({
                    "id": r["id"],
                    "session_id": r["session_id"],
                    "user_id": r["user_id"],
                    "violation_type": r["violation_type"],
                    "score": r["score"],
                    "timestamp": r["timestamp"],
                    "filename": fname,
                    "url": f"/api/evidence/{fname}",
                    "file_exists": exists,
                    "size_bytes": size
                })
        return jsonify(items)
    except Exception as exc:
        logger.exception("Failed to list evidence gallery: %s", exc)
        return jsonify({"ok": False, "error": str(exc)}), 500

# ---------------------------------------------------------------------------
# User Management & Authentication API
# ---------------------------------------------------------------------------
@app.get("/api/users")
def get_users():
    try:
        with get_db() as conn:
            rows = conn.execute("SELECT id, user_id, name, role FROM users ORDER BY id ASC").fetchall()
        return jsonify([dict(r) for r in rows])
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500

@app.post("/api/add_user")
def add_user():
    data = request.get_json(silent=True) or {}
    user_id = str(data.get("user_id") or "").strip()
    name = str(data.get("name") or "").strip()
    role = str(data.get("role") or "Student").strip()
    password = data.get("password")
    if not isinstance(password, str):
        password = ""

    if not user_id or not name or not password:
        return jsonify({"success": False, "message": "User ID, Name, and Password are required."}), 400

    if role not in ("Student", "Faculty", "Employee"):
        return jsonify({"success": False, "message": "Role must be Student, Faculty, or Employee."}), 400
    hashed = generate_password_hash(password, method="pbkdf2:sha256")

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id FROM users WHERE user_id = ?", (user_id,))
            if cur.fetchone():
                return jsonify({"success": False, "message": f"User ID '{user_id}' already exists."}), 409
            
            cur.execute("INSERT INTO users (user_id, name, role, password) VALUES (?, ?, ?, ?)",
                        (user_id, name, role, hashed))
            conn.commit()
        return jsonify({"success": True, "message": f"User '{name}' added successfully."}), 201
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500

@app.delete("/api/delete_user/<uid>")
def delete_user(uid):
    clean_uid = str(uid).strip()
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM users WHERE user_id = ?", (clean_uid,))
            conn.commit()
            if cur.rowcount == 0:
                return jsonify({"success": False, "message": "User not found."}), 404
        return jsonify({"success": True, "message": f"User '{clean_uid}' deleted."})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500

@app.post("/api/login")
def login_api():
    data = request.get_json(silent=True) or {}
    user_id = str(data.get("user_id") or "").strip()
    password = data.get("password")
    if not isinstance(password, str):
        password = ""

    if not user_id or not password:
        return jsonify({"success": False, "message": "Missing credentials"}), 400

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, user_id, name, role, password FROM users WHERE user_id = ?", (user_id,))
            user = cur.fetchone()
            if not user:
                return jsonify({"success": False, "message": "Invalid User ID or Password"}), 401

            role_names = {"student": "Student", "faculty": "Faculty", "employee": "Employee"}
            role = role_names.get(str(user["role"] or "Student").strip().lower())

            stored_password = user["password"]
            legacy_hash = len(stored_password) == 64 and all(c in "0123456789abcdef" for c in stored_password.lower())
            if legacy_hash:
                password_matches = hmac.compare_digest(hashlib.sha256(password.encode()).hexdigest(), stored_password.lower())
            else:
                try:
                    password_matches = check_password_hash(stored_password, password)
                except (TypeError, ValueError):
                    password_matches = False

            if not password_matches:
                return jsonify({"success": False, "message": "Invalid User ID or Password"}), 401
            if not role:
                return jsonify({"success": False, "message": "Invalid User ID or Password"}), 401
            if legacy_hash:
                cur.execute(
                    "UPDATE users SET password = ? WHERE id = ?",
                    (generate_password_hash(password, method="pbkdf2:sha256"), user["id"])
                )
                conn.commit()

            _disconnect_user_sockets(session.get("user_id"))
            session.clear()
            session["user_id"] = user["user_id"]
            session["name"] = user["name"]
            session["role"] = role
            session.permanent = True
            return jsonify({
                "success": True,
                "student_id": user["user_id"],
                "name": user["name"],
                "role": role
            })
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500


@app.post("/api/logout")
def logout():
    user_id = session.get("user_id")
    _disconnect_user_sockets(user_id)
    session.clear()
    return jsonify({"ok": True})

# ---------------------------------------------------------------------------
# Reporting Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/report/<session_id>")
def get_session_report(session_id):
    sid = str(session_id).strip().upper()
    try:
        with get_db() as conn:
            cur = conn.cursor()
            if sid == "ALL":
                rows = cur.execute("""
                    SELECT id, session_id, user_id, violation_type, score, status, timestamp, evidence_path
                    FROM violations ORDER BY id ASC
                """).fetchall()
            else:
                rows = cur.execute("""
                    SELECT id, session_id, user_id, violation_type, score, status, timestamp, evidence_path
                    FROM violations WHERE session_id = ? ORDER BY id ASC
                """, (sid,)).fetchall()
            
            violations = [dict(r) for r in rows]
            total_score = sum(v["score"] for v in violations)
            high_risk = any(v["score"] >= 50 for v in violations)

        return jsonify({
            "ok": True,
            "session_id": sid,
            "total_violations": len(violations),
            "cumulative_score": total_score,
            "high_risk": high_risk,
            "violations": violations
        })
    except Exception as exc:
        logger.exception("Failed to get report for %s: %s", sid, exc)
        return jsonify({"ok": False, "error": str(exc)}), 500

@app.get("/api/report/<session_id>/pdf")
def download_session_pdf(session_id):
    sid = str(session_id).strip().upper()
    try:
        with get_db() as conn:
            cur = conn.cursor()
            if sid == "ALL":
                rows = cur.execute("""
                    SELECT id, session_id, user_id, violation_type, score, status, timestamp, evidence_path
                    FROM violations ORDER BY id ASC
                """).fetchall()
            else:
                rows = cur.execute("""
                    SELECT id, session_id, user_id, violation_type, score, status, timestamp, evidence_path
                    FROM violations WHERE session_id = ? ORDER BY id ASC
                """, (sid,)).fetchall()
            violations = [dict(r) for r in rows]

        pdf_bytes = generate_session_pdf(session_id=sid, violations_data=violations)
        return Response(
            pdf_bytes,
            mimetype="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=guardian_audit_{sid}.pdf"}
        )
    except Exception as exc:
        logger.exception("Failed to generate PDF for %s: %s", sid, exc)
        return jsonify({"ok": False, "error": str(exc)}), 500
# ---------------------------------------------------------------------------
# Hardware IoT / ESP32 BLE Device Scanner API
# ---------------------------------------------------------------------------
@app.post("/api/device")
def record_device_scan():
    """Receives BLE RF signal scans from ESP32 microcontrollers."""
    data = request.get_json(silent=True) or {}
    device_id = str(data.get("device_id") or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "device_id is required"}), 400

    try:
        rssi = int(data.get("signal_strength", -99))
    except (TypeError, ValueError):
        rssi = -99

    session_id = str(data.get("session_id") or "DEMO_SESSION").strip().upper()

    if rssi >= -60:
        proximity = "IMMEDIATE"
    elif rssi >= -75:
        proximity = "NEARBY"
    else:
        proximity = "DISTANT"

    now_iso = datetime.now().isoformat(timespec="seconds")

    try:
        with get_db() as conn:
            cur = conn.cursor()
            # Upsert or insert device
            cur.execute("SELECT id FROM ble_devices WHERE device_id = ? AND session_id = ?", (device_id, session_id))
            row = cur.fetchone()
            if row:
                cur.execute(
                    "UPDATE ble_devices SET signal_strength = ?, proximity_level = ?, last_seen = ? WHERE id = ?",
                    (rssi, proximity, now_iso, row["id"])
                )
            else:
                cur.execute(
                    "INSERT INTO ble_devices (session_id, device_id, signal_strength, proximity_level, last_seen) VALUES (?, ?, ?, ?, ?)",
                    (session_id, device_id, rssi, proximity, now_iso)
                )

            # Proximity Alert: if a device is in immediate proximity (RSSI >= -50 dBm), create review candidate event
            if rssi >= -50:
                cur.execute("""
                    INSERT INTO violations
                    (session_id, user_id, violation_type, score, status, timestamp, evidence_path)
                    VALUES (?, ?, 'PROXIMITY ALERT - BLE RF SIGNAL DETECTED', 35, 'PENDING', ?, NULL)
                """, (session_id, f"BLE_{device_id[-5:]}", now_iso))

            conn.commit()

        return jsonify({
            "ok": True,
            "device_id": device_id,
            "signal_strength": rssi,
            "proximity_level": proximity
        }), 200
    except Exception as exc:
        logger.exception("Error recording BLE device: %s", exc)
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.get("/api/devices")
def get_detected_devices():
    session_id = request.args.get("session_id", "").strip().upper()
    query = "SELECT id, session_id, device_id, signal_strength, proximity_level, last_seen FROM ble_devices WHERE 1=1"
    params = []
    if session_id and session_id != "ALL":
        query += " AND session_id = ?"
        params.append(session_id)
    query += " ORDER BY last_seen DESC LIMIT 50"

    try:
        with get_db() as conn:
            rows = conn.execute(query, params).fetchall()
        return jsonify([dict(r) for r in rows])
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


# Initialize DB tables/schema on WSGI module load
init_db()
STARTUP_STAGES["database"] = "READY"

# ---------------------------------------------------------------------------
# Application Initialization & Entry Point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    host = os.environ.get("HOST", "127.0.0.1")
    threads = int(os.environ.get("THREADS", 16))
    STARTUP_STAGES["server"] = "RUNNING"

    logger.info("==================================================")
    logger.info("   🛡️  AI EXAM & OFFICE GUARDIAN SERVER STARTED")
    logger.info("   Dashboard URL:  http://%s:%d/", host, port)
    logger.info("   Health Check:   http://%s:%d/health", host, port)
    logger.info("   Admin Panel:    http://%s:%d/admin", host, port)
    logger.info("   Student Portal: http://%s:%d/login", host, port)
    logger.info("==================================================")

    # Auto-start local OpenCV camera only when explicitly enabled (AUTO_START_CAMERA=1)
    # In Single-Link / Browser Camera mode (default), the dashboard captures via getUserMedia()
    if os.environ.get("AUTO_START_CAMERA", "0") == "1" and os.environ.get("WERKZEUG_RUN_MAIN") != "false":
        default_sid = os.environ.get("GUARDIAN_SESSION", "DEMO_SESSION")
        camera_manager.start(session_id=default_sid)

    if socketio is not None and os.environ.get("USE_SOCKETIO", "1") != "0":
        logger.info("Serving with Flask-SocketIO Real-Time WebSocket Engine")
        socketio.run(app, host=host, port=port, debug=False, use_reloader=False, allow_unsafe_werkzeug=True)
    else:
        use_waitress = os.environ.get("USE_WAITRESS", "1") != "0"
        if use_waitress:
            try:
                import waitress
                logger.info("Serving with Production WSGI Server: Waitress (%d worker threads)", threads)
                waitress.serve(app, host=host, port=port, threads=threads)
            except ImportError:
                logger.warning("Waitress package not installed; falling back to Flask development server.")
                app.run(host=host, port=port, debug=False, threaded=True)
        else:
            app.run(host=host, port=port, debug=False, threaded=True)

