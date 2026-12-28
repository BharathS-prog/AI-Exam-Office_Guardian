import { FaceLandmarker, FilesetResolver } from "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/vision_bundle.mjs";

let faceLandmarker = null;
let edgeRunning = false;
let lastVideoTime = -1;
let frameCount = 0;
let lastFpsTime = performance.now();
let currentFps = 0;

async function initMediaPipe() {
  if (faceLandmarker) return faceLandmarker;
  const vision = await FilesetResolver.forVisionTasks(
    "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm"
  );
  faceLandmarker = await FaceLandmarker.createFromOptions(vision, {
    baseOptions: {
      modelAssetPath:
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
      delegate: "GPU",
    },
    runningMode: "VIDEO",
    numFaces: 4,
    minFaceDetectionConfidence: 0.5,
    minFacePresenceConfidence: 0.5,
    minTrackingConfidence: 0.5,
  });
  console.log("[EdgeAI] MediaPipe 30 FPS FaceLandmarker ready");
  return faceLandmarker;
}

function classifyGaze(landmarks) {
  const nose = landmarks[1];
  const leftEye = landmarks[33];
  const rightEye = landmarks[263];
  const forehead = landmarks[10];
  const chin = landmarks[152];

  const minX = Math.min(leftEye.x, rightEye.x);
  const eyeDist = Math.max(0.001, Math.abs(rightEye.x - leftEye.x));
  const relYaw = (nose.x - minX) / eyeDist;

  const faceH = Math.max(0.001, Math.abs(chin.y - forehead.y));
  const eyeY = (leftEye.y + rightEye.y) / 2;
  const relPitch = (nose.y - eyeY) / faceH;

  if (relYaw < 0.33) return { state: "LOOKING RIGHT", risk: 45, color: "#f59e0b" };
  if (relYaw > 0.67) return { state: "LOOKING LEFT", risk: 45, color: "#f59e0b" };
  if (relPitch > 0.34) return { state: "LOOKING DOWN", risk: 55, color: "#ef4444" };
  return { state: "ATTENTIVE (FACING SCREEN)", risk: 0, color: "#10b981" };
}

function getBox(landmarks, w, h) {
  let minX = 1, minY = 1, maxX = 0, maxY = 0;
  for (const pt of landmarks) {
    if (pt.x < minX) minX = pt.x;
    if (pt.y < minY) minY = pt.y;
    if (pt.x > maxX) maxX = pt.x;
    if (pt.y > maxY) maxY = pt.y;
  }
  const padX = (maxX - minX) * 0.15;
  const padY = (maxY - minY) * 0.18;
  return {
    x: Math.max(0, (minX - padX) * w),
    y: Math.max(0, (minY - padY) * h),
    w: Math.min(w, (maxX - minX + padX * 2) * w),
    h: Math.min(h, (maxY - minY + padY * 2) * h),
  };
}

function findActiveVideoAndCanvas() {
  const videos = Array.from(document.querySelectorAll("video"));
  const activeVideo = videos.find(
    (v) => v.srcObject && v.readyState >= 2 && v.videoWidth > 0
  );
  if (!activeVideo) return { video: null, canvas: null };

  const parent = activeVideo.parentElement;
  let canvas = parent ? parent.querySelector("canvas") : null;
  if (!canvas && parent) {
    canvas = document.createElement("canvas");
    canvas.style.position = "absolute";
    canvas.style.inset = "0";
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.pointerEvents = "none";
    if (getComputedStyle(parent).position === "static") {
      parent.style.position = "relative";
    }
    parent.appendChild(canvas);
  }
  return { video: activeVideo, canvas };
}

function updateLiveUI(people) {
  const nowStr = new Date().toTimeString().split(" ")[0];

  // 1. Update Last heartbeat
  document.querySelectorAll("*").forEach((el) => {
    if (el.children.length === 0 && el.textContent && el.textContent.includes("Last heartbeat:")) {
      el.textContent = `Last heartbeat: ${nowStr} (${currentFps} FPS Edge)`;
    }
  });

  // 2. Helper to update stat card numbers by card title
  function setCardStat(titleText, newValue) {
    const cards = Array.from(document.querySelectorAll(".card, .stat-card, .metric-card, section, div"));
    for (const card of cards) {
      if (card.textContent && card.textContent.includes(titleText) && card.children.length <= 5) {
        const numEl = Array.from(card.querySelectorAll("*")).find(
          (c) => c.children.length === 0 && /^\d+$/.test((c.textContent || "").trim())
        );
        if (numEl) {
          numEl.textContent = String(newValue);
          return;
        }
      }
    }
  }

  setCardStat("PEOPLE VISIBLE", people.length);
  setCardStat("ACTIVE SESSIONS", 1);

  // 3. Update Tracked Candidates panel directly
  const allHeaders = Array.from(document.querySelectorAll("h2, h3, h4, div, span"));
  const tcHeader = allHeaders.find(
    (el) => el.children.length <= 2 && (el.textContent || "").trim() === "Tracked Candidates"
  );
  if (tcHeader) {
    const panel = tcHeader.closest(".card, .panel, section, div[class*='card'], div[class*='panel']") || tcHeader.parentElement?.parentElement;
    if (panel) {
      let box = panel.querySelector("#edgeTrackedBox");
      if (!box) {
        // Hide placeholder text nodes/divs inside panel except header
        Array.from(panel.children).forEach((ch) => {
          if (!ch.contains(tcHeader) && ch !== tcHeader) ch.style.display = "none";
        });
        box = document.createElement("div");
        box.id = "edgeTrackedBox";
        box.style.marginTop = "12px";
        panel.appendChild(box);
      }

      if (people.length === 0) {
        box.innerHTML = `<div style="color:#94a3b8;padding:16px;text-align:center;">No persons currently in frame</div>`;
      } else {
        box.innerHTML = people
          .map(
            (p, i) => `
          <div style="padding:12px 14px;margin-bottom:10px;border-radius:10px;background:#0b1220;border:1px solid ${p.color};display:flex;justify-content:space-between;align-items:center;">
            <div>
              <div style="font-weight:700;color:#fff;font-size:15px;">Person_${i + 1}</div>
              <div style="font-size:12px;color:#94a3b8;">Edge AI • ${currentFps} FPS</div>
            </div>
            <div style="text-align:right;">
              <div style="font-size:12px;font-weight:700;color:${p.color};">${p.state}</div>
              <div style="font-size:12px;color:#cbd5e1;">Risk: ${p.risk}/100</div>
            </div>
          </div>`
          )
          .join("");
      }
    }
  }
}

async function edgeLoop() {
  if (!edgeRunning) return;
  const { video, canvas } = findActiveVideoAndCanvas();

  if (video && canvas && faceLandmarker) {
    if (canvas.width !== video.videoWidth || canvas.height !== video.videoHeight) {
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
    }

    if (video.currentTime !== lastVideoTime) {
      lastVideoTime = video.currentTime;
      const results = faceLandmarker.detectForVideo(video, performance.now());
      const ctx = canvas.getContext("2d");
      ctx.clearRect(0, 0, canvas.width, canvas.height);

      const faces = results.faceLandmarks || [];
      const people = [];

      faces.forEach((lm, idx) => {
        const box = getBox(lm, canvas.width, canvas.height);
        const gaze = classifyGaze(lm);
        if (faces.length > 1) {
          gaze.state = "MULTIPLE PERSONS";
          gaze.risk = 80;
          gaze.color = "#ef4444";
        }
        people.push(gaze);

        ctx.strokeStyle = gaze.color;
        ctx.lineWidth = 3;
        ctx.strokeRect(box.x, box.y, box.w, box.h);

        const label = `Person_${idx + 1} | ${gaze.state} | ${gaze.risk}/100`;
        ctx.font = "bold 14px system-ui, sans-serif";
        const tw = ctx.measureText(label).width;
        ctx.fillStyle = "rgba(15, 23, 42, 0.85)";
        ctx.fillRect(box.x, Math.max(0, box.y - 24), tw + 12, 22);
        ctx.fillStyle = gaze.color;
        ctx.fillText(label, box.x + 6, Math.max(15, box.y - 8));
      });

      frameCount++;
      const now = performance.now();
      if (now - lastFpsTime >= 300) {
        currentFps = Math.round((frameCount * 1000) / (now - lastFpsTime));
        frameCount = 0;
        lastFpsTime = now;
        updateLiveUI(people);
      }
    }
  }
  requestAnimationFrame(edgeLoop);
}

// Start immediately (ES modules run after DOMContentLoaded)
function bootEdgeAI() {
  console.log("[EdgeAI] Booting 30 FPS MediaPipe...");
  initMediaPipe().catch((e) => console.error("[EdgeAI] init error:", e));
  edgeRunning = true;
  requestAnimationFrame(edgeLoop);
}

if (document.readyState === "loading") {
  window.addEventListener("DOMContentLoaded", bootEdgeAI);
} else {
  bootEdgeAI();
}
