import os
import sys
import time
import queue
import base64
import argparse
import logging
import threading
import subprocess
from collections import deque
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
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
# Default to yolov8n.pt for ultra-fast 0-lag real-time CPU performance (30+ FPS display)
DEFAULT_MODEL_PATH = str(BASE_DIR / "yolov8n.pt")
DEFAULT_CAMERA_INDEX = int(os.environ.get("GUARDIAN_CAMERA", 0))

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
PERSON_CONFIDENCE = 0.40
PHONE_CONFIDENCE = 0.55
INFERENCE_SIZE = 480
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480

# Temporal Consistency Parameters
PHONE_HISTORY_SIZE = 8
PHONE_HITS_REQUIRED = 4
PHONE_CLEAR_FRAMES = 12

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


def phone_near_person(phone_box, person_box):
    """Visual proximity check to associate phone candidate with person."""
    px1, py1, px2, py2 = person_box
    ox1, oy1, ox2, oy2 = phone_box
    pw, ph = max(1, px2 - px1), max(1, py2 - py1)
    ow, oh = max(1, ox2 - ox1), max(1, oy2 - oy1)

    # Reject box if phone appears unrealistically huge relative to person
    if ow > pw * 0.70 or oh > ph * 0.75:
        return False

    cx, cy = (ox1 + ox2) / 2, (oy1 + oy2) / 2
    return (
        px1 - pw * 0.20 <= cx <= px2 + pw * 0.20
        and py1 - ph * 0.10 <= cy <= py2 + ph * 0.15
    )


def has_optical_mouse_sensor(crop):
    """Detects active red optical tracking sensor on underside of computer mice."""
    if crop is None or crop.size == 0:
        return False
    b, g, r = cv2.split(crop)
    # Optical sensors emit intense pure saturated red
    sensor_mask = (r > 165) & (r > (g.astype(int) * 1.6)) & (r > (b.astype(int) * 1.6))
    red_count = int(np.sum(sensor_mask))
    return 10 <= red_count <= 800


def is_valid_phone_candidate(box, frame_w, frame_h, crop=None):
    """
    Applies geometric aspect-ratio, dimension, and optical filters to reject false positives
    such as computer mice, pens, pencils, stylus, wires, fingers, or background borders.
    """
    x1, y1, x2, y2 = box
    w = max(1, x2 - x1)
    h = max(1, y2 - y1)
    min_dim = min(w, h)
    max_dim = max(w, h)
    area = w * h

    # 1. Reject objects that are too thin (pens, pencils, wires, stylus)
    if min_dim < 34:
        return False

    # 2. Aspect Ratio Validation:
    # Modern smartphones have an aspect ratio (longer / shorter) of ~1.65 : 1 to ~2.3 : 1.
    # Allowing for tilt, the ratio must be strictly between 1.55 and 2.75.
    # Pens have aspect ratios > 3.0.
    # Computer mice have aspect ratios < 1.55.
    aspect_ratio = max_dim / min_dim
    if aspect_ratio < 1.55 or aspect_ratio > 2.75:
        return False

    # 3. Minimum and Maximum Area Filters:
    min_area = 2000
    max_area = int(frame_w * frame_h * 0.35)
    if area < min_area or area > max_area:
        return False

    # 4. Longest dimension minimum:
    if max_dim < 65:
        return False

    # 5. Optical mouse sensor glow rejection
    if crop is not None and has_optical_mouse_sensor(crop):
        return False

    return True


class ThreadedCamera:
    """
    High-performance zero-latency video grabber.
    Continuously drains DirectShow frame buffers in a dedicated daemon thread
    so that read() always returns the instantaneous real-time camera frame.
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

        if os.name == "nt":
            self.cap = cv2.VideoCapture(self.src, cv2.CAP_DSHOW)
            if not self.cap.isOpened():
                self.cap.release()
                self.cap = cv2.VideoCapture(self.src)
        else:
            self.cap = cv2.VideoCapture(self.src)

        if self.cap and self.cap.isOpened():
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            ok, initial_frame = self.cap.read()
            if ok and initial_frame is not None:
                self.frame = initial_frame

    def start(self):
        if not self.cap or not self.cap.isOpened():
            return False
        self.running = True
        self.thread = threading.Thread(target=self._capture_worker, daemon=True)
        self.thread.start()
        return True

    def _capture_worker(self):
        while self.running and self.cap and self.cap.isOpened():
            ok, frame = self.cap.read()
            if ok and frame is not None:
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
                 camera_index=DEFAULT_CAMERA_INDEX, model_path=DEFAULT_MODEL_PATH,
                 headless=False, test_frames=0, enable_head_pose=True):
        self.session_id = str(session_id).strip().upper() or "DEMO_SESSION"
        self.server_url = server_url.rstrip("/")
        self.camera_index = camera_index
        self.model_path = model_path
        self.headless = headless
        self.test_frames = test_frames
        self.enable_head_pose = enable_head_pose

        self.person_states = {}
        self.cam = None
        self.simulating = False
        self.running = False

        # Detection thread sharing
        self.detection_lock = threading.Lock()
        self.latest_people = []
        self.latest_phones = []
        self.latest_desk_items = []
        self.inference_fps = 0.0

        # OpenCV Cascades for Head Pose & Orientation Analysis
        self.face_cascade = None
        self.profile_cascade = None
        if self.enable_head_pose:
            try:
                fc = cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
                pc = cv2.data.haarcascades + 'haarcascade_profileface.xml'
                if os.path.isfile(fc) and os.path.isfile(pc):
                    self.face_cascade = cv2.CascadeClassifier(fc)
                    self.profile_cascade = cv2.CascadeClassifier(pc)
                    logger.info("Facial orientation and head-pose cascades loaded.")
            except Exception as exc:
                logger.warning("Could not load facial orientation cascades: %s", exc)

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
        payload = {
            "session_id": self.session_id,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "camera_active": True,
            "people_count": len(current_people),
            "people": current_people
        }
        self.enqueue_network("/api/state", payload)

    def assign_person_slots(self, person_detections, now):
        """
        Guarantees rock-solid candidate identities.
        In an examination / desk environment:
        - The primary candidate in front of the screen is ALWAYS Person_1.
        - Additional background people are assigned Person_2, Person_3, etc.
        - Person numbers NEVER increment to Person_65.
        """
        if not person_detections:
            return []

        # Sort detected persons: primary person (largest box area, center of frame) first
        def person_rank(item):
            track_id, conf, box = item
            area = (box[2] - box[0]) * (box[3] - box[1])
            cx = (box[0] + box[2]) / 2
            center_dist = abs(cx - (CAMERA_WIDTH / 2))
            return -(area - center_dist * 20)

        sorted_persons = sorted(person_detections, key=person_rank)

        assigned = []
        for idx, (track_id, conf, box) in enumerate(sorted_persons):
            slot_id = f"Person_{idx + 1}"
            if slot_id not in self.person_states:
                self.person_states[slot_id] = {
                    "box": box,
                    "track_id": track_id,
                    "last_seen": now,
                    "phone_history": deque(maxlen=PHONE_HISTORY_SIZE),
                    "phone_active": False,
                    "phone_clear_frames": 0,
                    "head_pose": "FORWARD",
                    "away_start_time": None,
                    "away_duration": 0.0,
                    "score": 0.0,
                    "score_time": now,
                    "last_event_time": 0.0,
                    "status": "MONITORING - ATTENTIVE"
                }
            state = self.person_states[slot_id]
            state["box"] = box
            state["track_id"] = track_id
            state["last_seen"] = now
            assigned.append((slot_id, conf, box))

        return assigned

    def _inference_worker(self):
        """
        Background inference loop running asynchronously.
        Executes YOLO and head-pose cascades on the latest available frame
        without stalling or lagging the 30 FPS camera display thread.
        """
        from ultralytics import YOLO
        import torch
        try:
            torch.set_num_threads(4)
        except Exception:
            pass

        try:
            model = YOLO(self.model_path)
            logger.info("YOLO model loaded in background worker.")
        except Exception as exc:
            logger.error("Failed to load model '%s': %s", self.model_path, exc)
            return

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

            try:
                # Run YOLO tracking with desk peripheral competitor classes
                results = model.track(
                    frame,
                    persist=True,
                    tracker="bytetrack.yaml",
                    conf=0.25,
                    iou=0.45,
                    classes=TARGET_CLASSES,
                    imgsz=INFERENCE_SIZE,
                    verbose=False,
                    device="cpu"
                )

                person_detections = []
                raw_phone_candidates = []
                desk_item_detections = []

                if results and results[0].boxes is not None:
                    for detection in results[0].boxes:
                        cls_id = int(detection.cls[0].item())
                        confidence = float(detection.conf[0].item())
                        coords = tuple(int(v) for v in detection.xyxy[0].tolist())
                        x1 = max(0, min(coords[0], frame_w - 1))
                        y1 = max(0, min(coords[1], frame_h - 1))
                        x2 = max(0, min(coords[2], frame_w - 1))
                        y2 = max(0, min(coords[3], frame_h - 1))
                        if x2 <= x1 or y2 <= y1:
                            continue
                        box = (x1, y1, x2, y2)

                        if cls_id == PERSON_CLASS and confidence >= PERSON_CONFIDENCE:
                            track_id = int(detection.id[0].item()) if detection.id is not None else None
                            person_detections.append((track_id, confidence, box))
                        elif cls_id in DESK_ITEM_CLASSES and confidence >= 0.25:
                            desk_item_detections.append((cls_id, confidence, box))
                        elif cls_id == PHONE_CLASS and confidence >= PHONE_CONFIDENCE:
                            raw_phone_candidates.append((confidence, box))

                # Filter phone candidates
                phone_detections = []
                for confidence, box in raw_phone_candidates:
                    overlaps_desk = any(box_iou(box, d_box) > 0.15 for _, _, d_box in desk_item_detections)
                    if overlaps_desk:
                        continue
                    crop = frame[box[1]:box[3], box[0]:box[2]]
                    if is_valid_phone_candidate(box, frame_w, frame_h, crop):
                        phone_detections.append((confidence, box))

                # Assign stable person slots (Person_1, etc.)
                assigned_people = self.assign_person_slots(person_detections, now)

                # Head pose analysis on primary person
                gray_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if (self.enable_head_pose and self.face_cascade) else None
                processed_people = []

                for user_id, person_conf, person_box in assigned_people:
                    state = self.person_states[user_id]
                    elapsed = max(0.0, now - state["score_time"])
                    state["score"] = max(0.0, state["score"] - elapsed * 0.4)
                    state["score_time"] = now

                    # Phone proximity check
                    phone_candidate = any(
                        phone_near_person(ph_box, person_box)
                        for _, ph_box in phone_detections
                    )
                    state["phone_history"].append(phone_candidate)
                    hits = sum(state["phone_history"])

                    if phone_candidate:
                        state["phone_clear_frames"] = 0
                    else:
                        state["phone_clear_frames"] += 1

                    # Trigger candidate phone event after temporal consistency checks
                    if hits >= PHONE_HITS_REQUIRED and not state["phone_active"]:
                        state["phone_active"] = True
                        if now - state["last_event_time"] >= EVENT_COOLDOWN_SECONDS:
                            state["score"] = min(100.0, state["score"] + 25.0)
                            state["last_event_time"] = now
                            self.send_event(user_id, "PHONE OBSERVED - REVIEW", state["score"], frame.copy())
                            logger.info("Triggered review event for %s (score=%d)", user_id, round(state["score"]))

                    if state["phone_active"] and state["phone_clear_frames"] >= PHONE_CLEAR_FRAMES:
                        state["phone_active"] = False
                        state["phone_history"].clear()

                    # Facial orientation
                    pose = "FORWARD"
                    if self.enable_head_pose and self.face_cascade and gray_frame is not None:
                        px1, py1, px2, py2 = person_box
                        head_h = max(25, int((py2 - py1) * 0.42))
                        head_roi = gray_frame[py1 : py1 + head_h, px1 : px2]
                        if head_roi.shape[0] >= 30 and head_roi.shape[1] >= 30:
                            front_faces = self.face_cascade.detectMultiScale(
                                head_roi, scaleFactor=1.15, minNeighbors=3, minSize=(25, 25)
                            )
                            if len(front_faces) > 0:
                                pose = "FORWARD"
                                state["away_start_time"] = None
                                state["away_duration"] = 0.0
                            elif self.profile_cascade:
                                prof_faces = self.profile_cascade.detectMultiScale(
                                    head_roi, scaleFactor=1.15, minNeighbors=3, minSize=(25, 25)
                                )
                                prof_faces_flip = self.profile_cascade.detectMultiScale(
                                    cv2.flip(head_roi, 1), scaleFactor=1.15, minNeighbors=3, minSize=(25, 25)
                                )
                                if len(prof_faces) > 0 or len(prof_faces_flip) > 0:
                                    pose = "LOOKING ASIDE"
                                    if state["away_start_time"] is None:
                                        state["away_start_time"] = now
                                    state["away_duration"] = now - state["away_start_time"]
                                else:
                                    pose = "OCCLUDED"
                                    state["away_start_time"] = None
                                    state["away_duration"] = 0.0

                    state["head_pose"] = pose

                    if state.get("away_duration", 0.0) >= 3.0:
                        if now - state["last_event_time"] >= EVENT_COOLDOWN_SECONDS:
                            state["score"] = min(100.0, state["score"] + 20.0)
                            state["last_event_time"] = now
                            self.send_event(user_id, "PERSISTENT HEAD TURN - REVIEW", state["score"], frame.copy())
                            logger.info("Triggered head turn event for %s (away duration: %.1fs)", user_id, state["away_duration"])

                    if state["phone_active"]:
                        status, color = "PHONE OBSERVED - REVIEW", (0, 0, 255)
                    elif state.get("away_duration", 0.0) >= 3.0:
                        status, color = "PERSISTENT HEAD TURN - REVIEW", (0, 140, 255)
                    elif state.get("away_duration", 0.0) >= 1.0:
                        status, color = "HEAD TURNED / ASIDE", (0, 200, 255)
                    elif phone_candidate or hits > 0:
                        status, color = "CHECKING OBJECT", (0, 165, 255)
                    elif phone_detections:
                        status, color = "OBJECT DETECTED - REVIEW", (255, 180, 0)
                    else:
                        status = "MONITORING - ATTENTIVE" if pose == "FORWARD" else f"MONITORING - {pose}"
                        color = (180, 180, 180) if pose == "FORWARD" else (0, 220, 255)

                    state["status"] = status
                    processed_people.append({
                        "user_id": user_id,
                        "box": person_box,
                        "status": status,
                        "color": color,
                        "score": round(state["score"]),
                        "phone_confirmed": bool(state["phone_active"]),
                        "phone_candidate": bool(phone_candidate),
                        "head_pose": pose,
                        "away_duration": round(state.get("away_duration", 0.0), 1),
                        "person_confidence": round(person_conf, 3)
                    })

                # Publish detection snapshot atomically
                with self.detection_lock:
                    self.latest_people = processed_people
                    self.latest_phones = phone_detections
                    self.latest_desk_items = desk_item_detections
                    self.inference_fps = 1.0 / max(0.001, time.monotonic() - now)

            except Exception as exc:
                logger.error("Inference worker error: %s", exc)

            time.sleep(0.005)

    def run(self):
        logger.info("Initializing AI Guardian Monitor...")
        logger.info("Session ID:  %s", self.session_id)
        logger.info("Server URL:  %s", self.server_url)
        logger.info("Model File:  %s", self.model_path)

        # 1. Start background network thread
        self.start_network_thread()

        # 2. Open Zero-Lag Threaded Video Capture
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

        # 3. Start Asynchronous Inference Thread
        inf_thread = threading.Thread(target=self._inference_worker, daemon=True)
        inf_thread.start()

        # 4. Main GUI Display Loop (Real-Time 30+ FPS, Zero-Lag)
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

                display_frame_count += 1
                now = time.monotonic()
                frame_h, frame_w = frame.shape[:2]

                # Fetch latest detection results atomically
                with self.detection_lock:
                    people = list(self.latest_people)
                    phones = list(self.latest_phones)
                    desk_items = list(self.latest_desk_items)

                # Render recognized legitimate desk items (green border: DESK ITEM (OK))
                for cls_id, confidence, (dx1, dy1, dx2, dy2) in desk_items:
                    name = DESK_ITEM_CLASSES.get(cls_id, "DESK ITEM")
                    cv2.rectangle(frame, (dx1, dy1), (dx2, dy2), (0, 255, 128), 1)
                    cv2.putText(frame, f"{name} (OK)", (dx1, max(16, dy1 - 4)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.40, (0, 255, 128), 1, cv2.LINE_AA)

                # Render confirmed phone candidate annotations
                for confidence, (px1, py1, px2, py2) in phones:
                    cv2.rectangle(frame, (px1, py1), (px2, py2), (0, 165, 255), 2)
                    cv2.putText(frame, f"PHONE? {confidence:.2f}", (px1, max(18, py1 - 6)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 165, 255), 2, cv2.LINE_AA)

                # Render people bounding boxes & state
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
                    display_frame_count = 0
                    fps_start = now

                # Header Overlay
                cv2.rectangle(frame, (0, 0), (frame_w, 36), (20, 20, 25), -1)
                header = (
                    f"AI GUARDIAN | Session: {self.session_id} | People: {len(people)} | "
                    f"Phones: {len(phones)} | FPS: {display_fps:.1f} (0-Lag) | Q: Exit"
                )
                cv2.putText(frame, header, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (255, 255, 255), 2, cv2.LINE_AA)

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
    parser.add_argument("--model", "-m", default=DEFAULT_MODEL_PATH, help="Path to YOLO weights (.pt)")
    parser.add_argument("--headless", action="store_true", help="Run without opening GUI preview window")
    parser.add_argument("--test-frames", type=int, default=0, help="Run for N frames and exit (for testing)")
    parser.add_argument("--no-head-pose", action="store_true", help="Disable facial orientation / head-pose checking")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    sid = args.session
    if not sid:
        if sys.stdin.isatty():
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
        enable_head_pose=not args.no_head_pose
    )
    monitor.run()
