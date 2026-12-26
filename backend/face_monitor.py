import os
import sys
import time
import queue
import signal
import base64
import atexit
import argparse
import logging
import threading
import subprocess
import webbrowser
from collections import deque
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
VENV_PYTHON = BASE_DIR / ".venv" / "Scripts" / "python.exe"
if not VENV_PYTHON.is_file():
    VENV_PYTHON = BASE_DIR / "venv" / "Scripts" / "python.exe"

# Auto-relaunch inside virtual environment if packages are missing in current python
if VENV_PYTHON.is_file() and sys.executable.lower() != str(VENV_PYTHON).lower():
    try:
        import ultralytics
    except ImportError:
        cmd = [str(VENV_PYTHON)] + sys.argv
        sys.exit(subprocess.call(cmd))

import cv2
import numpy as np
import requests

# ---------------------------------------------------------------------------
# Default Configuration
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SERVER_URL = os.environ.get("GUARDIAN_SERVER", "http://127.0.0.1:5000")
DETECTOR_MODEL_PATH = str(BASE_DIR / "yolov8n.pt") if (BASE_DIR / "yolov8n.pt").is_file() else str(BASE_DIR / "yolov8n.pt")
POSE_MODEL_PATH = str(BASE_DIR / "yolov8n-pose.pt")
CLASSIFIER_MODEL_PATH = str(BASE_DIR / "guardian_classifier.pt")
DEFAULT_CAMERA_INDEX = int(os.environ.get("GUARDIAN_CAMERA", 0))

def ensure_backend_server(server_url=DEFAULT_SERVER_URL):
    """
    Guarantees the backend server and web dashboard are active.
    If http://127.0.0.1:5000 is not running, launches server.py in background.
    """
    clean_url = server_url.rstrip("/")
    try:
        resp = requests.get(f"{clean_url}/health", timeout=0.8)
        if resp.status_code == 200:
            logger.info("[Backend] Server verified online and healthy at %s", clean_url)
            return None
    except Exception:
        pass

    logger.info("[Backend] Server not detected at %s. Launching Guardian Server (server.py)...", clean_url)
    py_exec = str(VENV_PYTHON) if VENV_PYTHON.is_file() else sys.executable
    server_script = str(BASE_DIR / "server.py")
    
    try:
        server_proc = subprocess.Popen(
            [py_exec, server_script],
            cwd=str(BASE_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
    except Exception as exc:
        logger.warning("[Backend] Could not spawn background server: %s", exc)
        return None

    # Wait up to 5 seconds for health endpoint
    online = False
    for _ in range(12):
        time.sleep(0.4)
        try:
            r = requests.get(f"{clean_url}/health", timeout=0.8)
            if r.status_code == 200:
                online = True
                break
        except Exception:
            continue

    if online:
        logger.info("[Backend] Server successfully started and responsive at %s", clean_url)
    else:
        logger.warning("[Backend] Server process started (PID %d), proceeding...", server_proc.pid)

    def cleanup_server():
        try:
            server_proc.terminate()
            server_proc.wait(timeout=2)
        except Exception:
            try:
                server_proc.kill()
            except Exception:
                pass

    atexit.register(cleanup_server)
    return server_proc

# COCO Model Class IDs
PERSON_CLASS = 0
LAPTOP_CLASS = 63
MOUSE_CLASS = 64
REMOTE_CLASS = 65
KEYBOARD_CLASS = 66
PHONE_CLASS = 67
BOOK_CLASS = 73

DESK_ITEM_CLASSES = {
    MOUSE_CLASS: "MOUSE",
    REMOTE_CLASS: "REMOTE",
    KEYBOARD_CLASS: "KEYBOARD",
    LAPTOP_CLASS: "LAPTOP",
    BOOK_CLASS: "BOOK/NOTEBOOK"
}
TARGET_CLASSES = [PERSON_CLASS, PHONE_CLASS, MOUSE_CLASS, REMOTE_CLASS, KEYBOARD_CLASS, LAPTOP_CLASS, BOOK_CLASS]

# Detection & Verification Thresholds
PERSON_CONFIDENCE = 0.35
PHONE_CONFIDENCE = 0.28
INFERENCE_SIZE = 416
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480

# Temporal Consistency Parameters
PHONE_HISTORY_SIZE = 10
PHONE_HITS_REQUIRED = 4
PHONE_CLEAR_FRAMES = 10

EVENT_COOLDOWN_SECONDS = 15.0
STATE_UPDATE_INTERVAL = 1.0
REQUEST_TIMEOUT_SECONDS = 2.5

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [AI-Guardian] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("Monitor")


def box_iou(a, b):
    """Calculates Intersection-over-Union between two bounding boxes (x1, y1, x2, y2)."""
    ax1, ay1, ax2, ay2 = a
    bx1, bx2 = b[0], b[2]
    by1, by2 = b[1], b[3]
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    area_a = max(1, (ax2 - ax1) * (ay2 - ay1))
    area_b = max(1, (bx2 - bx1) * (by2 - by1))
    return inter / max(1, area_a + area_b - inter)


def is_valid_phone_geometry(box, frame_w, frame_h):
    """
    Applies geometric aspect-ratio and dimension filters to reject false positives.
    Smartphones are rectangular with aspect ratio ~1.45 to 3.2.
    Rejects square blocks (<1.35) and razor-thin wires/pen lines (>3.3).
    """
    x1, y1, x2, y2 = box
    w = max(1, x2 - x1)
    h = max(1, y2 - y1)
    min_dim, max_dim = min(w, h), max(w, h)
    area = w * h

    if min_dim < 24 or max_dim < 45:
        return False, f"too_small ({min_dim}x{max_dim})"

    if area > (frame_w * frame_h * 0.35):
        return False, f"too_large (area={area})"

    aspect_ratio = max_dim / min_dim
    if aspect_ratio < 1.35 or aspect_ratio > 3.30:
        return False, f"bad_aspect_ratio ({aspect_ratio:.2f})"

    return True, "valid"


def check_phone_association(phone_box, person_box, k_data=None):
    """
    Determines spatial relationship between a candidate phone and a tracked person.
    Returns: (is_associated: bool, association_type: str, distance: float)
    """
    px1, py1, px2, py2 = person_box
    ox1, oy1, ox2, oy2 = phone_box
    pw, ph = max(1, px2 - px1), max(1, py2 - py1)
    cx, cy = (ox1 + ox2) / 2, (oy1 + oy2) / 2

    # Check keypoint proximity (wrists and head) if pose keypoints available
    if k_data is not None and len(k_data) >= 11:
        # 0: nose, 9: left wrist, 10: right wrist
        for k_idx, part in [(9, "L_WRIST"), (10, "R_WRIST"), (0, "HEAD")]:
            kx, ky, conf = k_data[k_idx]
            if conf > 0.15:
                dist = np.hypot(cx - kx, cy - ky)
                if dist < 125:
                    return True, f"HELD_NEAR_{part}", round(dist, 1)

    # Check person bounding box proximity
    in_expanded_x = (px1 - pw * 0.25 <= cx <= px2 + pw * 0.25)
    in_expanded_y = (py1 - ph * 0.15 <= cy <= py2 + ph * 0.25)
    
    if in_expanded_x and in_expanded_y:
        dist_center = np.hypot(cx - ((px1 + px2) / 2), cy - ((py1 + py2) / 2))
        return True, "NEAR_PERSON", round(dist_center, 1)

    # If below person chest line, likely on desk
    if cy > py1 + ph * 0.50:
        return False, "ON_DESK", -1.0

    return False, "UNASSOCIATED", -1.0


class ThreadedCamera:
    """
    High-performance zero-latency video grabber with multi-backend & multi-device fallback.
    Automatically handles DirectShow, MSMF, and standard backends to prevent black frames.
    """
    def __init__(self, src=0, width=640, height=480):
        self.src = src
        self.width = width
        self.height = height
        self.cap = None
        self.running = False
        self.frame = None
        self.lock = threading.Lock()
        self.thread = None
        self.backend_name = "UNKNOWN"
        self.is_black_screen = False

        self._open_best_camera(self.src)

    def _open_best_camera(self, target_index):
        candidates = []
        if os.name == "nt":
            candidates.append((target_index, cv2.CAP_DSHOW, f"DSHOW-CAM{target_index}"))
            candidates.append((target_index, cv2.CAP_MSMF, f"MSMF-CAM{target_index}"))
            candidates.append((target_index, cv2.CAP_ANY, f"DEFAULT-CAM{target_index}"))
            for alt in (0, 1, 2):
                if alt != target_index:
                    candidates.append((alt, cv2.CAP_DSHOW, f"DSHOW-CAM{alt}"))
                    candidates.append((alt, cv2.CAP_MSMF, f"MSMF-CAM{alt}"))
                    candidates.append((alt, cv2.CAP_ANY, f"DEFAULT-CAM{alt}"))
        else:
            candidates.append((target_index, cv2.CAP_ANY, f"DEFAULT-CAM{target_index}"))
            for alt in (0, 1, 2):
                if alt != target_index:
                    candidates.append((alt, cv2.CAP_ANY, f"DEFAULT-CAM{alt}"))

        best_cap = None
        best_frame = None
        best_mean = -1.0
        best_name = "NONE"
        best_idx = target_index

        for dev_idx, backend, name in candidates:
            try:
                cap = cv2.VideoCapture(dev_idx, backend)
                if not cap.isOpened():
                    cap.release()
                    continue

                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

                if os.name == "nt":
                    try:
                        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
                    except Exception:
                        pass

                sample_frame = None
                sample_mean = 0.0
                for _ in range(5):
                    ok, f = cap.read()
                    if ok and f is not None:
                        sample_frame = f
                        sample_mean = float(np.mean(f))
                        if sample_mean > 3.0:
                            break
                    time.sleep(0.02)

                if sample_frame is not None:
                    if sample_mean > 3.0:
                        logger.info("[Camera] Connected to Camera %d using %s (brightness: %.1f)", dev_idx, name, sample_mean)
                        self.cap = cap
                        self.frame = sample_frame
                        self.backend_name = name
                        self.src = dev_idx
                        self.is_black_screen = False
                        return True
                    elif best_cap is None or sample_mean > best_mean:
                        if best_cap:
                            best_cap.release()
                        best_cap = cap
                        best_frame = sample_frame
                        best_mean = sample_mean
                        best_name = name
                        best_idx = dev_idx
                        continue

                cap.release()
            except Exception as e:
                logger.debug("Failed opening candidate %s: %s", name, e)

        if best_cap is not None:
            self.cap = best_cap
            self.frame = best_frame
            self.backend_name = best_name
            self.src = best_idx
            self.is_black_screen = (best_mean <= 3.0)
            logger.info("[Camera] Using Camera %d with %s (brightness: %.1f)", best_idx, best_name, best_mean)
            return True

        logger.warning("[Camera] No functional camera device detected across backends.")
        return False

    def switch_next_camera(self):
        next_idx = (self.src + 1) % 3
        logger.info("[Camera] Switching to camera index %d...", next_idx)
        was_running = self.running
        self.release()
        self.frame = None
        self._open_best_camera(next_idx)
        if was_running:
            self.start()

    def start(self):
        if not self.cap or not self.cap.isOpened():
            return False
        self.running = True
        self.thread = threading.Thread(target=self._capture_worker, daemon=True)
        self.thread.start()
        return True

    def _capture_worker(self):
        consecutive_black = 0
        while self.running and self.cap and self.cap.isOpened():
            ok, frame = self.cap.read()
            if ok and frame is not None:
                b_val = float(np.mean(frame))
                if b_val < 3.0:
                    consecutive_black += 1
                else:
                    consecutive_black = 0
                self.is_black_screen = (consecutive_black >= 8)

                with self.lock:
                    self.frame = frame
            else:
                time.sleep(0.005)

    def read(self):
        with self.lock:
            if self.frame is None:
                return False, None
            return True, self.frame.copy()

    def isOpened(self):
        return self.cap is not None and self.cap.isOpened()

    def release(self):
        self.running = False
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=0.6)
        if self.cap:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None


class GuardianMonitor:
    def __init__(self, session_id="DEMO_SESSION", server_url=DEFAULT_SERVER_URL,
                 camera_index=DEFAULT_CAMERA_INDEX, model_path=DETECTOR_MODEL_PATH,
                 headless=False, test_frames=0, enable_head_pose=True,
                 debug=False, save_debug_frames=False, conf_threshold=PHONE_CONFIDENCE,
                 managed=False):
        self.session_id = str(session_id).strip().upper() or "DEMO_SESSION"
        self.server_url = server_url.rstrip("/")
        self.api_token = os.environ.get("GUARDIAN_API_TOKEN", "")
        self.camera_index = camera_index
        self.model_path = model_path
        self.pose_model_path = POSE_MODEL_PATH
        self.classifier_model_path = CLASSIFIER_MODEL_PATH
        self.classifier_path = CLASSIFIER_MODEL_PATH
        self.headless = headless
        self.test_frames = test_frames
        self.enable_head_pose = enable_head_pose
        self.debug_mode = debug
        self.save_debug_frames = save_debug_frames
        self.conf_threshold = conf_threshold
        self.managed = managed

        self.person_states = {}
        self.cam = None
        self.simulating = False
        self.running = False

        # Detection thread sharing
        self.detection_lock = threading.Lock()
        self.latest_people = []
        self.latest_annotated_objects = []
        self.latest_rejections = deque(maxlen=6)
        self.display_fps = 0.0
        self.inference_fps = 0.0
        self.inference_latency_ms = 0.0
        self.inference_ready = False
        self.detector_failed = False
        self.last_inference_time = 0.0
        self.models_status = {
            "detector": {"name": os.path.basename(self.model_path), "loaded": False},
            "pose": {"name": os.path.basename(self.pose_model_path), "loaded": False},
            "classifier": {"name": os.path.basename(self.classifier_model_path), "loaded": False}
        }
        self.session_config = {
            "session_type": "EXAM",
            "status": "ACTIVE",
            "rules": {
                "detect_phone": True,
                "detect_book_notes": True,
                "detect_head_turn": True,
                "detect_hand_to_ear": True,
                "detect_multi_person": True,
                "detect_ble": True
            },
            "thresholds": {
                "phone_conf": 0.60,
                "phone_hits_required": PHONE_HITS_REQUIRED,
                "head_turn_seconds": 3.0
            }
        }
        self.last_config_sync = 0.0

        # Network Queue
        self.network_queue = queue.Queue(maxsize=30)
        self.stop_network_worker = threading.Event()
        self.network_thread = None

    def enqueue_network(self, path, payload):
        try:
            self.network_queue.put_nowait((path, payload))
        except queue.Full:
            logger.warning("Network queue full; dropping %s update.", path)

    def _network_worker_loop(self):
        session = requests.Session()
        if self.api_token:
            session.headers["Authorization"] = f"Bearer {self.api_token}"
        while not self.stop_network_worker.is_set() or not self.network_queue.empty():
            try:
                path, payload = self.network_queue.get(timeout=0.2)
            except queue.Empty:
                continue

            try:
                resp = session.post(
                    f"{self.server_url}{path}",
                    json=payload,
                    timeout=REQUEST_TIMEOUT_SECONDS
                )
                if resp.status_code >= 400:
                    logger.warning("%s returned HTTP %d", path, resp.status_code)
            except requests.RequestException as exc:
                logger.debug("Network request to %s failed: %s", path, exc)
            finally:
                self.network_queue.task_done()
        session.close()

    def start_network_thread(self):
        self.network_thread = threading.Thread(target=self._network_worker_loop, daemon=True)
        self.network_thread.start()

    def stop_network_thread(self):
        self.stop_network_worker.set()
        if self.network_thread and self.network_thread.is_alive():
            self.network_thread.join(timeout=2.0)

    def encode_frame(self, frame):
        try:
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if ok:
                return base64.b64encode(buf).decode("utf-8")
        except Exception as exc:
            logger.error("Frame encode error: %s", exc)
        return None

    def send_event(self, user_id, violation_type, score, frame):
        b64_image = self.encode_frame(frame)
        payload = {
            "session_id": self.session_id,
            "user_id": user_id,
            "violation_type": violation_type,
            "score": round(score),
            "screenshot": b64_image,
            "timestamp": datetime.now().isoformat(timespec="seconds")
        }
        self.enqueue_network("/api/violation", payload)

    def send_live_state(self, current_people):
        cam_active = bool(self.cam and self.cam.isOpened()) or self.simulating
        payload = {
            "session_id": self.session_id,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "camera_active": cam_active,
            "camera_index": self.cam.src if self.cam else self.camera_index,
            "camera_backend": self.cam.backend_name if self.cam else "NONE",
            "is_black_screen": bool(getattr(self.cam, "is_black_screen", False)),
            "inference_ready": self.inference_ready,
            "detector_failed": self.detector_failed,
            "display_fps": round(self.display_fps, 1),
            "inference_fps": round(self.inference_fps, 1),
            "inference_latency_ms": round(self.inference_latency_ms, 1),
            "models": self.models_status,
            "people_count": len(current_people),
            "people": current_people
        }
        self.enqueue_network("/api/state", payload)

    def sync_session_config(self):
        """Fetches active session rules & thresholds from backend (Phase 6)."""
        try:
            resp = requests.get(
                f"{self.server_url}/api/monitor/sessions/{self.session_id}/config",
                headers={"Authorization": f"Bearer {self.api_token}"} if self.api_token else {},
                timeout=1.2
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("ok"):
                    cfg = data.get("config") or {}
                    rules = data.get("rules") or cfg.get("rules") or self.session_config["rules"]
                    thresholds = cfg.get("thresholds") or self.session_config["thresholds"]
                    self.session_config = {
                        "session_type": data.get("session_type", "EXAM"),
                        "status": data.get("status", "ACTIVE"),
                        "rules": rules,
                        "thresholds": thresholds
                    }
        except Exception:
            pass

    def save_debug_snapshot(self, frame, prefix="debug"):
        """Saves a timestamped debug frame to evidence/debug_snapshots/."""
        snap_dir = BASE_DIR / "evidence" / "debug_snapshots"
        snap_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
        snap_path = snap_dir / f"{prefix}_{self.session_id}_{ts}.jpg"
        cv2.imwrite(str(snap_path), frame)
        logger.info("[Debug] Saved snapshot: %s", snap_path.name)
        return str(snap_path)

    def analyze_person_skeleton(self, kps, frame_w, frame_h):
        """
        Analyzes 17 COCO keypoints to determine exact candidate actions.
        0: nose, 1: left_eye, 2: right_eye, 3: left_ear, 4: right_ear,
        5: left_shoulder, 6: right_shoulder, 7: left_elbow, 8: right_elbow,
        9: left_wrist, 10: right_wrist
        """
        nose = kps[0]
        l_eye, r_eye = kps[1], kps[2]
        l_ear, r_ear = kps[3], kps[4]
        l_sh, r_sh = kps[5], kps[6]
        l_wr, r_wr = kps[9], kps[10]

        actions = []
        gaze_state = "FACING_SCREEN"

        # 1. Head Pose & Gaze Direction (Yaw & Pitch)
        if l_eye[2] > 0.4 and r_eye[2] > 0.4 and nose[2] > 0.4:
            eye_dist = abs(l_eye[0] - r_eye[0])
            if eye_dist > 8:
                min_eye_x = min(r_eye[0], l_eye[0])
                rel_pos = (nose[0] - min_eye_x) / eye_dist
                if rel_pos < 0.34:
                    gaze_state = "LOOKING_RIGHT"
                elif rel_pos > 0.66:
                    gaze_state = "LOOKING_LEFT"
                else:
                    gaze_state = "FACING_SCREEN"
                    
            # Check downward pitch (reading desk / lap)
            eye_avg_y = (l_eye[1] + r_eye[1]) / 2
            if nose[1] - eye_avg_y > eye_dist * 0.75:
                gaze_state = "LOOKING_DOWN"
        elif l_ear[2] > 0.30 and l_eye[2] > 0.30:
            gaze_state = "LOOKING_LEFT"
        elif r_ear[2] > 0.30 and r_eye[2] > 0.30:
            gaze_state = "LOOKING_RIGHT"
        elif nose[2] < 0.2 and l_eye[2] < 0.2 and r_eye[2] < 0.2:
            gaze_state = "FACE_OCCLUDED"

        actions.append(gaze_state)

        # 2. Hand-to-Ear Action (Secret Phone Call or Earbud Adjustment)
        for ear, ear_name in [(l_ear, "LEFT"), (r_ear, "RIGHT")]:
            if ear[2] > 0.25:
                for wr in [l_wr, r_wr]:
                    if wr[2] > 0.20:
                        dist = np.hypot(ear[0] - wr[0], ear[1] - wr[1])
                        if dist < 85:
                            actions.append("HAND_TO_EAR")
                            break

        # 3. Hand Raised in front of chest / face (holding object)
        # 3. Hand Raised in front of chest / face
        if l_sh[2] > 0.25 and r_sh[2] > 0.25:
            sh_y = (l_sh[1] + r_sh[1]) / 2
            for wr in [l_wr, r_wr]:
                if wr[2] > 0.25 and wr[1] < sh_y + 35:
                    actions.append("HAND_RAISED")
                    break

        # 4. Hand covering face / mouth / chin
        if nose[2] > 0.20:
            for wr in [l_wr, r_wr]:
                if wr[2] > 0.20:
                    dist_nose = np.hypot(nose[0] - wr[0], nose[1] - wr[1])
                    if dist_nose < 85:
                        actions.append("HAND_COVERING_FACE")
                        break

        return gaze_state, actions

    def _inference_worker(self):
        """
        Dual-Model Asynchronous Inference Loop:
        1. YOLO-Pose tracks human skeletons, counts candidates, and recognizes actions.
        2. YOLO-Detector + Trained Classifier detects and accurately classifies objects
           (cell phone, packaging box, pen/stationery, mouse, book/notes).
        """
        from ultralytics import YOLO
        import torch
        try:
            torch.set_num_threads(4)
        except Exception:
            pass

        # Load models
        try:
            det_model = YOLO(self.model_path)
            self.models_status["detector"]["loaded"] = True
            logger.info("YOLO Detector loaded.")
        except Exception as exc:
            logger.error("Failed to load detector '%s': %s", self.model_path, exc)
            self.detector_failed = True
            return

        pose_model = None
        if os.path.isfile(self.pose_model_path):
            try:
                pose_model = YOLO(self.pose_model_path)
                self.models_status["pose"]["loaded"] = True
                logger.info("YOLO Pose Action model loaded.")
            except Exception as exc:
                logger.warning("Could not load pose model: %s", exc)

        classifier_model = None
        if os.path.isfile(self.classifier_model_path):
            try:
                classifier_model = YOLO(self.classifier_model_path)
                self.models_status["classifier"]["loaded"] = True
                logger.info("Trained Guardian Classifier model loaded.")
            except Exception as exc:
                logger.warning("Could not load classifier model: %s", exc)

        self.inference_ready = True
        frame_counter = 0
        cached_skeleton_people = []

        # Startup Model Warmup (eliminates cold-start spike on first frame)
        try:
            dummy = np.zeros((480, 640, 3), dtype=np.uint8)
            det_model(dummy, imgsz=INFERENCE_SIZE, conf=0.25, classes=TARGET_CLASSES, verbose=False)
            if pose_model is not None:
                pose_model(dummy, imgsz=320, conf=0.35, verbose=False)
            if classifier_model is not None:
                classifier_model(dummy[0:64, 0:64], verbose=False)
            logger.info("AI models warmed up cleanly.")
        except Exception:
            pass

        while self.running:
            if self.simulating:
                time.sleep(0.04)
                continue

            if not self.cam or not self.cam.isOpened():
                time.sleep(0.01)
                continue

            ok, frame = self.cam.read()
            if not ok or frame is None:
                time.sleep(0.005)
                continue

            now = time.monotonic()
            frame_h, frame_w = frame.shape[:2]

            if now - self.last_config_sync >= 8.0:
                self.sync_session_config()
                self.last_config_sync = now

            rules = self.session_config.get("rules", {})
            thresholds = self.session_config.get("thresholds", {})
            session_paused = (self.session_config.get("status") == "PAUSED")
            hits_required = int(thresholds.get("phone_hits_required", PHONE_HITS_REQUIRED))
            head_turn_limit = float(thresholds.get("head_turn_seconds", 3.0))
            cls_conf_limit = float(thresholds.get("phone_conf", 0.60))

            try:
                # -----------------------------------------------------------
                # 1. Person Skeletons & Action Recognition (YOLO-Pose every 2nd frame)
                # -----------------------------------------------------------
                frame_counter += 1
                skeleton_people = []
                if pose_model is not None:
                    if frame_counter % 2 == 1 or not cached_skeleton_people:
                        pose_res = pose_model(frame, imgsz=320, conf=0.35, verbose=False)[0]
                        if pose_res.boxes is not None and len(pose_res.boxes) > 0:
                            for idx, (b, kp) in enumerate(zip(pose_res.boxes, pose_res.keypoints)):
                                coords = [int(v) for v in b.xyxy[0].tolist()]
                                x1 = max(0, min(coords[0], frame_w - 1))
                                y1 = max(0, min(coords[1], frame_h - 1))
                                x2 = max(0, min(coords[2], frame_w - 1))
                                y2 = max(0, min(coords[3], frame_h - 1))
                                conf = float(b.conf[0])
                                k_data = kp.data[0].cpu().numpy()
                                gaze, actions = self.analyze_person_skeleton(k_data, frame_w, frame_h)
                                skeleton_people.append({
                                    "box": (x1, y1, x2, y2),
                                    "conf": conf,
                                    "gaze": gaze,
                                    "actions": actions,
                                    "k_data": k_data
                                })
                        cached_skeleton_people = skeleton_people
                    else:
                        skeleton_people = cached_skeleton_people

                # Sort skeletons so primary candidate (center, largest) is first
                if skeleton_people:
                    def sk_rank(item):
                        box = item["box"]
                        area = (box[2] - box[0]) * (box[3] - box[1])
                        cx = (box[0] + box[2]) / 2
                        return -(area - abs(cx - (frame_w / 2)) * 25)
                    skeleton_people = sorted(skeleton_people, key=sk_rank)

                # -----------------------------------------------------------
                # 2. Object Detection & Fine-Grained Classifier
                # -----------------------------------------------------------
                det_res = det_model(frame, imgsz=INFERENCE_SIZE, conf=0.25, classes=TARGET_CLASSES, verbose=False)[0]

                # Fallback to detector for candidate presence if pose didn't catch the person
                if not skeleton_people and det_res.boxes is not None:
                    for d in det_res.boxes:
                        if int(d.cls[0].item()) == PERSON_CLASS and float(d.conf[0].item()) >= 0.35:
                            coords = [int(v) for v in d.xyxy[0].tolist()]
                            x1 = max(0, min(coords[0], frame_w - 1))
                            y1 = max(0, min(coords[1], frame_h - 1))
                            x2 = max(0, min(coords[2], frame_w - 1))
                            y2 = max(0, min(coords[3], frame_h - 1))
                            skeleton_people.append({
                                "box": (x1, y1, x2, y2),
                                "conf": float(d.conf[0].item()),
                                "gaze": "FACING_SCREEN",
                                "actions": ["ATTENTIVE"],
                                "k_data": None
                            })

                raw_objects = []
                if det_res.boxes is not None:
                    for d in det_res.boxes:
                        cls_id = int(d.cls[0].item())
                        conf = float(d.conf[0].item())
                        coords = tuple(int(v) for v in d.xyxy[0].tolist())
                        x1 = max(0, min(coords[0], frame_w - 1))
                        y1 = max(0, min(coords[1], frame_h - 1))
                        x2 = max(0, min(coords[2], frame_w - 1))
                        y2 = max(0, min(coords[3], frame_h - 1))
                        if x2 - x1 < 15 or y2 - y1 < 15:
                            continue
                        raw_objects.append((cls_id, conf, (x1, y1, x2, y2)))

                # Process objects with trained classifier
                annotated_objects = []
                confirmed_phones = []

                for cls_id, conf, box in raw_objects:
                    x1, y1, x2, y2 = box
                    crop = frame[y1:y2, x1:x2]
                    
                    if cls_id == PERSON_CLASS:
                        continue  # Handled robustly by pose engine

                    # If standard detector detected mouse, laptop, keyboard:
                    if cls_id in DESK_ITEM_CLASSES and cls_id != PHONE_CLASS:
                        name = DESK_ITEM_CLASSES[cls_id]
                        annotated_objects.append({
                            "box": box,
                            "label": f"{name} (OK)",
                            "color": (0, 255, 128),
                            "is_phone": False,
                            "is_violation": False
                        })
                        continue

                    # If detected as potential cell phone:
                    if cls_id == PHONE_CLASS:
                        # Stage A1: Geometry & Aspect Ratio Validation
                        geo_ok, geo_reason = is_valid_phone_geometry(box, frame_w, frame_h)
                        if not geo_ok:
                            rej_msg = f"Geo Reject: {geo_reason} (conf={conf:.2f})"
                            self.latest_rejections.append(rej_msg)
                            if self.save_debug_frames:
                                self.save_debug_snapshot(frame, prefix="geo_reject")
                            continue

                        pred_class = "cell_phone"
                        pred_conf = conf

                        # Stage A2: Fine-Grained Classifier Verification
                        if classifier_model is not None and crop.size > 0:
                            cls_res = classifier_model(crop, verbose=False)[0]
                            pred_class = classifier_model.names[cls_res.probs.top1]
                            pred_conf = float(cls_res.probs.top1conf)

                        if pred_class != "cell_phone":
                            rej_msg = f"Classifier: {pred_class} ({int(pred_conf*100)}%)"
                            self.latest_rejections.append(rej_msg)
                            if pred_class == "packaging_box":
                                annotated_objects.append({
                                    "box": box,
                                    "label": "BOX / PACKAGE (OK)",
                                    "color": (0, 255, 180),
                                    "is_phone": False,
                                    "is_violation": False
                                })
                            elif pred_class == "pen_stationery":
                                annotated_objects.append({
                                    "box": box,
                                    "label": "PEN / STATIONERY (OK)",
                                    "color": (0, 255, 128),
                                    "is_phone": False,
                                    "is_violation": False
                                })
                            elif pred_class == "book_notes":
                                allow_books = not rules.get("detect_book_notes", True)
                                annotated_objects.append({
                                    "box": box,
                                    "label": "NOTEBOOK / DOC (OK)" if allow_books else "NOTES / BOOK (REVIEW)",
                                    "color": (0, 255, 128) if allow_books else (0, 180, 255),
                                    "is_phone": False,
                                    "is_violation": not allow_books
                                })
                            elif pred_class == "mouse_peripheral":
                                annotated_objects.append({
                                    "box": box,
                                    "label": "MOUSE (OK)",
                                    "color": (0, 255, 128),
                                    "is_phone": False,
                                    "is_violation": False
                                })
                            elif pred_class == "hand_bare":
                                annotated_objects.append({
                                    "box": box,
                                    "label": "HAND / SLEEVE (OK)",
                                    "color": (180, 220, 100),
                                    "is_phone": False,
                                    "is_violation": False
                                })
                            continue

                        # Candidate Phone Verified by Classifier
                        if not rules.get("detect_phone", True):
                            continue
                        required_cls_conf = cls_conf_limit if classifier_model is not None else self.conf_threshold
                        if pred_class == "cell_phone" and pred_conf >= required_cls_conf:
                            annotated_objects.append({
                                "box": box,
                                "label": f"SMARTPHONE ({int(pred_conf*100)}%)",
                                "color": (0, 0, 255),
                                "is_phone": True,
                                "is_violation": True
                            })
                            confirmed_phones.append((pred_conf, box))
                        else:
                            self.latest_rejections.append(f"Phone low conf ({pred_conf:.2f} < {required_cls_conf:.2f})")

                # -----------------------------------------------------------
                # 3. Person Action Aggregation & Candidate Tracking
                # -----------------------------------------------------------
                processed_people = []
                num_candidates = len(skeleton_people)

                for idx, sk in enumerate(skeleton_people):
                    user_id = f"Person_{idx + 1}"
                    p_box = sk["box"]
                    gaze = sk["gaze"]
                    actions = sk["actions"]

                    if user_id not in self.person_states:
                        self.person_states[user_id] = {
                            "phone_history": deque(maxlen=PHONE_HISTORY_SIZE),
                            "phone_active": False,
                            "review_state": "MONITORING_NORMAL",
                            "primary_assoc": "NONE",
                            "phone_clear_frames": 0,
                            "away_start_time": None,
                            "away_duration": 0.0,
                            "score": 0.0,
                            "score_time": now,
                            "last_event_time": 0.0
                        }

                    state = self.person_states[user_id]
                    elapsed = max(0.0, now - state["score_time"])
                    state["score"] = max(0.0, state["score"] - elapsed * 0.4)
                    state["score_time"] = now

                    # Stage C: Multi-Person Spatial Association (Each phone assigned to closest person)
                    person_has_phone = False
                    primary_assoc = "NONE"
                    for _, ph_box in confirmed_phones:
                        is_near, assoc_type, dist = check_phone_association(ph_box, sk["box"], sk.get("k_data"))
                        if is_near:
                            # Verify if this person is the closest candidate to this phone
                            is_closest = True
                            for other_sk in skeleton_people:
                                if other_sk is not sk:
                                    _, _, other_dist = check_phone_association(ph_box, other_sk["box"], other_sk.get("k_data"))
                                    if other_dist >= 0 and other_dist < dist:
                                        is_closest = False
                                        break
                            if is_closest:
                                person_has_phone = True
                                primary_assoc = assoc_type
                                break

                    state["primary_assoc"] = primary_assoc
                    state["phone_history"].append(person_has_phone)
                    hits = sum(state["phone_history"])

                    if person_has_phone:
                        state["phone_clear_frames"] = 0
                    else:
                        state["phone_clear_frames"] += 1

                    # Stage D: Five-State Non-Accusatory Review State Machine
                    if hits == 0:
                        review_state = "MONITORING_NORMAL"
                    elif hits < 2:
                        review_state = "CANDIDATE_DETECTED"
                    elif hits < hits_required:
                        review_state = "DETECTION_UNDER_REVIEW"
                    else:
                        review_state = "POTENTIAL_PHONE_DETECTED"

                    # Stage B & E: Temporal Confirmation & Cooldown Event Trigger
                    if not session_paused and hits >= hits_required and not state["phone_active"]:
                        state["phone_active"] = True
                        review_state = "REVIEW_REQUIRED"
                        if now - state["last_event_time"] >= EVENT_COOLDOWN_SECONDS:
                            state["score"] = min(100.0, state["score"] + 30.0)
                            state["last_event_time"] = now
                            event_desc = f"POTENTIAL PHONE DETECTED ({primary_assoc}) - REVIEW REQUIRED"
                            self.send_event(user_id, event_desc, state["score"], frame.copy())
                            logger.info("Triggered phone review event for %s (%s, score=%d)", user_id, primary_assoc, round(state["score"]))
                            if self.save_debug_frames:
                                self.save_debug_snapshot(frame, prefix=f"review_{user_id}")

                    if state["phone_active"] and state["phone_clear_frames"] >= PHONE_CLEAR_FRAMES:
                        state["phone_active"] = False
                        state["phone_history"].clear()
                        review_state = "DETECTION_CLEARED"

                    state["review_state"] = review_state

                    # Head turned / Looking away tracking (Session-Rule Aware)
                    if rules.get("detect_head_turn", True) and gaze in ("LOOKING_LEFT", "LOOKING_RIGHT"):
                        if state["away_start_time"] is None:
                            state["away_start_time"] = now
                        state["away_duration"] = now - state["away_start_time"]
                    else:
                        state["away_start_time"] = None
                        state["away_duration"] = 0.0

                    if not session_paused and rules.get("detect_head_turn", True) and state["away_duration"] >= head_turn_limit:
                        if now - state["last_event_time"] >= EVENT_COOLDOWN_SECONDS:
                            state["score"] = min(100.0, state["score"] + 20.0)
                            state["last_event_time"] = now
                            self.send_event(user_id, "PERSISTENT HEAD TURN - REVIEW REQUIRED", state["score"], frame.copy())
                            logger.info("Triggered head turn event for %s (away: %.1fs)", user_id, state["away_duration"])

                    # Determine descriptive action status and visual color
                    if session_paused:
                        status = "SESSION PAUSED"
                        color = (180, 180, 180)
                    elif state["phone_active"] or hits >= hits_required:
                        status = f"POTENTIAL PHONE ({primary_assoc}) - REVIEW"
                        color = (0, 0, 255)
                    elif hits >= 2:
                        status = f"OBJECT UNDER REVIEW ({hits}/{hits_required})"
                        color = (0, 140, 255)
                    elif hits >= 1:
                        status = "CANDIDATE DETECTED"
                        color = (0, 220, 255)
                    elif rules.get("detect_hand_to_ear", True) and "HAND_TO_EAR" in actions:
                        status = "SUSPICIOUS: HAND TO EAR (PHONE CALL)"
                        color = (0, 100, 255)
                    elif rules.get("detect_head_turn", True) and state["away_duration"] >= head_turn_limit:
                        status = f"SUSPICIOUS: {gaze} (>{head_turn_limit:.0f}s)"
                        color = (0, 140, 255)
                    elif rules.get("detect_head_turn", True) and state["away_duration"] >= 1.0:
                        status = f"LOOKING AWAY ({gaze})"
                        color = (0, 200, 255)
                    elif gaze == "LOOKING_DOWN":
                        status = "LOOKING DOWN (DESK / LAP)"
                        color = (0, 220, 255)
                    elif "HAND_COVERING_FACE" in actions:
                        status = "HAND COVERING FACE / RESTING"
                        color = (180, 220, 100)
                    elif "HAND_RAISED" in actions:
                        status = "HAND RAISED"
                        color = (180, 220, 100)
                    else:
                        status = "ATTENTIVE (FACING SCREEN)"
                        color = (180, 180, 180)

                    # Multi-person alert (only in EXAM or when detect_multi_person is enabled)
                    if num_candidates > 1 and idx > 0 and rules.get("detect_multi_person", True):
                        status = "UNAUTHORIZED PERSON IN VIEW"
                        color = (0, 0, 255)

                    processed_people.append({
                        "user_id": user_id,
                        "box": p_box,
                        "status": status,
                        "review_state": review_state,
                        "primary_assoc": primary_assoc,
                        "color": color,
                        "score": round(state["score"]),
                        "phone_confirmed": bool(state["phone_active"]),
                        "head_pose": gaze,
                        "actions": actions,
                        "away_duration": round(state.get("away_duration", 0.0), 1),
                        "person_confidence": round(sk["conf"], 3)
                    })

                # Update absent candidates in state tracking (clean resets)
                current_user_ids = {p["user_id"] for p in processed_people}
                for uid, u_state in list(self.person_states.items()):
                    if uid not in current_user_ids:
                        u_state["phone_clear_frames"] += 1
                        if u_state["phone_clear_frames"] >= PHONE_CLEAR_FRAMES:
                            u_state["phone_active"] = False
                            u_state["phone_history"].clear()
                            u_state["review_state"] = "DETECTION_CLEARED"

                # Atomically publish detection snapshot
                infer_elapsed = max(0.001, time.monotonic() - now)
                with self.detection_lock:
                    self.latest_people = processed_people
                    self.latest_annotated_objects = annotated_objects
                    self.inference_latency_ms = infer_elapsed * 1000.0
                    self.inference_fps = 1.0 / infer_elapsed
                    self.last_inference_time = time.monotonic()

            except Exception as exc:
                logger.error("Inference worker error: %s", exc)

            time.sleep(0.02)

    def run(self):
        logger.info("Initializing AI Guardian Monitor...")
        logger.info("Session ID:  %s", self.session_id)
        logger.info("Server URL:  %s", self.server_url)

        def _handle_sig(signum, frame_arg):
            logger.info("Received signal %s, shutting down monitor...", signum)
            self.running = False

        try:
            signal.signal(signal.SIGTERM, _handle_sig)
            signal.signal(signal.SIGINT, _handle_sig)
        except Exception:
            pass

        # 1. Guarantee backend server is running (skip if managed by server.py)
        if not self.managed:
            ensure_backend_server(self.server_url)

        # 2. Print dashboard banner and open in default browser
        clean_url = self.server_url.rstrip("/")
        print("\n" + "=" * 65)
        print("   AI EXAM & OFFICE GUARDIAN - ENTERPRISE MONITOR")
        print(f"   Dashboard URL:  {clean_url}/")
        print(f"   Session ID:     {self.session_id}")
        print("   Shortcuts:      'Q': Exit  |  'C': Switch Camera  |  'D': Open Dashboard")
        print("=" * 65 + "\n")

        if not self.managed and not self.headless and not self.test_frames:
            try:
                webbrowser.open(f"{clean_url}/")
            except Exception:
                pass

        # 3. Start background network thread
        self.start_network_thread()

        # 4. Open Zero-Lag Threaded Video Capture
        self.running = True
        self.simulating = False
        self.cam = ThreadedCamera(self.camera_index, CAMERA_WIDTH, CAMERA_HEIGHT)

        if not self.cam.isOpened():
            logger.warning("Camera index %d could not be opened.", self.camera_index)
            self.send_live_state([])
            if self.test_frames > 0:
                logger.info("Entering simulated synthetic frame mode for %d test frames...", self.test_frames)
                self.simulating = True
            else:
                logger.error("No camera found and not in test mode. Exiting monitor cleanly.")
                self.stop_network_thread()
                return False
        else:
            self.cam.start()
            logger.info("Zero-Lag Threaded Camera pipeline started successfully.")

        # 5. Start Asynchronous Inference Thread
        inf_thread = threading.Thread(target=self._inference_worker, daemon=True)
        inf_thread.start()

        # 6. Main GUI Display Loop (Real-Time 30+ FPS, Zero-Lag)
        last_state_update = 0.0
        fps_start = time.monotonic()
        display_frame_count = 0
        display_fps = 30.0

        try:
            while self.running:
                if self.simulating:
                    frame = np.zeros((CAMERA_HEIGHT, CAMERA_WIDTH, 3), dtype=np.uint8)
                    cv2.putText(frame, f"TEST SIMULATION FRAME {display_frame_count+1}", (50, 100),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 200), 2)
                    time.sleep(0.03)
                    ok = True
                else:
                    ok, frame = self.cam.read()
                    if not ok or frame is None:
                        time.sleep(0.005)
                        continue
                    time.sleep(0.012)

                display_frame_count += 1
                now = time.monotonic()
                frame_h, frame_w = frame.shape[:2]

                # Fetch latest detection results atomically
                with self.detection_lock:
                    people = list(self.latest_people)
                    objects = list(self.latest_annotated_objects)

                # Render classified objects (pens, boxes, mice, phones)
                for obj in objects:
                    ox1, oy1, ox2, oy2 = obj["box"]
                    color = obj["color"]
                    label = obj["label"]
                    cv2.rectangle(frame, (ox1, oy1), (ox2, oy2), color, 2)
                    cv2.putText(frame, label, (ox1, max(16, oy1 - 6)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.44, color, 2, cv2.LINE_AA)

                # Render people bounding boxes & state or black camera sensor alert
                is_black = (getattr(self.cam, "is_black_screen", False) or (not self.simulating and np.mean(frame) < 3.0))
                if is_black and not self.simulating:
                    cv2.rectangle(frame, (15, frame_h // 4), (frame_w - 15, frame_h // 4 + 130), (10, 10, 40), -1)
                    cv2.rectangle(frame, (15, frame_h // 4), (frame_w - 15, frame_h // 4 + 130), (0, 140, 255), 2)
                    cv2.putText(frame, "WEBCAM SENSOR DELIVERING 0 PIXELS (BLACK)",
                                (30, frame_h // 4 + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (0, 200, 255), 2, cv2.LINE_AA)
                    cv2.putText(frame, "1. Open physical webcam slider / privacy shutter.",
                                (30, frame_h // 4 + 58), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (220, 220, 220), 1, cv2.LINE_AA)
                    cv2.putText(frame, "2. Allow Camera access in Windows Settings > Privacy.",
                                (30, frame_h // 4 + 82), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (220, 220, 220), 1, cv2.LINE_AA)
                    cv2.putText(frame, "3. Press 'C' to switch to next camera device (0/1/2).",
                                (30, frame_h // 4 + 106), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 255, 180), 1, cv2.LINE_AA)
                elif not getattr(self, "inference_ready", False):
                    # AI models loading into memory
                    cv2.putText(frame, "INITIALIZING AI VISION ENGINE...", (frame_w // 5, frame_h // 2),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 220, 255), 2, cv2.LINE_AA)
                elif getattr(self, "detector_failed", False):
                    # AI detector failed to initialize
                    cv2.putText(frame, "AI DETECTOR ERROR - RESTART MONITOR", (frame_w // 6, frame_h // 2),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 255), 2, cv2.LINE_AA)
                elif not people:
                    # Verified active inference, but zero candidates in seat
                    cv2.putText(frame, "CANDIDATE ABSENT - EMPTY SEAT", (frame_w // 4, frame_h // 2),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.70, (0, 100, 255), 2, cv2.LINE_AA)

                for p in people:
                    bx1, by1, bx2, by2 = p["box"]
                    color = p["color"]
                    cv2.rectangle(frame, (bx1, by1), (bx2, by2), color, 2)
                    label = f"{p['user_id']} | {p['status']} | Score: {p['score']}/100"
                    cv2.putText(frame, label, (bx1, max(22, by1 - 8)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 2, cv2.LINE_AA)

                # Display FPS calculation
                elapsed_fps = now - fps_start
                if elapsed_fps >= 1.0:
                    display_fps = display_frame_count / elapsed_fps
                    self.display_fps = display_fps
                    display_frame_count = 0
                    fps_start = now

                # Header Overlay
                cv2.rectangle(frame, (0, 0), (frame_w, 36), (20, 20, 25), -1)
                active_phones = sum(1 for o in objects if o.get("is_phone"))
                cam_label = f"Cam:{self.cam.src}" if self.cam else ""
                dbg_label = " | [DEBUG HUD]" if self.debug_mode else ""
                header = (
                    f"AI GUARDIAN | Session: {self.session_id} | People: {len(people)} | "
                    f"Phones: {active_phones} | {cam_label} | FPS: {display_fps:.1f}{dbg_label} | "
                    f"Q:Quit B:Debug S:Snap C:Cam D:Dash"
                )
                cv2.putText(frame, header, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (255, 255, 255), 1, cv2.LINE_AA)

                # Prediction Debug HUD Overlay
                if self.debug_mode:
                    hud_w = min(380, frame_w - 20)
                    hud_h = 240
                    hud_x = frame_w - hud_w - 10
                    hud_y = 45
                    overlay = frame.copy()
                    cv2.rectangle(overlay, (hud_x, hud_y), (hud_x + hud_w, hud_y + hud_h), (15, 15, 20), -1)
                    cv2.addWeighted(overlay, 0.85, frame, 0.15, 0, frame)
                    cv2.rectangle(frame, (hud_x, hud_y), (hud_x + hud_w, hud_y + hud_h), (0, 200, 255), 1)

                    primary_p = people[0] if people else {}
                    hud_lines = [
                        "=== PREDICTION DEBUG HUD ===",
                        f"Detector: {os.path.basename(self.model_path)} (COCO)",
                        f"Classifier: {os.path.basename(self.classifier_model_path)}",
                        f"Inference: {self.inference_latency_ms:.1f}ms ({self.inference_fps:.1f} FPS)",
                        f"Primary: {primary_p.get('user_id', 'None')} | Assoc: {primary_p.get('primary_assoc', 'NONE')}",
                        f"Review State: {primary_p.get('review_state', 'NORMAL')}",
                        "--- RECENT REJECTIONS / FILTERS ---"
                    ]
                    for rj in list(self.latest_rejections)[-3:]:
                        hud_lines.append(f"> {rj[:42]}")
                    if not self.latest_rejections:
                        hud_lines.append("> No rejections yet (clean)")
                    hud_lines.append("Shortcuts: [B] Toggle HUD  [S] Save Frame")

                    for l_idx, line_txt in enumerate(hud_lines):
                        ly = hud_y + 18 + l_idx * 18
                        c = (0, 255, 220) if l_idx == 0 else (200, 200, 200)
                        if "Reject" in line_txt or "Classifier" in line_txt and ">" in line_txt:
                            c = (100, 200, 255)
                        elif "Shortcuts:" in line_txt:
                            c = (0, 255, 140)
                        cv2.putText(frame, line_txt, (hud_x + 8, ly),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.38, c, 1, cv2.LINE_AA)

                # Send state updates periodically to dashboard (1.0s interval)
                if now - last_state_update >= STATE_UPDATE_INTERVAL:
                    self.send_live_state(people)
                    last_state_update = now

                if not self.headless:
                    cv2.imshow("AI Exam & Office Guardian", frame)
                    key = cv2.waitKey(1) & 0xFF
                    if key in (ord("q"), ord("Q"), 27):
                        logger.info("Exit requested by user ('Q' pressed).")
                        break
                    elif key in (ord("b"), ord("B")):
                        self.debug_mode = not self.debug_mode
                        logger.info("Prediction Debug HUD toggled: %s", self.debug_mode)
                    elif key in (ord("s"), ord("S")):
                        saved = self.save_debug_snapshot(frame, prefix="manual_debug")
                        logger.info("Saved manual debug frame: %s", saved)
                    elif key in (ord("c"), ord("C")):
                        if self.cam:
                            self.cam.switch_next_camera()
                    elif key in (ord("d"), ord("D")):
                        try:
                            webbrowser.open(f"{clean_url}/")
                        except Exception:
                            pass

                if self.test_frames > 0 and display_frame_count >= self.test_frames:
                    logger.info("Completed %d test frames.", self.test_frames)
                    break

        except KeyboardInterrupt:
            logger.info("Monitoring terminated via KeyboardInterrupt.")
        finally:
            self.running = False
            if self.cam:
                self.cam.release()
            if not self.headless:
                cv2.destroyAllWindows()
            self.stop_network_thread()
            logger.info("Camera resources released. Monitoring cleanly stopped.")

        return True


def parse_args():
    parser = argparse.ArgumentParser(description="AI Exam & Office Guardian - Computer Vision Monitor")
    parser.add_argument("--session", "-s", default="", help="Monitoring Session ID (e.g. EXAM_101)")
    parser.add_argument("--server", default=DEFAULT_SERVER_URL, help="Server API base URL")
    parser.add_argument("--camera", "-c", type=int, default=DEFAULT_CAMERA_INDEX, help="Camera device index")
    parser.add_argument("--model", "-m", default=DETECTOR_MODEL_PATH, help="Path to YOLO weights (.pt)")
    parser.add_argument("--headless", action="store_true", help="Run without opening GUI preview window")
    parser.add_argument("--managed", action="store_true", help="Run as managed subprocess under server.py")
    parser.add_argument("--test-frames", type=int, default=0, help="Run for N frames and exit (for testing)")
    parser.add_argument("--debug", action="store_true", help="Enable on-screen Prediction Debug HUD")
    parser.add_argument("--save-debug-frames", action="store_true", help="Save debug snapshots of candidate/rejected frames")
    parser.add_argument("--conf", type=float, default=PHONE_CONFIDENCE, help="Detection confidence threshold")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    sid = args.session
    if not sid:
        if sys.stdin.isatty() and not args.managed:
            try:
                sid = input("Enter Session ID [DEMO_SESSION]: ").strip().upper()
            except EOFError:
                sid = "DEMO_SESSION"
        if not sid:
            sid = "DEMO_SESSION"

    monitor = GuardianMonitor(
        session_id=sid,
        server_url=args.server,
        camera_index=args.camera,
        model_path=args.model,
        headless=args.headless,
        test_frames=args.test_frames,
        debug=args.debug,
        save_debug_frames=args.save_debug_frames,
        conf_threshold=args.conf,
        managed=args.managed
    )
    monitor.run()
