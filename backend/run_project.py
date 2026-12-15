import os
import sys
import time
import subprocess
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

def get_python_executable():
    """Returns venv python if available, else current sys.executable."""
    for venv_py in (
        BASE_DIR / ".venv" / "Scripts" / "python.exe",
        BASE_DIR / "venv" / "Scripts" / "python.exe",
    ):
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

    # 3. Backend manages the single Camera Monitor subprocess automatically
    print("\n[3/3] Guardian Backend & Managed Camera Monitor are active.")
    print("      Use Dashboard Start/Stop controls or press Ctrl+C here to shut down.")
    print("-" * 60 + "\n")

    try:
        server_proc.wait()
    except KeyboardInterrupt:
        print("\n[STOP] Received shutdown signal.")
    finally:
        print("\nShutting down backend server and managed camera...")
        server_proc.terminate()
        try:
            server_proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            server_proc.kill()
        print("[DONE] AI Exam & Office Guardian shutdown complete.\n")

if __name__ == "__main__":
    start_project()