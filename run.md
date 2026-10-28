# Quick Launch Instructions

1. One-Click Launch (Windows):
   Double-click `start.bat` or run:
   ```cmd
   start.bat
   ```

2. Or run via PowerShell:
   ```powershell
   .\venv\Scripts\python.exe run_project.py
   ```
   Or start backend and monitor separately:
   - Backend Server (Waitress WSGI): `.\venv\Scripts\python.exe server.py`
   - AI Camera Monitor: `.\venv\Scripts\python.exe face_monitor.py --session DEMO_SESSION --camera 0`

3. Access interfaces:
   - Main Dashboard: http://127.0.0.1:5000/
   - Health Status: http://127.0.0.1:5000/health
   - Faculty Admin: http://127.0.0.1:5000/admin
   - Candidate Portal: http://127.0.0.1:5000/login
   - Exam Portal: http://127.0.0.1:5000/exam

4. Run tests:
   - Automated Unit Tests: `python test_backend.py`
   - Live End-to-End Tests: `python verify_e2e.py`