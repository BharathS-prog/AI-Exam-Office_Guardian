# Quick Launch Instructions

1. One-Click Launch (Windows), from the repository root:
   Double-click `backend\start.bat` or run:
   ```cmd
   backend\start.bat
   ```

2. Or run via PowerShell:
   ```powershell
   $env:GUARDIAN_ADMIN_USER_ID="faculty-id"
   $env:GUARDIAN_ADMIN_PASSWORD="<choose-a-strong-password>"
   $env:GUARDIAN_API_TOKEN="<generate-a-long-random-token>"
   cd backend
   .\.venv\Scripts\python.exe run_project.py
   ```
   Set the same `GUARDIAN_API_TOKEN` for `face_monitor.py` and the ESP32 firmware. The first Faculty account is created only when both admin environment variables are set and the user ID is not already registered. Set a persistent `GUARDIAN_SECRET_KEY` for production; otherwise sessions are invalidated when the server restarts.
   Or start backend and monitor separately:
   - Backend Server (Waitress WSGI): `.\.venv\Scripts\python.exe server.py`
   - AI Camera Monitor: `.\.venv\Scripts\python.exe face_monitor.py --session DEMO_SESSION --camera 0`

3. Access interfaces:
   - Main Dashboard: http://127.0.0.1:5000/
   - Health Status: http://127.0.0.1:5000/health
   - Sign in at http://127.0.0.1:5000/login; Faculty/Employee users are sent to the dashboard and Students to the candidate portal.
   - Faculty Admin: http://127.0.0.1:5000/admin (requires Faculty/Employee login)
   - Exam Portal: http://127.0.0.1:5000/exam

4. Run tests from the repository root:
   - Security workflow tests: `cd backend && python test_backend.py`
   - Live End-to-End Tests: set the admin and API token environment variables, then run `cd backend && python verify_e2e.py`