"""
AI Exam & Office Guardian — Shared Server-Side Vision Engine
Provides thread-safe, session-aware YOLOv8 + Pose + Guardian Classifier inference
for browser-streamed frames (/api/stream/frame) without requiring a local webcam script.
"""

import os
import time
import logging
import threading
from collections import deque
from pathlib import Path

logger = logging.getLogger("VisionEngine")


class VisionEngine:
    """Thread-safe singleton executing YOLOv8 detection, pose estimation, and classification."""

    def __init__(self):
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._loaded = False
        self._load_error = None

        self.det_model = None
        self.pose_model = None
        self.classifier_model = None
        self._fm = None

        # Per-session temporal tracking: { session_id: { user_id: state_dict } }
        self.session_person_states = {}
        self._session_pose_cache = {}
        self._session_frame_counters = {}
        self._skeleton_helper = None
        self.device = "cpu"

        base_dir = Path(__file__).resolve().parent
        # Prefer lightweight nano weights on cloud instances to stay within 512MB RAM
        detector_name = "yolov8n.pt" if (base_dir / "yolov8n.pt").is_file() else "yolov8n.pt"
        self.models_status = {
            "detector": {"name": detector_name, "loaded": False},
            "pose": {"name": "yolov8n-pose.pt", "loaded": False},
            "classifier": {"name": "guardian_classifier.pt", "loaded": False},
        }

    def ensure_loaded(self):
        if self._loaded:
            return True
        with self._load_lock:
            if self._loaded:
                return True
            try:
                from ultralytics import YOLO
                import torch
                torch.set_num_threads(1)
                import face_monitor as fm

                self._fm = fm
                if self._skeleton_helper is None:
                    self._skeleton_helper = fm.GuardianMonitor.__new__(fm.GuardianMonitor)

                try:
                    self.device = "cuda:0" if torch.cuda.is_available() else "cpu"
                    torch.set_num_threads(int(os.environ.get("TORCH_THREADS", "1")))
                except Exception:
                    self.device = "cpu"

                base_dir = Path(__file__).resolve().parent
                nano_path = base_dir / "yolov8n.pt"
                det_path = str(nano_path) if nano_path.is_file() else fm.DETECTOR_MODEL_PATH

                if os.path.isfile(det_path):
                    self.det_model = YOLO(det_path)
                    self.models_status["detector"]["loaded"] = True
                    logger.info("Loaded detector model: %s (%s)", det_path, self.device)
                else:
                    raise FileNotFoundError(f"Detector weights missing: {det_path}")

                if os.path.isfile(fm.POSE_MODEL_PATH):
                    self.pose_model = YOLO(fm.POSE_MODEL_PATH)
                    self.models_status["pose"]["loaded"] = True
                    logger.info("Loaded pose model: %s", fm.POSE_MODEL_PATH)

                if os.path.isfile(fm.CLASSIFIER_MODEL_PATH):
                    self.classifier_model = YOLO(fm.CLASSIFIER_MODEL_PATH)
                    self.models_status["classifier"]["loaded"] = True
                    logger.info("Loaded classifier model: %s", fm.CLASSIFIER_MODEL_PATH)

                self._loaded = True
                self._load_error = None
                return True
            except Exception as exc:
                self._load_error = str(exc)
                logger.exception("Failed to load AI models: %s", exc)
                return False

    def clear_session(self, session_id):
        sid = str(session_id or "DEMO_SESSION").strip().upper()
        with self._infer_lock:
            self.session_person_states.pop(sid, None)
            self._session_pose_cache.pop(sid, None)
            self._session_frame_counters.pop(sid, None)

    def process_frame(self, frame_bgr, session_id="DEMO_SESSION", session_config=None):
        """
        Runs full detection + pose + classifier + temporal validation on a BGR frame.
        Returns dict with people, objects, events_triggered, inference_latency_ms, inference_fps, models.
        """
        if not self.ensure_loaded():
            return {
                "ok": False,
                "error": self._load_error or "AI models unavailable",
                "people": [],
                "objects": [],
                "events_triggered": [],
                "inference_latency_ms": 0.0,
                "inference_fps": 0.0,
                "models": self.models_status,
            }

        fm = self._fm
        sid = str(session_id or "DEMO_SESSION").strip().upper()
        cfg = session_config or {}
        rules = cfg.get("rules") or {
            "detect_phone": True,
            "detect_book_notes": True,
            "detect_head_turn": True,
            "detect_hand_to_ear": True,
            "detect_multi_person": True,
        }
        thresholds = cfg.get("thresholds") or {}
        session_paused = (cfg.get("status") == "PAUSED")
        hits_required = int(thresholds.get("phone_hits_required", fm.PHONE_HITS_REQUIRED))
        head_turn_limit = float(thresholds.get("head_turn_seconds", 3.0))
        cls_conf_limit = float(thresholds.get("phone_conf", 0.60))

        frame_h, frame_w = frame_bgr.shape[:2]
        t0 = time.monotonic()

        with self._infer_lock:
            # 1. Pose estimation (every 2nd frame per session for 2x CPU throughput)
            cnt = self._session_frame_counters.get(sid, 0) + 1
            self._session_frame_counters[sid] = cnt
            skeleton_people = []
            if self.pose_model is not None:
                if cnt % 2 == 1 or sid not in self._session_pose_cache:
                    pose_res = self.pose_model(frame_bgr, imgsz=256, conf=0.25, verbose=False)[0]
                    if pose_res.boxes is not None and len(pose_res.boxes) > 0:
                        for b, kp in zip(pose_res.boxes, pose_res.keypoints):
                            coords = [int(v) for v in b.xyxy[0].tolist()]
                            x1 = max(0, min(coords[0], frame_w - 1))
                            y1 = max(0, min(coords[1], frame_h - 1))
                            x2 = max(0, min(coords[2], frame_w - 1))
                            y2 = max(0, min(coords[3], frame_h - 1))
                            conf = float(b.conf[0])
                            k_data = kp.data[0].cpu().numpy()
                            head_pts = sum(1 for i in range(5) if len(k_data) > i and float(k_data[i][2]) >= 0.35)
                            if conf < 0.68 or head_pts < 2:
                                continue
                            gaze, actions = self._skeleton_helper.analyze_person_skeleton(k_data, frame_w, frame_h)
                            skeleton_people.append({
                                "box": (x1, y1, x2, y2),
                                "conf": conf,
                                "gaze": gaze,
                                "actions": actions,
                                "k_data": k_data,
                            })
                    self._session_pose_cache[sid] = skeleton_people
                else:
                    skeleton_people = list(self._session_pose_cache[sid])

            if skeleton_people:
                def sk_rank(item):
                    box = item["box"]
                    area = (box[2] - box[0]) * (box[3] - box[1])
                    cx = (box[0] + box[2]) / 2
                    return -(area - abs(cx - (frame_w / 2)) * 25)
                skeleton_people = sorted(skeleton_people, key=sk_rank)

            # 2. Object Detection & Classifier Verification
            det_res = self.det_model(frame_bgr, imgsz=256, conf=0.25, classes=fm.TARGET_CLASSES, verbose=False)[0]

            if not skeleton_people and det_res.boxes is not None:
                for d in det_res.boxes:
                    if int(d.cls[0].item()) == fm.PERSON_CLASS and float(d.conf[0].item()) >= 0.70:
                        coords = [int(v) for v in d.xyxy[0].tolist()]
                        x1 = max(0, min(coords[0], frame_w - 1))
                        y1 = max(0, min(coords[1], frame_h - 1))
                        x2 = max(0, min(coords[2], frame_w - 1))
                        y2 = max(0, min(coords[3], frame_h - 1))
                        skeleton_people.append({
                            "box": (x1, y1, x2, y2),
                            "conf": float(d.conf[0].item()),
                            "gaze": "FACE_NOT_VISIBLE",
                            "actions": ["FACE_NOT_VISIBLE"],
                            "k_data": None,
                        })

            annotated_objects = []
            confirmed_phones = []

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
                    box = (x1, y1, x2, y2)

                    if cls_id == fm.PERSON_CLASS:
                        continue

                    if cls_id in fm.DESK_ITEM_CLASSES and cls_id != fm.PHONE_CLASS:
                        name = fm.DESK_ITEM_CLASSES[cls_id]
                        annotated_objects.append({
                            "box": list(box),
                            "label": f"{name} (OK)",
                            "color": "#00ff80",
                            "is_phone": False,
                            "is_violation": False,
                        })
                        continue

                    if cls_id == fm.PHONE_CLASS:
                        geo_ok, _ = fm.is_valid_phone_geometry(box, frame_w, frame_h)
                        if not geo_ok:
                            continue

                        crop = frame_bgr[y1:y2, x1:x2]
                        pred_class = "cell_phone"
                        pred_conf = conf
                        if self.classifier_model is not None and crop.size > 0:
                            cls_res = self.classifier_model(crop, verbose=False)[0]
                            pred_class = self.classifier_model.names[cls_res.probs.top1]
                            pred_conf = float(cls_res.probs.top1conf)

                        if pred_class != "cell_phone":
                            if pred_class == "book_notes":
                                allow_books = not rules.get("detect_book_notes", True)
                                annotated_objects.append({
                                    "box": list(box),
                                    "label": "NOTEBOOK / DOC (OK)" if allow_books else "NOTES / BOOK (REVIEW)",
                                    "color": "#00ff80" if allow_books else "#ffb400",
                                    "is_phone": False,
                                    "is_violation": not allow_books,
                                })
                            elif pred_class in ("packaging_box", "pen_stationery", "mouse_peripheral", "hand_bare"):
                                annotated_objects.append({
                                    "box": list(box),
                                    "label": f"{pred_class.upper()} (OK)",
                                    "color": "#00ff80",
                                    "is_phone": False,
                                    "is_violation": False,
                                })
                            continue

                        if not rules.get("detect_phone", True):
                            continue

                        req_conf = cls_conf_limit if self.classifier_model is not None else 0.28
                        if pred_conf >= req_conf:
                            annotated_objects.append({
                                "box": list(box),
                                "label": f"SMARTPHONE ({int(pred_conf * 100)}%)",
                                "color": "#ef4444",
                                "is_phone": True,
                                "is_violation": True,
                            })
                            confirmed_phones.append((pred_conf, box))

            # 3. Temporal & Spatial Person State Machine
            if sid not in self.session_person_states:
                self.session_person_states[sid] = {}
            p_states = self.session_person_states[sid]

            now = time.monotonic()
            processed_people = []
            events_triggered = []
            num_candidates = len(skeleton_people)

            for idx, sk in enumerate(skeleton_people):
                user_id = f"Person_{idx + 1}"
                p_box = sk["box"]
                gaze = sk["gaze"]
                actions = sk["actions"]

                if user_id not in p_states:
                    p_states[user_id] = {
                        "phone_history": deque(maxlen=fm.PHONE_HISTORY_SIZE),
                        "phone_active": False,
                        "review_state": "MONITORING_NORMAL",
                        "primary_assoc": "NONE",
                        "phone_clear_frames": 0,
                        "away_start_time": None,
                        "away_duration": 0.0,
                        "score": 0.0,
                        "score_time": now,
                        "last_event_time": 0.0,
                    }

                state = p_states[user_id]
                elapsed = max(0.0, now - state["score_time"])
                state["score"] = max(0.0, state["score"] - elapsed * 0.4)
                state["score_time"] = now

                person_has_phone = False
                primary_assoc = "NONE"
                for _, ph_box in confirmed_phones:
                    is_near, assoc_type, dist = fm.check_phone_association(ph_box, p_box, sk.get("k_data"))
                    if is_near:
                        is_closest = True
                        for other_sk in skeleton_people:
                            if other_sk is not sk:
                                _, _, other_dist = fm.check_phone_association(ph_box, other_sk["box"], other_sk.get("k_data"))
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

                if hits == 0:
                    review_state = "MONITORING_NORMAL"
                elif hits < 2:
                    review_state = "CANDIDATE_DETECTED"
                elif hits < hits_required:
                    review_state = "DETECTION_UNDER_REVIEW"
                else:
                    review_state = "POTENTIAL_PHONE_DETECTED"

                if not session_paused and hits >= hits_required and not state["phone_active"]:
                    state["phone_active"] = True
                    review_state = "REVIEW_REQUIRED"
                    if now - state["last_event_time"] >= fm.EVENT_COOLDOWN_SECONDS:
                        state["score"] = min(100.0, state["score"] + 30.0)
                        state["last_event_time"] = now
                        events_triggered.append({
                            "user_id": user_id,
                            "track_id": idx + 1,
                            "id": idx + 1,
                            "violation_type": f"POTENTIAL PHONE DETECTED ({primary_assoc}) - REVIEW REQUIRED",
                            "score": round(state["score"]),
                        })

                if state["phone_active"] and state["phone_clear_frames"] >= fm.PHONE_CLEAR_FRAMES:
                    state["phone_active"] = False
                    state["phone_history"].clear()
                    review_state = "DETECTION_CLEARED"

                state["review_state"] = review_state

                if rules.get("detect_head_turn", True) and gaze in ("LOOKING_LEFT", "LOOKING_RIGHT"):
                    if state["away_start_time"] is None:
                        state["away_start_time"] = now
                    state["away_duration"] = now - state["away_start_time"]
                else:
                    state["away_start_time"] = None
                    state["away_duration"] = 0.0

                if not session_paused and rules.get("detect_head_turn", True) and state["away_duration"] >= head_turn_limit:
                    if now - state["last_event_time"] >= fm.EVENT_COOLDOWN_SECONDS:
                        state["score"] = min(100.0, state["score"] + 20.0)
                        state["last_event_time"] = now
                        events_triggered.append({
                            "user_id": user_id,
                            "violation_type": "PERSISTENT HEAD TURN - REVIEW REQUIRED",
                            "score": round(state["score"]),
                        })

                if session_paused:
                    status = "SESSION PAUSED"
                    color = "#94a3b8"
                elif state["phone_active"] or hits >= hits_required:
                    status = f"POTENTIAL PHONE ({primary_assoc}) - REVIEW"
                    color = "#ef4444"
                elif hits >= 2:
                    status = f"OBJECT UNDER REVIEW ({hits}/{hits_required})"
                    color = "#f59e0b"
                elif hits >= 1:
                    status = "CANDIDATE DETECTED"
                    color = "#fbbf24"
                elif rules.get("detect_hand_to_ear", True) and "HAND_TO_EAR" in actions:
                    status = "SUSPICIOUS: HAND TO EAR (PHONE CALL)"
                    color = "#f59e0b"
                elif rules.get("detect_head_turn", True) and state["away_duration"] >= head_turn_limit:
                    status = f"SUSPICIOUS: {gaze} (>{head_turn_limit:.0f}s)"
                    color = "#f59e0b"
                elif rules.get("detect_head_turn", True) and state["away_duration"] >= 1.0:
                    status = f"LOOKING AWAY ({gaze})"
                    color = "#38bdf8"
                elif gaze == "LOOKING_DOWN":
                    status = "LOOKING DOWN (DESK / LAP)"
                    color = "#38bdf8"
                else:
                    if (sk.get("k_data") is None and sk.get("conf", 0) < 0.80) or gaze == "NO_FACE":
                        status = "FACE NOT VISIBLE"
                        color = "#f59e0b"
                    else:
                        status = "ATTENTIVE (FACING SCREEN)"
                        color = "#10b981"

                if num_candidates > 1 and idx > 0 and rules.get("detect_multi_person", True):
                    status = "UNAUTHORIZED PERSON IN VIEW"
                    color = "#ef4444"

                processed_people.append({
                    "user_id": user_id,
                    "box": list(p_box),
                    "status": status,
                    "review_state": review_state,
                    "primary_assoc": primary_assoc,
                    "color": color,
                    "score": round(state["score"]),
                    "phone_confirmed": bool(state["phone_active"]),
                    "head_pose": gaze,
                    "actions": actions,
                    "away_duration": round(state.get("away_duration", 0.0), 1),
                    "person_confidence": round(sk["conf"], 3),
                })

            current_ids = {p["user_id"] for p in processed_people}
            for uid, u_state in list(p_states.items()):
                if uid not in current_ids:
                    u_state["phone_clear_frames"] += 1
                    if u_state["phone_clear_frames"] >= fm.PHONE_CLEAR_FRAMES:
                        u_state["phone_active"] = False
                        u_state["phone_history"].clear()
                        u_state["review_state"] = "DETECTION_CLEARED"

            infer_elapsed = max(0.001, time.monotonic() - t0)
            return {
                "ok": True,
                "frame_w": frame_w,
                "frame_h": frame_h,
                "people": processed_people,
                "objects": annotated_objects,
                "events_triggered": events_triggered,
                "inference_latency_ms": round(infer_elapsed * 1000.0, 1),
                "inference_fps": round(1.0 / infer_elapsed, 1),
                "models": self.models_status,
            }


vision_engine = VisionEngine()