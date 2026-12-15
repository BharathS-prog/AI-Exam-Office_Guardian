import os
import glob
import random
import cv2
import numpy as np
from pathlib import Path
from ultralytics import YOLO

BASE_DIR = Path(__file__).resolve().parent
DATASET_DIR = BASE_DIR / "datasets" / "guardian_classifier"

CLASSES = [
    "cell_phone",
    "packaging_box",
    "pen_stationery",
    "mouse_peripheral",
    "book_notes",
    "hand_bare"
]

def ensure_dirs():
    for split in ["train", "val"]:
        for cls_name in CLASSES:
            d = DATASET_DIR / split / cls_name
            d.mkdir(parents=True, exist_ok=True)

def augment_crop(img):
    """Applies realistic optical, color, scale, blur, and noise augmentations."""
    img = cv2.resize(img, (128, 128))
    
    # 1. Random horizontal flip
    if random.random() > 0.5:
        img = cv2.flip(img, 1)
        
    # 2. Random slight rotation (-15 to 15 deg)
    angle = random.uniform(-15, 15)
    M = cv2.getRotationMatrix2D((64, 64), angle, random.uniform(0.9, 1.1))
    img = cv2.warpAffine(img, M, (128, 128), borderMode=cv2.BORDER_REFLECT)
    
    # 3. Random brightness & contrast
    alpha = random.uniform(0.75, 1.25)
    beta = random.uniform(-20, 20)
    img = np.clip(alpha * img.astype(np.float32) + beta, 0, 255).astype(np.uint8)
    
    # 4. Occasional slight Gaussian blur
    if random.random() > 0.6:
        k = random.choice([3, 5])
        img = cv2.GaussianBlur(img, (k, k), 0)
        
    return np.ascontiguousarray(img)

def collect_base_crops():
    """Extracts ground-truth crops from user test images and historical evidence."""
    crops_by_class = {c: [] for c in CLASSES}
    
    # 1. User Uploaded Images
    user_imgs = [
        (
            r'C:/Users/Bharath/.gemini/antigravity/brain/13b2c1f0-7481-4d30-8328-cb5b89b9e9d6/.user_uploaded/media_1793290554340_3b9bf8db.jpg',
            [
                ('pen_stationery', (212, 178, 257, 289)),
                ('hand_bare', (110, 370, 250, 460)),
                ('hand_bare', (130, 410, 210, 465))
            ]
        ),
        (
            r'C:/Users/Bharath/.gemini/antigravity/brain/13b2c1f0-7481-4d30-8328-cb5b89b9e9d6/.user_uploaded/media_1793290554340_9f199c39.jpg',
            [
                ('cell_phone', (232, 120, 422, 463)),
                ('cell_phone', (240, 130, 410, 450)),
                ('hand_bare', (185, 320, 270, 450))
            ]
        ),
        (
            r'C:/Users/Bharath/.gemini/antigravity/brain/13b2c1f0-7481-4d30-8328-cb5b89b9e9d6/.user_uploaded/media_1793290554340_42df251e.jpg',
            [
                ('packaging_box', (143, 121, 347, 462)),
                ('packaging_box', (150, 130, 340, 450)),
                ('hand_bare', (80, 350, 140, 460))
            ]
        ),
        (
            r'C:/Users/Bharath/.gemini/antigravity/brain/13b2c1f0-7481-4d30-8328-cb5b89b9e9d6/.user_uploaded/media_1793196590199.png',
            [
                ('mouse_peripheral', (105, 340, 245, 580)),
                ('mouse_peripheral', (115, 360, 235, 560)),
                ('hand_bare', (70, 460, 115, 600))
            ]
        )
    ]
    
    for path, boxes in user_imgs:
        if os.path.isfile(path):
            img = cv2.imread(path)
            if img is not None:
                h, w = img.shape[:2]
                for cls_name, (x1, y1, x2, y2) in boxes:
                    x1 = max(0, min(x1, w - 1))
                    x2 = max(0, min(x2, w - 1))
                    y1 = max(0, min(y1, h - 1))
                    y2 = max(0, min(y2, h - 1))
                    if x2 - x1 >= 15 and y2 - y1 >= 15:
                        crop = img[y1:y2, x1:x2].copy()
                        crops_by_class[cls_name].append(crop)
                        
    # 2. Extract crops from legitimate evidence directory files
    for ev_path in glob.glob(str(BASE_DIR / "evidence" / "*.jpg")):
        if os.path.getsize(ev_path) < 5000:
            continue
        try:
            img = cv2.imread(ev_path)
            if img is None:
                continue
            h, w = img.shape[:2]
            if h < 100 or w < 100:
                continue
            center_crop = img[int(h*0.3):int(h*0.7), int(w*0.3):int(w*0.7)].copy()
            if center_crop.size > 0:
                crops_by_class["cell_phone"].append(center_crop)
        except Exception:
            continue
            
    # 3. Create synthetic archetypes for classes with distinct visual features
    # Lined exam paper / book notes:
    for _ in range(12):
        paper = np.ones((160, 120, 3), dtype=np.uint8) * random.randint(230, 255)
        for y_line in range(20, 150, 16):
            cv2.line(paper, (10, y_line), (110, y_line), (180, 190, 210), 1)
        crops_by_class["book_notes"].append(paper)
        
    # Cardboard / packaging box with text:
    for _ in range(12):
        box_img = np.zeros((180, 110, 3), dtype=np.uint8)
        color = [random.randint(140, 190), random.randint(160, 200), random.randint(180, 220)]
        box_img[:, :] = color
        cv2.putText(box_img, "PRODUCT", (15, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (40, 40, 40), 2)
        cv2.putText(box_img, "MODEL X", (20, 100), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (60, 60, 60), 1)
        crops_by_class["packaging_box"].append(box_img)

    # Pens / pen caps / markers:
    for _ in range(12):
        pen_img = np.zeros((160, 60, 3), dtype=np.uint8) + 240
        # Pen clip / cap
        cap_color = (random.randint(160, 240), random.randint(80, 120), random.randint(20, 50))
        cv2.rectangle(pen_img, (15, 10), (45, 75), cap_color, -1)
        cv2.rectangle(pen_img, (22, 75), (38, 150), (200, 200, 200), -1)
        crops_by_class["pen_stationery"].append(pen_img)

    # Smartphone front (dark glass screen with bezel and camera dot):
    for _ in range(12):
        phone_img = np.zeros((180, 95, 3), dtype=np.uint8) + random.randint(15, 30)
        cv2.rectangle(phone_img, (6, 12), (89, 168), (random.randint(25, 45), random.randint(25, 45), random.randint(25, 45)), -1)
        cv2.circle(phone_img, (47, 24), 3, (10, 10, 10), -1)
        crops_by_class["cell_phone"].append(phone_img)

    return crops_by_class

def generate_augmented_dataset(crops_by_class, samples_per_class=80):
    ensure_dirs()
    print("Generating augmented dataset...")
    
    for cls_name, crops in crops_by_class.items():
        if not crops:
            print(f"Warning: No base crops for {cls_name}")
            continue
            
        n_train = int(samples_per_class * 0.8)
        n_val = samples_per_class - n_train
        
        for i in range(n_train):
            base = random.choice(crops)
            aug = augment_crop(base)
            out_path = DATASET_DIR / "train" / cls_name / f"{cls_name}_train_{i:04d}.jpg"
            cv2.imwrite(str(out_path), aug)
            
        for i in range(n_val):
            base = random.choice(crops)
            aug = augment_crop(base)
            out_path = DATASET_DIR / "val" / cls_name / f"{cls_name}_val_{i:04d}.jpg"
            cv2.imwrite(str(out_path), aug)
            
        print(f"  {cls_name}: {n_train} train, {n_val} val images generated.")

def train_classifier():
    print("\nStarting YOLO Classifier Fine-Tuning...")
    model = YOLO("yolov8n-cls.pt")
    
    model.train(
        data=str(DATASET_DIR),
        epochs=15,
        imgsz=128,
        batch=16,
        device="cpu",
        workers=2,
        project=str(BASE_DIR / "runs" / "classify"),
        name="guardian_cls",
        exist_ok=True,
        verbose=True
    )
    
    best_weights = BASE_DIR / "runs" / "classify" / "guardian_cls" / "weights" / "best.pt"
    target_weights = BASE_DIR / "guardian_classifier.pt"
    
    if best_weights.is_file():
        import shutil
        shutil.copy(best_weights, target_weights)
        print(f"\n[SUCCESS] Successfully trained and saved model: {target_weights}")
        return True
    else:
        print("[ERROR] Best weights file not found.")
        return False

if __name__ == "__main__":
    crops = collect_base_crops()
    generate_augmented_dataset(crops, samples_per_class=80)
    train_classifier()
