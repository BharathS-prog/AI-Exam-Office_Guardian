import os
import sys
import time
import subprocess
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

def get_python_executable():
    """Returns venv python if available, else current sys.executable."""
    venv_py = BASE_DIR / "venv" / "Scripts" / "python.exe"
    if venv_py.is_file():
        return str(venv_py)
    return sys.executable

def start_project():
    py_exec = get_python_executable()
    print("\n" + "=" * 60)
    print("   AI EXAM & OFFICE GUARDIAN - SYSTEM LAUNCHER")
    print(f"   Python Interpreter: {py_exec}")
    print("=" * 60)

    # 1. Start the Flask Server
    print("\n[1/3] Starting Guardian Backend Server (server.py)...")
    server_proc = subprocess.Popen(
        [py_exec, "server.py"],
        cwd=str(BASE_DIR)
    )

    # Wait for server to initialize
    print("      Waiting for server health check on http://127.0.0.1:5000/health...")
    server_up = False
    for attempt in range(12):
        time.sleep(0.8)
        try:
            import urllib.request
            with urllib.request.urlopen("http://127.0.0.1:5000/health", timeout=1.5) as resp:
                if resp.status == 200:
                    server_up = True
                    break
        except Exception:
            continue

    if server_up:
        print("      [OK] Backend server is healthy and responding.")
    else:
        print("      [WARNING] Server startup timed out, proceeding anyway...")

    # 2. Open Main Dashboard in browser
    dashboard_url = "http://127.0.0.1:5000/"
    print(f"\n[2/3] Opening Enterprise Dashboard: {dashboard_url}")
    webbrowser.open(dashboard_url)

    # 3. Start Camera Monitor in foreground
    print("\n[3/3] Launching AI Computer Vision Monitor (face_monitor.py)...")
    print("      Shortcuts: 'Q': Exit | 'B': Debug HUD | 'S': Snap | 'C': Cam | 'D': Dashboard")
    print("-" * 60 + "\n")

    forward_args = sys.argv[1:]
    monitor_cmd = [py_exec, "face_monitor.py"]
    if not any(arg in ("--session", "-s") for arg in forward_args):
        monitor_cmd.extend(["--session", "DEMO_SESSION"])
    monitor_cmd.extend(forward_args)

    try:
        subprocess.call(monitor_cmd, cwd=str(BASE_DIR))
    except KeyboardInterrupt:
        print("\n[STOP] Received shutdown signal.")
    finally:
        print("\nShutting down backend server...")
        server_proc.terminate()
        try:
            server_proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            server_proc.kill()
        print("[DONE] AI Exam & Office Guardian shutdown complete.\n")

if __name__ == "__main__":
    start_project()