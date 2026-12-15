import os
import base64
from datetime import datetime

EVIDENCE_DIR = "evidence"

def ensure_evidence_dir():
    if not os.path.exists(EVIDENCE_DIR):
        os.makedirs(EVIDENCE_DIR)
        print(f"[Evidence] Created folder: {EVIDENCE_DIR}/")

def save_screenshot(user_id: str, violation_type: str, base64_image: str):
    try:
        ensure_evidence_dir()

        # Strip data URI prefix if present
        if "," in base64_image:
            base64_image = base64_image.split(",", 1)[1]

        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
        safe_type = violation_type.replace(" ", "_").upper()
        filename  = f"{user_id}_{safe_type}_{timestamp}.jpg"
        filepath  = os.path.join(EVIDENCE_DIR, filename)

        image_bytes = base64.b64decode(base64_image)
        with open(filepath, "wb") as f:
            f.write(image_bytes)

        print(f"[Evidence] ✅ Saved: {filepath}")
        return filepath

    except Exception as e:
        print(f"[Evidence] ❌ Error: {e}")
        return None

def get_evidence_list(user_id: str = None):
    ensure_evidence_dir()
    files = []
    for fname in sorted(os.listdir(EVIDENCE_DIR), reverse=True):
        if not fname.endswith(".jpg"):
            continue
        if user_id and not fname.startswith(user_id):
            continue
        parts = fname.replace(".jpg", "").split("_", 2)
        files.append({
            "filename"      : fname,
            "path"          : os.path.join(EVIDENCE_DIR, fname),
            "user_id"       : parts[0] if len(parts) > 0 else "unknown",
            "violation_type": parts[1] if len(parts) > 1 else "unknown",
            "timestamp"     : parts[2] if len(parts) > 2 else "unknown",
        })
    return files