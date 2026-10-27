import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "exam_guardian.db"

def migrate():
    print(f"[DB MIGRATE] Connecting to {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    
    # Check violations table
    cur.execute("PRAGMA table_info(violations)")
    existing_cols = {row[1]: row for row in cur.fetchall()}
    print(f"[DB MIGRATE] Existing violations columns: {list(existing_cols.keys())}")
    
    if "session_id" not in existing_cols:
        print("[DB MIGRATE] Adding column: session_id")
        cur.execute("ALTER TABLE violations ADD COLUMN session_id TEXT DEFAULT 'DEMO_SESSION'")
        
    if "score" not in existing_cols:
        print("[DB MIGRATE] Adding column: score")
        cur.execute("ALTER TABLE violations ADD COLUMN score INTEGER DEFAULT 0")
        
    if "status" not in existing_cols:
        print("[DB MIGRATE] Adding column: status")
        cur.execute("ALTER TABLE violations ADD COLUMN status TEXT DEFAULT 'PENDING'")
        
    # Standardize existing evidence_path (replace backslashes with forward slashes)
    cur.execute("SELECT id, evidence_path FROM violations WHERE evidence_path IS NOT NULL")
    rows = cur.fetchall()
    updated_evidence_count = 0
    for vid, ep in rows:
        if "\\" in ep:
            standardized = ep.replace("\\", "/")
            cur.execute("UPDATE violations SET evidence_path = ? WHERE id = ?", (standardized, vid))
            updated_evidence_count += 1
            
    # Ensure users table exists
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            role TEXT DEFAULT 'Student',
            password TEXT NOT NULL
        )
    """)
    
    # Ensure a default test user exists if table is empty
    cur.execute("SELECT COUNT(*) FROM users")
    user_count = cur.fetchone()[0]
    if user_count == 0:
        import hashlib
        hashed_pwd = hashlib.sha256("1234".encode()).hexdigest()
        cur.execute(
            "INSERT INTO users (user_id, name, role, password) VALUES (?, ?, ?, ?)",
            ("001", "Shiva", "Student", hashed_pwd)
        )
        cur.execute(
            "INSERT INTO users (user_id, name, role, password) VALUES (?, ?, ?, ?)",
            ("admin", "Administrator", "Faculty", hashlib.sha256("admin123".encode()).hexdigest())
        )
        print("[DB MIGRATE] Seeded default users (001 and admin)")
        
    conn.commit()
    
    cur.execute("PRAGMA table_info(violations)")
    new_cols = [row[1] for row in cur.fetchall()]
    print(f"[DB MIGRATE] Migration complete. Updated columns: {new_cols}")
    if updated_evidence_count:
        print(f"[DB MIGRATE] Normalized {updated_evidence_count} evidence paths.")
    conn.close()

if __name__ == "__main__":
    migrate()
