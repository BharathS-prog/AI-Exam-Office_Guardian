import base64
import json
from server import app, init_db

def test_api_suite():
    init_db()
    client = app.test_client()

    print("\n--- 1. Testing /health ---")
    res = client.get("/health")
    assert res.status_code == 200, f"Health check failed: {res.status_code}"
    data = res.get_json()
    assert data["ok"] is True
    assert data["database"]["connected"] is True
    print("[PASS] /health:", data)

    print("\n--- 2. Testing POST /api/violation (Reproduction & Verification) ---")
    # Generate a tiny 1x1 base64 GIF/JPEG for testing
    dummy_b64 = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 100).decode("utf-8")
    payload = {
        "session_id": "TEST_SESSION_01",
        "user_id": "Student_42",
        "violation_type": "PHONE OBSERVED - REVIEW",
        "score": 35,
        "screenshot": dummy_b64,
        "timestamp": "2026-10-25T22:30:00"
    }
    res = client.post("/api/violation", json=payload)
    assert res.status_code == 201, f"POST /api/violation returned {res.status_code}: {res.get_data(as_text=True)}"
    v_data = res.get_json()
    assert v_data["ok"] is True
    assert v_data["session_id"] == "TEST_SESSION_01"
    assert v_data["evidence_path"] is not None
    created_id = v_data["id"]
    print("[PASS] POST /api/violation without 500! Created violation id:", created_id)

    print("\n--- 3. Testing GET /api/violations ---")
    res = client.get("/api/violations?session_id=TEST_SESSION_01")
    assert res.status_code == 200
    rows = res.get_json()
    assert len(rows) >= 1
    assert rows[0]["session_id"] == "TEST_SESSION_01"
    assert rows[0]["user_id"] == "Student_42"
    print(f"[PASS] GET /api/violations (retrieved {len(rows)} rows for TEST_SESSION_01)")

    print("\n--- 4. Testing PATCH /api/violations/<id> ---")
    res = client.patch(f"/api/violations/{created_id}", json={"status": "REVIEWED"})
    assert res.status_code == 200
    assert res.get_json()["status"] == "REVIEWED"
    print("[PASS] PATCH /api/violations status update")

    print("\n--- 5. Testing POST /api/state & GET /api/state ---")
    state_payload = {
        "session_id": "TEST_SESSION_01",
        "people_count": 1,
        "people": [
            {
                "user_id": "Person_1",
                "status": "MONITORING - NO PHONE DETECTED",
                "score": 0,
                "phone_confirmed": False,
                "person_confidence": 0.92
            }
        ]
    }
    res = client.post("/api/state", json=state_payload)
    assert res.status_code == 200
    assert res.get_json()["ok"] is True

    res = client.get("/api/state?session_id=TEST_SESSION_01")
    assert res.status_code == 200
    live_state = res.get_json()
    assert live_state["people_count"] == 1
    assert live_state["people"][0]["user_id"] == "Person_1"
    print("[PASS] POST & GET /api/state")

    print("\n--- 6. Testing GET /api/stats ---")
    res = client.get("/api/stats?session_id=TEST_SESSION_01")
    assert res.status_code == 200
    stats = res.get_json()
    assert stats["ok"] is True
    assert stats["total_review_events"] >= 1
    assert stats["people_currently_detected"] == 1
    print("[PASS] GET /api/stats:", stats)

    print("\n--- 7. Testing GET /api/sessions ---")
    res = client.get("/api/sessions")
    assert res.status_code == 200
    sessions = res.get_json()
    assert any(s["session_id"] == "TEST_SESSION_01" for s in sessions)
    print("[PASS] GET /api/sessions (total sessions:", len(sessions), ")")

    print("\n--- 8. Testing User Management & Auth ---")
    res = client.post("/api/login", json={"user_id": "001", "password": "1234"})
    assert res.status_code == 200
    assert res.get_json()["success"] is True

    res = client.get("/api/users")
    assert res.status_code == 200
    users = res.get_json()
    assert len(users) >= 1
    print("[PASS] User auth & listing")

    print("\n--- 9. Testing Evidence Gallery API ---")
    res = client.get("/api/evidence_list?session_id=TEST_SESSION_01")
    assert res.status_code == 200
    evidence_items = res.get_json()
    assert len(evidence_items) >= 1
    print("[PASS] GET /api/evidence_list (items:", len(evidence_items), ")")

    print("\n--- 10. Testing Automated PDF Audit Report Generation ---")
    res = client.get("/api/report/TEST_SESSION_01/pdf")
    assert res.status_code == 200
    assert res.mimetype == "application/pdf"
    assert res.data.startswith(b"%PDF")
    assert len(res.data) > 1000
    print("[PASS] GET /api/report/TEST_SESSION_01/pdf (generated valid PDF:", len(res.data), "bytes)")

    print("\n--- 11. Testing Hardware IoT / ESP32 BLE Device Scanner API ---")
    dev_payload = {
        "device_id": "24:6F:28:AB:CD:EF",
        "signal_strength": -58,
        "session_id": "TEST_SESSION_01"
    }
    res = client.post("/api/device", json=dev_payload)
    assert res.status_code == 200
    data = res.get_json()
    assert data["ok"] is True
    assert data["proximity_level"] == "IMMEDIATE"
    print("[PASS] POST /api/device telemetry received:", data)

    res = client.get("/api/devices?session_id=TEST_SESSION_01")
    assert res.status_code == 200
    devices = res.get_json()
    assert len(devices) >= 1
    assert any(d["device_id"] == "24:6F:28:AB:CD:EF" for d in devices)
    print("[PASS] GET /api/devices query returned", len(devices), "devices")

    print("\n[SUCCESS] ALL 11 BACKEND API TESTS COMPLETED AND PASSED!")

if __name__ == "__main__":
    test_api_suite()

