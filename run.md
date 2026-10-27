# Quick Launch Instructions

1. Activate virtual environment:
   ```powershell
   .\venv\Scripts\activate
   ```

2. Start the full system automatically:
   ```powershell
   python run_project.py
   ```
   Or start backend and monitor separately:
   - Backend Server (Waitress WSGI): `python server.py` or `waitress-serve --port=5000 server:app`
   - AI Camera Monitor: `python face_monitor.py --session DEMO_SESSION`

3. Access interfaces:
   - Main Dashboard: http://127.0.0.1:5000/
   - Health Status: http://127.0.0.1:5000/health
   - Faculty Admin: http://127.0.0.1:5000/admin
   - Candidate Portal: http://127.0.0.1:5000/login
   - Exam Portal: http://127.0.0.1:5000/exam

4. Run tests:
   - Automated Unit Tests: `python test_backend.py`
   - Live End-to-End Tests: `python verify_e2e.py`