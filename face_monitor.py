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
# Prefer yolov8s.pt (higher mAP and object discrimination) if present, fallback to yolov8n.pt
DEFAULT_MODEL_PATH = str(BASE_DIR / "yolov8s.pt") if (BASE_DIR / "yolov8s.pt").is_file() else str(BASE_DIR / "yolov8n.pt")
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
PHONE_CONFIDENCE = 0.60
INFERENCE_SIZE = 640
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480

# Temporal Consistency Parameters
PHONE_HISTORY_SIZE = 10
PHONE_HITS_REQUIRED = 5
PHONE_CLEAR_FRAMES = 15

PERSON_MEMORY_SECONDS = 3.0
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
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    area_a = max(1, (ax2 - ax1) * (ay2 - ay1))
    area_b = max(1, (bx2 - bx1) * (by2 - bx1))
    return inter / max(1, area_a + area_b - inter)


def box_center_distance(a, b):
    """Calculates Euclidean distance between centers of two boxes."""
    acx, acy = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    bcx, bcy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return ((acx - bcx) ** 2 + (acy - bcy) ** 2) ** 0.5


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
    # Optical sensors emit intense pure saturated red:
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
    # Computer mice and square items have aspect ratios < 1.55.
    aspect_ratio = max_dim / min_dim
    if aspect_ratio < 1.55 or aspect_ratio > 2.75:
        return False

    # 3. Minimum and Maximum Area Filters:
    min_area = 2200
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
        self.tracker_to_person = {}
        self.next_person_number = 1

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
            logger.warning("Network queue full; dropping %s state update.", path)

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
                    logger.warning("%s returned HTTP %d: %s", path, resp.status_code, resp.text[:100])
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

    def send_event(self, person_id, violation_type, score, frame):
        screenshot = self.encode_frame(frame)
        payload = {
            "session_id": self.session_id,
            "user_id": person_id,
            "violation_type": violation_type,
            "score": round(score),
            "screenshot": screenshot,
            "timestamp": datetime.now().isoformat(timespec="seconds")
        }
        self.enqueue_network("/api/violation", payload)

    def send_live_state(self, people):
        payload = {
            "session_id": self.session_id,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "people": people,
            "people_count": len(people)
        }
        self.enqueue_network("/api/state", payload)

    def get_person_key(self, track_id, box, now):
        if track_id is not None:
            old_key = self.tracker_to_person.get(track_id)
            if old_key in self.person_states:
                old = self.person_states[old_key]
                if now - old["last_seen"] <= PERSON_MEMORY_SECONDS:
                    old["box"] = box
                    old["track_id"] = track_id
                    old["last_seen"] = now
                    return old_key

        best_key = None
        best_quality = -1.0

        for key, state in self.person_states.items():
            if now - state["last_seen"] > PERSON_MEMORY_SECONDS:
                continue
            old_box = state["box"]
            overlap = box_iou(box, old_box)
            dist = box_center_distance(box, old_box)
            max_dist = max(100.0, (box[2] - box[0]) * 0.70)
            if overlap >= 0.10 or dist <= max_dist:
                quality = overlap - dist / 10000.0
                if quality > best_quality:
                    best_quality = quality
                    best_key = key

        if best_key is None:
            best_key = f"Person_{self.next_person_number}"
            self.next_person_number += 1
            self.person_states[best_key] = {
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
                "status": "MONITORING - NO PHONE DETECTED"
            }

        state = self.person_states[best_key]
        state["box"] = box
        state["track_id"] = track_id
        state["last_seen"] = now
        if track_id is not None:
            self.tracker_to_person[track_id] = best_key
        return best_key

    def run(self):
        logger.info("Initializing AI Guardian Monitor...")
        logger.info("Session ID:  %s", self.session_id)
        logger.info("Server URL:  %s", self.server_url)
        logger.info("Model File:  %s", self.model_path)

        # 1. Load YOLO model
        from ultralytics import YOLO
        try:
            model = YOLO(self.model_path)
            logger.info("Ultralytics YOLO model loaded successfully.")
        except Exception as exc:
            logger.error("Failed to load model '%s': %s", self.model_path, exc)
            return False

        # 2. Start background network thread
        self.start_network_thread()

        # 3. Open Video Capture
        cap = None
        simulating = False

        if os.name == "nt":
            cap = cv2.VideoCapture(self.camera_index, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(self.camera_index)
        else:
            cap = cv2.VideoCapture(self.camera_index)

        if not cap or not cap.isOpened():
            logger.warning("Camera index %d could not be opened.", self.camera_index)
            # Notify backend that camera is unavailable
            self.send_live_state([])
            if self.test_frames > 0:
                logger.info("Entering simulated synthetic frame mode for %d test frames...", self.test_frames)
                simulating = True
            else:
                logger.error("No camera found and not in test mode. Exiting monitor cleanly.")
                self.stop_network_thread()
                return False
        else:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAMERA_WIDTH)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAMERA_HEIGHT)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        last_state_update = 0.0
        frame_count = 0
        fps_start = time.monotonic()
        fps = 0.0

        try:
            while True:
                if simulating:
                    # Create a synthetic canvas frame for test verification
                    import numpy as np
                    frame = np.zeros((CAMERA_HEIGHT, CAMERA_WIDTH, 3), dtype=np.uint8)
                    cv2.putText(frame, f"TEST SIMULATION FRAME {frame_count+1}", (50, 100),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 200), 2)
                    time.sleep(0.05)
                    ok = True
                else:
                    ok, frame = cap.read()
                    if not ok:
                        logger.warning("Failed to grab video frame. Re-attempting...")
                        time.sleep(0.1)
                        continue

                now = time.monotonic()
                frame_count += 1
                frame_h, frame_w = frame.shape[:2]

                # Run YOLO inference with ByteTrack including desk peripheral competitor classes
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

                # Filter phone candidates: eliminate any that overlap with legitimate desk items or fail geometry/optical tests
                phone_detections = []
                for confidence, box in raw_phone_candidates:
                    # Check overlap with any recognized desk item (mouse, remote, keyboard, laptop, book)
                    overlaps_desk = any(box_iou(box, d_box) > 0.15 for _, _, d_box in desk_item_detections)
                    if overlaps_desk:
                        continue
                    crop = frame[box[1]:box[3], box[0]:box[2]]
                    if is_valid_phone_candidate(box, frame_w, frame_h, crop):
                        phone_detections.append((confidence, box))

                # Render recognized legitimate desk items (green border: DESK ITEM (OK))
                for cls_id, confidence, (dx1, dy1, dx2, dy2) in desk_item_detections:
                    name = DESK_ITEM_CLASSES.get(cls_id, "DESK ITEM")
                    cv2.rectangle(frame, (dx1, dy1), (dx2, dy2), (0, 255, 128), 1)
                    cv2.putText(frame, f"{name} (OK)", (dx1, max(16, dy1 - 4)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.40, (0, 255, 128), 1, cv2.LINE_AA)

                # Render confirmed phone candidate annotations
                for confidence, (px1, py1, px2, py2) in phone_detections:
                    cv2.rectangle(frame, (px1, py1), (px2, py2), (0, 165, 255), 2)
                    cv2.putText(frame, f"PHONE? {confidence:.2f}", (px1, max(18, py1 - 6)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 165, 255), 2, cv2.LINE_AA)

                current_people = []
                gray_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if (self.enable_head_pose and self.face_cascade) else None

                for track_id, person_conf, person_box in person_detections:
                    user_id = self.get_person_key(track_id, person_box, now)
                    state = self.person_states[user_id]

                    # Score decay over time without violations
                    elapsed = max(0.0, now - state["score_time"])
                    state["score"] = max(0.0, state["score"] - elapsed * 0.4)
                    state["score_time"] = now
                    state["last_seen"] = now

                    # 1. Phone proximity check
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

                    # Trigger candidate phone event after temporal consistency checks (3/8 hits)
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

                    # 2. Facial Orientation & Head-Pose Analysis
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

                    # Temporal check: persistent head turning away for >= 3.0 seconds
                    if state.get("away_duration", 0.0) >= 3.0:
                        if now - state["last_event_time"] >= EVENT_COOLDOWN_SECONDS:
                            state["score"] = min(100.0, state["score"] + 20.0)
                            state["last_event_time"] = now
                            self.send_event(user_id, "PERSISTENT HEAD TURN - REVIEW", state["score"], frame.copy())
                            logger.info("Triggered head turn event for %s (away duration: %.1fs)", user_id, state["away_duration"])

                    # Determine status and label color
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
                    bx1, by1, bx2, by2 = person_box
                    cv2.rectangle(frame, (bx1, by1), (bx2, by2), color, 2)
                    label = f"{user_id} | {status} | Score: {round(state['score'])}/100"
                    cv2.putText(frame, label, (bx1, max(22, by1 - 8)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 2, cv2.LINE_AA)

                    current_people.append({
                        "user_id": user_id,
                        "track_id": track_id,
                        "status": status,
                        "score": round(state["score"]),
                        "phone_confirmed": bool(state["phone_active"]),
                        "phone_candidate": bool(phone_candidate),
                        "head_pose": pose,
                        "away_duration": round(state.get("away_duration", 0.0), 1),
                        "person_confidence": round(person_conf, 3)
                    })

                # Expire lost person states
                for key, state in list(self.person_states.items()):
                    if now - state["last_seen"] > PERSON_MEMORY_SECONDS:
                        self.person_states.pop(key, None)
                        for trk_id, m_key in list(self.tracker_to_person.items()):
                            if m_key == key:
                                self.tracker_to_person.pop(trk_id, None)

                # FPS calculation
                elapsed_fps = now - fps_start
                if elapsed_fps >= 1.0:
                    fps = frame_count / elapsed_fps
                    frame_count = 0
                    fps_start = now

                # Header Overlay
                cv2.rectangle(frame, (0, 0), (frame_w, 36), (20, 20, 25), -1)
                header = (
                    f"AI GUARDIAN | Session: {self.session_id} | People: {len(current_people)} | "
                    f"Phones: {len(phone_detections)} | FPS: {fps:.1f} | Q: Exit"
                )
                cv2.putText(frame, header, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255), 2, cv2.LINE_AA)

                # Send state updates periodically
                if now - last_state_update >= STATE_UPDATE_INTERVAL:
                    self.send_live_state(current_people)
                    last_state_update = now

                if not self.headless:
                    cv2.imshow("AI Exam & Office Guardian", frame)
                    key = cv2.waitKey(1) & 0xFF
                    if key in (ord("q"), ord("Q")):
                        logger.info("Exit requested by user.")
                        break

                if self.test_frames > 0 and frame_count >= self.test_frames:
                    logger.info("Completed %d test frames.", self.test_frames)
                    break

        except KeyboardInterrupt:
            logger.info("Monitoring terminated via KeyboardInterrupt.")
        finally:
            if cap:
                cap.release()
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
        # Check environment or allow interactive input if stdin is interactive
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
