import hashlib
import secrets
import unittest
import uuid

import server
from werkzeug.security import generate_password_hash


class SecurityWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()
        suffix = uuid.uuid4().hex
        self.faculty_id = f"test_faculty_{suffix}"
        self.student_id = f"test_student_{suffix}"
        self.test_session = f"TEST_{suffix}".upper()
        self.faculty_password = secrets.token_urlsafe(18)
        self.student_password = secrets.token_urlsafe(18)
        self.api_token = secrets.token_urlsafe(32)
        self.previous_api_token = server.API_TOKEN
        server.API_TOKEN = self.api_token
        with server.get_db() as conn:
            conn.execute(
                "INSERT INTO users (user_id, name, role, password) VALUES (?, ?, 'Faculty', ?)",
                (self.faculty_id, "Test Faculty", generate_password_hash(self.faculty_password, method="pbkdf2:sha256"))
            )
            conn.execute(
                "INSERT INTO users (user_id, name, role, password) VALUES (?, ?, 'Student', ?)",
                (self.student_id, "Test Student", hashlib.sha256(self.student_password.encode()).hexdigest())
            )

    def tearDown(self):
        with server.get_db() as conn:
            conn.execute("DELETE FROM users WHERE user_id IN (?, ?)", (self.faculty_id, self.student_id))
            conn.execute("DELETE FROM violations WHERE session_id = ?", (self.test_session,))
            conn.execute("DELETE FROM sessions WHERE session_id = ?", (self.test_session,))
        server.live_sessions.pop(self.test_session, None)
        server.API_TOKEN = self.previous_api_token

    def login(self, user_id, password):
        return self.client.post("/api/login", json={"user_id": user_id, "password": password})

    def test_public_routes_and_student_scope(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        static_response = self.client.get("/static/css/dashboard.css")
        self.assertEqual(static_response.status_code, 200)
        static_response.close()
        self.assertEqual(self.client.get("/admin").status_code, 302)
        self.assertEqual(self.client.get("/api/users").status_code, 401)

        response = self.login(self.student_id, self.student_password)
        self.assertEqual(response.status_code, 200)
        self.assertIn("HttpOnly", response.headers.get("Set-Cookie", ""))
        self.assertIn("SameSite=Lax", response.headers.get("Set-Cookie", ""))
        self.assertEqual(self.client.get("/session").status_code, 200)
        self.assertEqual(self.client.get("/api/users").status_code, 403)
        self.assertEqual(self.client.post("/api/stream/frame", json={
            "session_id": f"STU_{self.student_id}"
        }).status_code, 400)
        self.assertEqual(self.client.post(
            "/api/stream/frame", json={"session_id": "SOMEONE_ELSE", "image": "not-used"}
        ).status_code, 403)
        self.assertEqual(self.client.post("/api/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/users").status_code, 401)

    def test_staff_login_legacy_upgrade_and_user_creation(self):
        response = self.login(self.student_id, self.student_password)
        self.assertEqual(response.status_code, 200)
        with server.get_db() as conn:
            stored = conn.execute("SELECT password FROM users WHERE user_id = ?", (self.student_id,)).fetchone()["password"]
        self.assertTrue(stored.startswith("pbkdf2:sha256:"))

        self.client.post("/api/logout")
        self.assertEqual(self.login(self.faculty_id, self.faculty_password).status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/admin").status_code, 200)
        self.assertEqual(self.client.get("/api/users").status_code, 200)

        new_user_id = f"test_enrolled_{uuid.uuid4().hex}"
        response = self.client.post("/api/add_user", json={
            "user_id": new_user_id,
            "name": "Test Candidate",
            "role": "Student",
            "password": self.student_password
        })
        self.assertEqual(response.status_code, 201)
        with server.get_db() as conn:
            stored = conn.execute("SELECT password FROM users WHERE user_id = ?", (new_user_id,)).fetchone()["password"]
            conn.execute("DELETE FROM users WHERE user_id = ?", (new_user_id,))
        self.assertTrue(stored.startswith("pbkdf2:sha256:"))

    def test_ingestion_requires_configured_bearer_token(self):
        server.API_TOKEN = ""
        response = self.client.post("/api/state", json={"session_id": self.test_session})
        self.assertEqual(response.status_code, 503)

        server.API_TOKEN = self.api_token
        response = self.client.post("/api/state", json={"session_id": self.test_session}, headers={
            "Authorization": f"Bearer {self.api_token}"
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.post("/api/state", json={"session_id": self.test_session}).status_code, 401)

    def test_frontend_uses_configured_api_origin(self):
        previous_api_base_url = server.API_BASE_URL
        server.API_BASE_URL = "https://api.example.test"
        try:
            response = self.client.get("/login")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'<meta name="api-base-url" content="https://api.example.test">', response.data)
            script_response = self.client.get("/static/js/api.js")
            self.assertEqual(script_response.status_code, 200)
            script_response.close()
        finally:
            server.API_BASE_URL = previous_api_base_url

    @unittest.skipIf(server.socketio is None, "Flask-SocketIO is not installed")
    def test_socket_requires_staff_and_disconnects_on_logout(self):
        anonymous_socket = server.socketio.test_client(server.app)
        self.assertFalse(anonymous_socket.is_connected())

        self.login(self.student_id, self.student_password)
        student_socket = server.socketio.test_client(server.app, flask_test_client=self.client)
        self.assertFalse(student_socket.is_connected())

        self.client.post("/api/logout")
        self.login(self.faculty_id, self.faculty_password)
        staff_socket = server.socketio.test_client(server.app, flask_test_client=self.client)
        self.assertTrue(staff_socket.is_connected())
        self.client.post("/api/logout")
        self.assertFalse(staff_socket.is_connected())


if __name__ == "__main__":
    unittest.main()
