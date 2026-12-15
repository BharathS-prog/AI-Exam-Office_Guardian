import requests
import base64
import os
import secrets
import time

SERVER_URL = "http://127.0.0.1:5000"

def run_e2e():
    api_token = os.environ.get("GUARDIAN_API_TOKEN", "")
    admin_user_id = os.environ.get("GUARDIAN_ADMIN_USER_ID", "")
    admin_password = os.environ.get("GUARDIAN_ADMIN_PASSWORD", "")
    if not api_token or not admin_user_id or not admin_password:
        raise RuntimeError("Set GUARDIAN_API_TOKEN, GUARDIAN_ADMIN_USER_ID, and GUARDIAN_ADMIN_PASSWORD before running this test.")
    client = requests.Session()

    print("==================================================")
    print("   AI EXAM & OFFICE GUARDIAN - E2E LIVE TEST")
    print("==================================================")

    # 1. Health Probe
    resp = client.get(f"{SERVER_URL}/health", timeout=3)
    assert resp.status_code == 200, f"Health probe failed: {resp.status_code}"
    print("[PASS] 1. Live GET /health:", resp.json()["status"])

    resp = client.post(f"{SERVER_URL}/api/login", json={
        "user_id": admin_user_id,
        "password": admin_password
    }, timeout=3)
    assert resp.status_code == 200 and resp.json().get("role") in ("Faculty", "Employee")
    print("[PASS] Authenticated as staff")

    # 2. Main Dashboard & Assets
    resp = client.get(f"{SERVER_URL}/", timeout=3)
    assert resp.status_code == 200 and "AI Guardian" in resp.text
    print("[PASS] 2. Live GET / (Main Dashboard rendered)")

    resp = client.get(f"{SERVER_URL}/static/css/dashboard.css", timeout=3)
    assert resp.status_code == 200 and "app-container" in resp.text
    print("[PASS] 3. Live GET /static/css/dashboard.css (CSS served)")

    resp = client.get(f"{SERVER_URL}/static/js/dashboard.js", timeout=3)
    assert resp.status_code == 200 and "fetchDashboardData" in resp.text
    print("[PASS] 4. Live GET /static/js/dashboard.js (JS served)")

    # 3. State update from camera pipeline
    state_payload = {
        "session_id": "LIVE_DEMO",
        "timestamp": "2026-10-25T22:45:00",
        "people_count": 1,
        "people": [
            {
                "user_id": "Person_1",
                "track_id": 4,
                "status": "MONITORING - NO PHONE DETECTED",
                "score": 10,
                "phone_confirmed": False,
                "phone_candidate": False,
                "person_confidence": 0.89
            }
        ]
    }
    resp = client.post(f"{SERVER_URL}/api/state", json=state_payload,
                       headers={"Authorization": f"Bearer {api_token}"}, timeout=3)
    assert resp.status_code == 200 and resp.json()["ok"] is True
    print("[PASS] 5. Live POST /api/state accepted")

    resp = client.get(f"{SERVER_URL}/api/state?session_id=LIVE_DEMO", timeout=3)
    assert resp.status_code == 200 and resp.json()["people_count"] == 1
    print("[PASS] 6. Live GET /api/state returned active state")

    # 4. Review Event with Evidence Screenshot
    # Create a small valid JPEG byte payload
    dummy_jpg = (
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00`\x00`\x00\x00"
        b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t"
        b"\x08\n\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a"
        b"\x1f\x1e\x1d\x1a\x1c\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342"
        b"\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00"
        b"\xff\xc4\x00\x1f\x00\x00\x01\x05\x01\x01\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00"
        b"\x00\x01\x02\x03\x04\x05\x06\x07\x08\t\n\x0b"
        b"\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xbf\x00\xff\xd9"
    )
    b64_str = "data:image/jpeg;base64," + base64.b64encode(dummy_jpg).decode("utf-8")
    
    violation_payload = {
        "session_id": "LIVE_DEMO",
        "user_id": "Person_1",
        "violation_type": "PHONE OBSERVED - REVIEW",
        "score": 45,
        "screenshot": b64_str,
        "timestamp": "2026-10-25T22:45:10"
    }
    resp = client.post(f"{SERVER_URL}/api/violation", json=violation_payload,
                       headers={"Authorization": f"Bearer {api_token}"}, timeout=3)
    assert resp.status_code == 201
    v_data = resp.json()
    assert v_data["ok"] is True
    evidence_path = v_data["evidence_path"]
    print(f"[PASS] 7. Live POST /api/violation created event #{v_data['id']} (evidence: {evidence_path})")

    # 5. Retrieve Violations
    resp = client.get(f"{SERVER_URL}/api/violations?session_id=LIVE_DEMO", timeout=3)
    assert resp.status_code == 200
    v_list = resp.json()
    assert len(v_list) >= 1
    evidence_url = v_list[0]["evidence_url"]
    print(f"[PASS] 8. Live GET /api/violations returned {len(v_list)} records")

    # 6. Fetch Evidence Image from server
    if evidence_url:
        resp = client.get(f"{SERVER_URL}{evidence_url}", timeout=3)
        assert resp.status_code == 200, f"Failed to serve evidence: {resp.status_code}"
        assert resp.headers.get("Content-Type", "").startswith("image/jpeg")
        print(f"[PASS] 9. Live GET {evidence_url} served {len(resp.content)} bytes of image/jpeg")

    # 7. Summary Stats
    resp = client.get(f"{SERVER_URL}/api/stats?session_id=LIVE_DEMO", timeout=3)
    assert resp.status_code == 200
    stats = resp.json()
    assert stats["total_review_events"] >= 1
    assert stats["people_currently_detected"] == 1
    print("[PASS] 10. Live GET /api/stats verified")

    # 8. Portal Pages
    for route in ["/admin", "/login"]:
        resp = client.get(f"{SERVER_URL}{route}", timeout=3)
        assert resp.status_code == 200
        print(f"[PASS] 11. Live GET {route} returned 200 OK")
    candidate_id = f"guardian_e2e_{int(time.time())}"
    candidate_password = secrets.token_urlsafe(18)
    resp = client.post(f"{SERVER_URL}/api/add_user", json={
        "user_id": candidate_id,
        "name": "E2E Candidate",
        "role": "Student",
        "password": candidate_password
    }, timeout=3)
    assert resp.status_code == 201
    candidate_client = requests.Session()
    resp = candidate_client.post(f"{SERVER_URL}/api/login", json={
        "user_id": candidate_id,
        "password": candidate_password
    }, timeout=3)
    assert resp.status_code == 200
    resp = candidate_client.get(f"{SERVER_URL}/session", timeout=3)
    assert resp.status_code == 200
    candidate_client.post(f"{SERVER_URL}/api/logout", timeout=3)
    client.delete(f"{SERVER_URL}/api/delete_user/{candidate_id}", timeout=3)

    # 9. Downloadable Audit PDF Report
    resp = client.get(f"{SERVER_URL}/api/report/LIVE_DEMO/pdf", timeout=4)
    assert resp.status_code == 200
    assert resp.headers.get("Content-Type") == "application/pdf"
    assert resp.content.startswith(b"%PDF")
    print(f"[PASS] 12. Live GET /api/report/LIVE_DEMO/pdf served {len(resp.content)} bytes of audit PDF")

    # 10. Hardware IoT / ESP32 BLE Device Scanner
    ble_payload = {
        "device_id": "3C:71:BF:12:34:56",
        "signal_strength": -52,
        "session_id": "LIVE_DEMO"
    }
    resp = client.post(f"{SERVER_URL}/api/device", json=ble_payload,
                       headers={"Authorization": f"Bearer {api_token}"}, timeout=3)
    assert resp.status_code == 200 and resp.json()["ok"] is True
    print(f"[PASS] 13. Live POST /api/device logged BLE RF device {ble_payload['device_id']}")

    resp = client.get(f"{SERVER_URL}/api/devices?session_id=LIVE_DEMO", timeout=3)
    assert resp.status_code == 200
    devices = resp.json()
    assert len(devices) >= 1
    print(f"[PASS] 14. Live GET /api/devices returned {len(devices)} active BLE devices")

    print("\n[SUCCESS] ALL 14 END-TO-END NETWORK INTEGRATION TESTS PASSED!")

if __name__ == "__main__":
    run_e2e()
