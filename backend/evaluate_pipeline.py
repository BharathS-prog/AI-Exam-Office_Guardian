"""
AI Exam & Office Guardian - Pipeline Evaluation Benchmark
Evaluates YOLOv8 object detection + pose + secondary verification pipeline
against real user test images containing positive, negative, and benign desk items.
"""

import os
import glob
import time
from pathlib import Path
import cv2
import numpy as np
from ultralytics import YOLO

BASE_DIR = Path(__file__).resolve().parent
DETECTOR_PATH = str(BASE_DIR / "yolov8s.pt") if (BASE_DIR / "yolov8s.pt").is_file() else str(BASE_DIR / "yolov8n.pt")
POSE_PATH = str(BASE_DIR / "yolov8n-pose.pt")
CLASSIFIER_PATH = str(BASE_DIR / "guardian_classifier.pt")

# Ground Truth Labels for User Evidence Images
GROUND_TRUTH = {
    "media_1793276226677_bbf0d1fc.jpg": {"has_phone": True,  "desc": "Smartphone held upright in front of candidate"},
    "media_1793290554340_3b9bf8db.jpg": {"has_phone": False, "desc": "Pen / stationery held upright"},
    "media_1793290554340_42df251e.jpg": {"has_phone": False, "desc": "Cardboard earbud package box held in front of chest"},
    "media_1793290554340_9f199c39.jpg": {"has_phone": True,  "desc": "Smartphone held vertically showing camera bump"},
    "media_1793525087890_ced68922.jpg": {"has_phone": True,  "desc": "Candidate sitting with smartphone in lower hand"},
    "media_1793639697854_484cf9c6.jpg": {"has_phone": False, "desc": "Candidate sitting normally in shirt (negative test)"},
    "media_1793639697855_b14903e4.jpg": {"has_phone": False, "desc": "Candidate leaning in shirt (negative test)"},
    "media_1793639697857_0a630434.jpg": {"has_phone": False, "desc": "Candidate covering mouth/face with hand"},
    "media_1793639697873_be0e33d3.jpg": {"has_phone": False, "desc": "Candidate resting chin on hand"},
    "media_1793639697876_00404847.jpg": {"has_phone": False, "desc": "Candidate sitting with arm resting on desk"}
}

def is_valid_phone_geometry(box, frame_w, frame_h):
    x1, y1, x2, y2 = box
    w = max(1, x2 - x1)
    h = max(1, y2 - y1)
    min_dim, max_dim = min(w, h), max(w, h)
    area = w * h

    if min_dim < 24 or max_dim < 45:
        return False, f"too_small ({min_dim}x{max_dim})"
    if area > (frame_w * frame_h * 0.35):
        return False, f"too_large ({area})"
    aspect_ratio = max_dim / min_dim
    if aspect_ratio < 1.35 or aspect_ratio > 3.30:
        return False, f"aspect_ratio_{aspect_ratio:.2f}"
    return True, "valid"

def run_evaluation():
    print("=" * 80)
    print("  AI EXAM & OFFICE GUARDIAN - OBJECT DETECTION & FALSE-POSITIVE BENCHMARK")
    print(f"  Detector:   {Path(DETECTOR_PATH).name}")
    print(f"  Pose:       {Path(POSE_PATH).name}")
    print(f"  Classifier: {Path(CLASSIFIER_PATH).name}")
    print("=" * 80)

    # 1. Load models
    det_model = YOLO(DETECTOR_PATH)
    pose_model = YOLO(POSE_PATH)
    cls_model = YOLO(CLASSIFIER_PATH)

    # Find test images
    img_dirs = [
        r"C:\Users\Bharath\.gemini\antigravity\brain\13b2c1f0-7481-4d30-8328-cb5b89b9e9d6\.user_uploaded",
        r"C:\Users\Bharath\.gemini\antigravity-ide\brain\13b2c1f0-7481-4d30-8328-cb5b89b9e9d6\.user_uploaded"
    ]
    test_files = {}
    for d in img_dirs:
        for p in glob.glob(os.path.join(d, "*.*")):
            bname = os.path.basename(p)
            if bname in GROUND_TRUTH and bname not in test_files:
                test_files[bname] = p

    tp = 0
    fp = 0
    tn = 0
    fn = 0
    latencies = []

    print(f"\nEvaluating {len(test_files)} verified test cases...\n")
    print(f"{'Filename':35} | {'Ground Truth':12} | {'Prediction':14} | {'Conf':6} | {'Result':8} | {'Latency':7}")
    print("-" * 95)

    for bname in sorted(GROUND_TRUTH.keys()):
        if bname not in test_files:
            continue
        p = test_files[bname]
        gt = GROUND_TRUTH[bname]
        frame = cv2.imread(p)
        if frame is None:
            continue
        frame_h, frame_w = frame.shape[:2]

        t0 = time.monotonic()

        # Step 1: Detect objects
        det_res = det_model(frame, imgsz=480, conf=0.25, classes=[0, 67, 64, 65, 66, 63, 73], verbose=False)[0]

        detected_phones = []
        rejected_candidates = []

        if det_res.boxes is not None:
            for b in det_res.boxes:
                cls_id = int(b.cls[0].item())
                conf = float(b.conf[0].item())
                coords = [int(v) for v in b.xyxy[0].tolist()]

                if cls_id == 67:  # cell phone candidate
                    valid, reason = is_valid_phone_geometry(coords, frame_w, frame_h)
                    if not valid:
                        rejected_candidates.append((coords, reason))
                        continue

                    crop = frame[coords[1]:coords[3], coords[0]:coords[2]]
                    if crop.size > 0:
                        c_res = cls_model(crop, verbose=False)[0]
                        top_class = cls_model.names[c_res.probs.top1]
                        top_conf = float(c_res.probs.top1conf)

                        if top_class == "cell_phone" and top_conf >= 0.65:
                            detected_phones.append((conf, top_conf, coords))
                        else:
                            rejected_candidates.append((coords, f"classified_as_{top_class} ({top_conf:.2f})"))

        t_elapsed = (time.monotonic() - t0) * 1000.0
        latencies.append(t_elapsed)

        pred_has_phone = len(detected_phones) > 0
        actual_has_phone = gt["has_phone"]

        gt_str = "PHONE" if actual_has_phone else "NO PHONE"
        pred_str = "PHONE DETECTED" if pred_has_phone else "CLEAN (NO PHONE)"

        if actual_has_phone and pred_has_phone:
            res_str = "PASS (TP)"
            tp += 1
            conf_str = f"{detected_phones[0][1]*100:.0f}%"
        elif not actual_has_phone and not pred_has_phone:
            res_str = "PASS (TN)"
            tn += 1
            conf_str = "N/A"
        elif actual_has_phone and not pred_has_phone:
            res_str = "FAIL (FN)"
            fn += 1
            conf_str = "N/A"
        else:
            res_str = "FAIL (FP)"
            fp += 1
            conf_str = f"{detected_phones[0][1]*100:.0f}%"

        print(f"{bname:35} | {gt_str:12} | {pred_str:16} | {conf_str:6} | {res_str:9} | {t_elapsed:.1f}ms")

    total = tp + fp + tn + fn
    accuracy = (tp + tn) / max(1, total) * 100.0
    precision = tp / max(1, (tp + fp)) * 100.0
    recall = tp / max(1, (tp + fn)) * 100.0
    specificity = tn / max(1, (tn + fp)) * 100.0
    fpr = fp / max(1, (fp + tn)) * 100.0
    fnr = fn / max(1, (fn + tp)) * 100.0
    avg_latency = sum(latencies) / max(1, len(latencies))

    print("=" * 95)
    print("  BENCHMARK SUMMARY METRICS")
    print("=" * 95)
    print(f"  Total Test Cases:          {total}")
    print(f"  True Positives  (TP):      {tp}")
    print(f"  True Negatives  (TN):      {tn}")
    print(f"  False Positives (FP):      {fp}  <-- FALSE PHONE ALARMS")
    print(f"  False Negatives (FN):      {fn}")
    print("  -------------------------------------------------------------")
    print(f"  Overall Accuracy:          {accuracy:.1f}%")
    print(f"  Precision:                 {precision:.1f}%")
    print(f"  Recall (Sensitivity):      {recall:.1f}%")
    print(f"  Specificity:               {specificity:.1f}%")
    print(f"  False-Positive Rate (FPR): {fpr:.1f}%  (Target: 0.0%)")
    print(f"  False-Negative Rate (FNR): {fnr:.1f}%")
    print(f"  Average Inference Latency: {avg_latency:.1f} ms on CPU")
    print(f"  Effective Inference Rate:  {1000.0 / max(1.0, avg_latency):.1f} FPS (Background Thread)")
    print("=" * 95)

if __name__ == "__main__":
    run_evaluation()
