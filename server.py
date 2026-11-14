import os
import base64
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from flask import Flask, jsonify, render_template, request, send_from_directory, Response
from werkzeug.utils import secure_filename
from report_generator import generate_session_pdf

# ---------------------------------------------------------------------------
# Configuration & Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "exam_guardian.db"
EVIDENCE_DIR = BASE_DIR / "evidence"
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
    template_folder=str(BASE_DIR / "templates"),
    static_folder=str(BASE_DIR / "static")
)
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024  # 12 MB max request body

# In-memory live state registry per session ID
# Format: { session_id: { "timestamp": iso, "people": [...], "people_count": int, "camera_active": bool, "last_heartbeat": float } }
live_sessions = {}

# ---------------------------------------------------------------------------
# Database Utilities & Migration
# ---------------------------------------------------------------------------
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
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
        
        # Seed test user if empty
        cur.execute("SELECT COUNT(*) FROM users")
        if cur.fetchone()[0] == 0:
            import hashlib
            h1 = hashlib.sha256("1234".encode()).hexdigest()
            h_admin = hashlib.sha256("admin123".encode()).hexdigest()
            cur.execute("INSERT INTO users (user_id, name, role, password) VALUES (?, ?, ?, ?)",
                        ("001", "Shiva", "Student", h1))
            cur.execute("INSERT INTO users (user_id, name, role, password) VALUES (?, ?, ?, ?)",
                        ("admin", "Faculty Administrator", "Faculty", h_admin))
            logger.info("Default seed users created.")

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
    return render_template("session.html")

@app.get("/exam")
def exam_page():
    return render_template("exam.html")

# ---------------------------------------------------------------------------
# Health & Status API
# ---------------------------------------------------------------------------
@app.get("/health")
def health():
    db_ok = False
    violation_count = 0
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM violations")
            violation_count = cur.fetchone()[0]
            db_ok = True
    except Exception as exc:
        logger.error("Health check database probe failed: %s", exc)

    return jsonify({
        "ok": True,
        "service": "AI Exam & Office Guardian Backend",
        "status": "healthy" if db_ok else "degraded",
        "database": {
            "connected": db_ok,
            "path": str(DB_PATH.name),
            "total_violations": violation_count
        },
        "active_sessions": list(live_sessions.keys()),
        "evidence_dir_accessible": EVIDENCE_DIR.exists(),
        "timestamp": datetime.now().isoformat(timespec="seconds")
    })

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
        "camera_active": True,
        "status": "ACTIVE" if people else "NO_PERSON_DETECTED",
        "received_at": now_iso
    }
    return jsonify({"ok": True, "session_id": session_id})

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
                INSERT INTO violations
                (session_id, user_id, violation_type, score, status, timestamp, evidence_path)
                VALUES (?, ?, ?, ?, 'PENDING', ?, ?)
            """, (session_id, user_id, violation_type, score, timestamp, evidence_path))
            new_id = cur.lastrowid
            conn.commit()

        logger.info("Recorded violation #%d [%s] for %s in %s (score=%d)",
                    new_id, violation_type, user_id, session_id, score)

        return jsonify({
            "ok": True,
            "id": new_id,
            "session_id": session_id,
            "user_id": user_id,
            "violation_type": violation_type,
            "score": score,
            "status": "PENDING",
            "timestamp": timestamp,
            "evidence_path": evidence_path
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
# Sessions & Summary Stats API
# ---------------------------------------------------------------------------
@app.get("/api/sessions")
def get_sessions():
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT 
                    session_id, 
                    COUNT(*) as violation_count, 
                    MAX(timestamp) as last_activity,
                    MIN(timestamp) as first_activity
                FROM violations 
                GROUP BY session_id 
                ORDER BY last_activity DESC
            """)
            db_sessions = {row["session_id"]: dict(row) for row in cur.fetchall()}

        # Merge with in-memory live sessions
        merged = []
        all_ids = set(db_sessions.keys()) | set(live_sessions.keys())
        
        for sid in sorted(all_ids):
            is_active = sid in live_sessions
            db_info = db_sessions.get(sid, {})
            live_info = live_sessions.get(sid, {})
            
            merged.append({
                "session_id": sid,
                "is_active": is_active,
                "people_count": live_info.get("people_count", 0) if is_active else 0,
                "violation_count": db_info.get("violation_count", 0),
                "first_activity": db_info.get("first_activity"),
                "last_activity": live_info.get("timestamp") or db_info.get("last_activity")
            })

        return jsonify(merged)
    except Exception as exc:
        logger.exception("Failed to retrieve sessions: %s", exc)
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

            # Pending review count
            cur.execute(
                f"SELECT COUNT(*) FROM violations {filter_sql} " +
                ("AND" if filter_sql else "WHERE") + " status = 'PENDING'",
                params
            )
            pending_count = cur.fetchone()[0]

            # Category distribution
            cur.execute(
                f"SELECT violation_type, COUNT(*) as count FROM violations {filter_sql} GROUP BY violation_type ORDER BY count DESC",
                params
            )
            categories = [{"type": row["violation_type"], "count": row["count"]} for row in cur.fetchall()]

            # Timeline of recent 10 events
            cur.execute(
                f"SELECT id, session_id, user_id, violation_type, score, timestamp FROM violations {filter_sql} ORDER BY id DESC LIMIT 10",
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

        return jsonify({
            "ok": True,
            "session_id": session_id or "ALL",
            "people_currently_detected": active_people,
            "active_sessions_count": len(live_sessions),
            "total_review_events": total_violations,
            "high_priority_events": high_priority_count,
            "pending_review_count": pending_count,
            "ble_devices_count": ble_count,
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
    password = str(data.get("password") or "").strip()

    if not user_id or not name or not password:
        return jsonify({"success": False, "message": "User ID, Name, and Password are required."}), 400

    import hashlib
    hashed = hashlib.sha256(password.encode()).hexdigest()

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
    password = str(data.get("password") or "").strip()

    if not user_id or not password:
        return jsonify({"success": False, "message": "Missing credentials"}), 400

    import hashlib
    hashed = hashlib.sha256(password.encode()).hexdigest()

    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT user_id, name, role FROM users WHERE user_id = ? AND password = ?", (user_id, hashed))
            user = cur.fetchone()
            if user:
                return jsonify({
                    "success": True,
                    "student_id": user["user_id"],
                    "name": user["name"],
                    "role": user["role"]
                })
            else:
                return jsonify({"success": False, "message": "Invalid User ID or Password"}), 401
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500

# ---------------------------------------------------------------------------
# Exam Session & Reporting Endpoints
# ---------------------------------------------------------------------------
@app.post("/api/submit_exam")
def submit_exam():
    data = request.get_json(silent=True) or {}
    student_id = str(data.get("student_id") or "").strip()
    session_id = str(data.get("session_id") or "EXAM_SESSION").strip().upper()
    answers = data.get("answers", {})

    if not student_id:
        return jsonify({"success": False, "message": "student_id is required"}), 400

    import json
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO exam_submissions (session_id, student_id, answers_json, submitted_at) VALUES (?, ?, ?, ?)",
                (session_id, student_id, json.dumps(answers), datetime.now().isoformat(timespec="seconds"))
            )
            conn.commit()
        return jsonify({"success": True, "message": "Exam submitted successfully."})
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500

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

# ---------------------------------------------------------------------------
# Application Initialization & Entry Point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    host = os.environ.get("HOST", "127.0.0.1")
    threads = int(os.environ.get("THREADS", 16))

    logger.info("==================================================")
    logger.info("   🛡️  AI EXAM & OFFICE GUARDIAN SERVER STARTED")
    logger.info("   Dashboard URL:  http://%s:%d/", host, port)
    logger.info("   Health Check:   http://%s:%d/health", host, port)
    logger.info("   Admin Panel:    http://%s:%d/admin", host, port)
    logger.info("   Student Portal: http://%s:%d/login", host, port)
    logger.info("==================================================")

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

