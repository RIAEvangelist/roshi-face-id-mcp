"""100% Local Multi-Face Detection, Alignment, Embedding & Live Presence Engine.

Architecture:
  - Primary Engine (`sface_onnx_v1`):
      * Detector:   OpenCV Zoo YuNet (`face_detection_yunet_2023mar.onnx`, MIT, ~232 KB, 5-pt landmarks)
      * Recognizer: OpenCV Zoo SFace (`face_recognition_sface_2021dec.onnx`, Apache-2.0, ~38.7 MB, 128-D L2)
      * Runs on CPU (~0 MB GPU VRAM, ~15-25 ms/frame), thread-capped via `apply_resource_caps`.
  - Offline / Synthetic Fallback (`geometric_hog_v1`):
      * Zero-download deterministic 128-D L2-normalized spatial gradient + luminance descriptor so
        unit tests and air-gapped environments work cleanly without downloading ONNX weights.
  - Live Webcam Monitor (`LiveFaceMonitor`):
      * Multi-face tracking, live MJPEG preview (`overlay`, `landmarks_only`, `privacy_blur`, `raw`),
        burst-angle enrollment capture, distance & gaze estimation, and Agent Board event emission.
"""

from __future__ import annotations

import base64
import hashlib
import math
import threading
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .config import apply_resource_caps, get_models_dir, load_engine_settings
from .models import ensure_model_downloaded, get_models_status
from .schema import build_presence_payload, clamp, estimate_distance_and_volume, utc_now_iso

try:
    import cv2  # type: ignore[import-not-found]
except Exception:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-8:
        arr = arr / norm
    return arr.astype(np.float32)


def decode_image_input(
    *,
    image_path: str | Path | None = None,
    image_b64: str | None = None,
    image_bytes: bytes | None = None,
) -> tuple[np.ndarray, str]:
    """Decode an image from file path, base64 string, or raw bytes into a BGR uint8 ndarray + SHA-256."""
    if cv2 is None:
        raise RuntimeError("opencv-python is required to decode images.")

    raw_bytes: bytes
    if image_bytes is not None:
        raw_bytes = bytes(image_bytes)
    elif image_b64:
        b64 = str(image_b64).strip()
        if "," in b64 and b64.lower().startswith("data:"):
            b64 = b64.split(",", 1)[1]
        raw_bytes = base64.b64decode(b64)
    elif image_path:
        p = Path(image_path).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Image file not found: {p}")
        raw_bytes = p.read_bytes()
    else:
        raise ValueError("Provide image_path, image_b64, or image_bytes.")

    sha = hashlib.sha256(raw_bytes).hexdigest()
    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None or bgr.size == 0:
        raise ValueError("Unable to decode image bytes (unsupported or corrupt image format).")
    return bgr, sha


def encode_jpeg(bgr: np.ndarray, quality: int = 86) -> bytes:
    if cv2 is None:
        raise RuntimeError("opencv-python is required to encode JPEG images.")
    ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise RuntimeError("Failed to encode JPEG image.")
    return buf.tobytes()


def compute_face_quality(crop_bgr: np.ndarray, yaw_proxy: float = 0.0, roll_deg: float = 0.0) -> float:
    """Compute a [0..1] face sample quality score from sharpness, size, brightness, and pose."""
    if crop_bgr is None or crop_bgr.size == 0 or cv2 is None:
        return 0.0
    h, w = crop_bgr.shape[:2]
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY) if crop_bgr.ndim == 3 else crop_bgr

    # Sharpness via Laplacian variance
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    sharp_score = clamp(lap_var / 180.0, 0.0, 1.0)

    # Resolution score
    min_dim = min(h, w)
    size_score = clamp((min_dim - 28.0) / 112.0, 0.05, 1.0)

    # Exposure / brightness balance (ideal mean luminance around 115..155)
    mean_lum = float(gray.mean())
    lum_penalty = abs(mean_lum - 130.0) / 130.0
    bright_score = clamp(1.0 - lum_penalty * 0.85, 0.1, 1.0)

    # Frontal pose score
    pose_score = clamp(1.0 - abs(yaw_proxy) * 1.15 - (abs(roll_deg) / 60.0) * 0.45, 0.15, 1.0)

    score = 0.36 * sharp_score + 0.24 * size_score + 0.18 * bright_score + 0.22 * pose_score
    return round(clamp(score, 0.01, 0.999), 4)


def compute_geometric_embedding(crop_bgr: np.ndarray) -> np.ndarray:
    """Deterministic zero-download 128-D L2-normalized descriptor (multi-grid HOG + luminance + color stats)."""
    if cv2 is None:
        raise RuntimeError("opencv-python is required for geometric fallback embeddings.")
    resized = cv2.resize(crop_bgr, (64, 64), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    lab = cv2.cvtColor(resized, cv2.COLOR_BGR2LAB).astype(np.float32) / 255.0

    # Gradients over 4x4 spatial cells x 6 orientation bins = 96 dims
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy) + 1e-6
    ang = (np.arctan2(gy, gx) + math.pi) / (2.0 * math.pi)  # [0, 1)

    feats: list[float] = []
    cell = 16
    for cy in range(4):
        for cx in range(4):
            y0, y1 = cy * cell, (cy + 1) * cell
            x0, x1 = cx * cell, (cx + 1) * cell
            m_cell = mag[y0:y1, x0:x1]
            a_cell = ang[y0:y1, x0:x1]
            hist = np.zeros(6, dtype=np.float32)
            bins = np.clip((a_cell * 6).astype(np.int32), 0, 5)
            for b in range(6):
                hist[b] = float(m_cell[bins == b].sum())
            h_norm = float(np.linalg.norm(hist))
            if h_norm > 1e-6:
                hist /= h_norm
            feats.extend(hist.tolist())

    # Mean + std of 4x4 grid grayscale (16 dims) + 2x2 LAB chrominance (16 dims) -> total 128 dims
    for cy in range(4):
        for cx in range(4):
            patch = gray[cy * 16 : (cy + 1) * 16, cx * 16 : (cx + 1) * 16]
            feats.append(float(patch.mean()) - 0.5)

    for cy in range(2):
        for cx in range(2):
            patch_lab = lab[cy * 32 : (cy + 1) * 32, cx * 32 : (cx + 1) * 32]
            for ch in (1, 2):
                feats.append(float(patch_lab[:, :, ch].mean()) - 0.5)
                feats.append(float(patch_lab[:, :, ch].std()))

    return _l2_normalize(np.array(feats[:128], dtype=np.float32))


def _estimate_pose_from_5pt(lm: dict[str, list[float]]) -> tuple[float, float, bool]:
    """Estimate head yaw proxy [-1..1], roll degrees, and gaze_on_screen from 5 facial landmarks."""
    try:
        re = lm["right_eye"]
        le = lm["left_eye"]
        nose = lm["nose"]
        dx = float(le[0]) - float(re[0])
        dy = float(le[1]) - float(re[1])
        roll_deg = math.degrees(math.atan2(dy, dx if abs(dx) > 1e-6 else 1e-6))
        eye_mid_x = 0.5 * (float(re[0]) + float(le[0]))
        eye_dist = max(1e-4, math.hypot(dx, dy))
        yaw_proxy = clamp((float(nose[0]) - eye_mid_x) / (eye_dist * 0.75), -1.0, 1.0)
        gaze_on_screen = abs(yaw_proxy) <= 0.34 and abs(roll_deg) <= 28.0
        return round(yaw_proxy, 3), round(roll_deg, 2), gaze_on_screen
    except Exception:
        return 0.0, 0.0, True


class FaceRecognitionEngine:
    """Thread-safe local face detector + aligner + embedding extractor."""

    def __init__(
        self,
        *,
        models_dir: Path | str | None = None,
        preferred_engine: str = "auto",
        auto_download: bool = True,
        resource_profile: str = "balanced",
    ) -> None:
        self.models_dir = Path(models_dir) if models_dir else get_models_dir()
        self.preferred_engine = (preferred_engine or "auto").strip().lower()
        self.auto_download = bool(auto_download)
        self.resource_profile = resource_profile
        self._lock = threading.Lock()
        self._detector: Any = None
        self._recognizer: Any = None
        self._detector_size: tuple[int, int] = (0, 0)
        self._active_engine_id: str = "uninitialized"
        self._last_error: str = ""
        apply_resource_caps(resource_profile)

    @property
    def engine_id(self) -> str:
        if self._active_engine_id == "uninitialized":
            self._ensure_loaded()
        return self._active_engine_id

    def get_status(self) -> dict[str, Any]:
        models = get_models_status(self.models_dir)
        return {
            "opencv_available": cv2 is not None,
            "opencv_version": getattr(cv2, "__version__", "") if cv2 is not None else "",
            "preferred_engine": self.preferred_engine,
            "active_engine": self._active_engine_id,
            "embedding_dim": 128,
            "last_error": self._last_error,
            "models": models,
        }

    def _ensure_loaded(self) -> str:
        with self._lock:
            if self._active_engine_id in ("sface_onnx_v1", "geometric_hog_v1"):
                return self._active_engine_id
            if cv2 is None:
                self._active_engine_id = "unavailable"
                self._last_error = "opencv-python is not installed."
                return self._active_engine_id

            if self.preferred_engine == "geometric_hog_v1":
                self._active_engine_id = "geometric_hog_v1"
                return self._active_engine_id

            # Try OpenCV Zoo YuNet + SFace ONNX
            try:
                if self.auto_download:
                    yunet_path = ensure_model_downloaded("yunet_detector", models_dir=self.models_dir)
                    sface_path = ensure_model_downloaded("sface_recognizer", models_dir=self.models_dir)
                else:
                    st = get_models_status(self.models_dir)["models"]
                    if not (st["yunet_detector"]["downloaded"] and st["sface_recognizer"]["downloaded"]):
                        raise FileNotFoundError("YuNet/SFace ONNX models are not downloaded locally.")
                    yunet_path = Path(st["yunet_detector"]["path"])
                    sface_path = Path(st["sface_recognizer"]["path"])

                if hasattr(cv2, "FaceDetectorYN") and hasattr(cv2, "FaceRecognizerSF"):
                    self._detector = cv2.FaceDetectorYN.create(
                        str(yunet_path),
                        "",
                        (320, 320),
                        score_threshold=0.65,
                        nms_threshold=0.3,
                        top_k=5000,
                    )
                    self._recognizer = cv2.FaceRecognizerSF.create(str(sface_path), "")
                    self._detector_size = (320, 320)
                    self._active_engine_id = "sface_onnx_v1"
                    self._last_error = ""
                    return self._active_engine_id
                raise RuntimeError("Installed OpenCV build lacks FaceDetectorYN / FaceRecognizerSF.")
            except Exception as exc:
                self._last_error = str(exc)
                self._active_engine_id = "geometric_hog_v1"
                return self._active_engine_id

    def extract_faces(
        self,
        bgr: np.ndarray,
        *,
        max_faces: int = 16,
        min_face_size_px: int = 36,
        allow_whole_image_fallback: bool = False,
    ) -> list[dict[str, Any]]:
        """Detect ALL faces in a BGR image and return embeddings, crops, landmarks, quality, and pose."""
        if cv2 is None:
            raise RuntimeError("opencv-python is required for face detection.")
        if bgr is None or bgr.size == 0:
            return []

        engine = self._ensure_loaded()
        img_h, img_w = bgr.shape[:2]

        # Downscale huge photos for fast detection, keeping scale ratio exact
        scale = 1.0
        det_img = bgr
        max_side = max(img_w, img_h)
        if max_side > 1280:
            scale = 1280.0 / float(max_side)
            det_img = cv2.resize(bgr, (int(round(img_w * scale)), int(round(img_h * scale))), interpolation=cv2.INTER_AREA)
        det_h, det_w = det_img.shape[:2]

        results: list[dict[str, Any]] = []

        if engine == "sface_onnx_v1" and self._detector is not None and self._recognizer is not None:
            with self._lock:
                if self._detector_size != (det_w, det_h):
                    self._detector.setInputSize((det_w, det_h))
                    self._detector_size = (det_w, det_h)
                _, raw_faces = self._detector.detect(det_img)

                if raw_faces is not None and len(raw_faces) > 0:
                    # Sort largest / highest-confidence faces first
                    rows = sorted(
                        raw_faces,
                        key=lambda r: float(r[2] * r[3]) * float(r[14]),
                        reverse=True,
                    )[: max(1, int(max_faces))]

                    for row in rows:
                        x, y, w, h = float(row[0]), float(row[1]), float(row[2]), float(row[3])
                        det_score = float(row[14])
                        # Scale back to original frame dimensions
                        ox = max(0, int(round(x / scale)))
                        oy = max(0, int(round(y / scale)))
                        ow = max(1, int(round(w / scale)))
                        oh = max(1, int(round(h / scale)))
                        if min(ow, oh) < min_face_size_px:
                            continue

                        # 5-point landmarks normalized to [0..1]
                        lm = {
                            "right_eye": [round(float(row[4]) / det_w, 4), round(float(row[5]) / det_h, 4)],
                            "left_eye": [round(float(row[6]) / det_w, 4), round(float(row[7]) / det_h, 4)],
                            "nose": [round(float(row[8]) / det_w, 4), round(float(row[9]) / det_h, 4)],
                            "right_mouth": [round(float(row[10]) / det_w, 4), round(float(row[11]) / det_h, 4)],
                            "left_mouth": [round(float(row[12]) / det_w, 4), round(float(row[13]) / det_h, 4)],
                        }
                        yaw_proxy, roll_deg, gaze_on_screen = _estimate_pose_from_5pt(lm)

                        aligned = self._recognizer.alignCrop(det_img, row)
                        feat = self._recognizer.feature(aligned)
                        emb = _l2_normalize(feat)

                        # Build crisp padded crop for UI gallery & SHA-256 crop hashing
                        pad_x = int(round(ow * 0.16))
                        pad_y = int(round(oh * 0.20))
                        cx0 = max(0, ox - pad_x)
                        cy0 = max(0, oy - pad_y)
                        cx1 = min(img_w, ox + ow + pad_x)
                        cy1 = min(img_h, oy + oh + pad_y)
                        crop = bgr[cy0:cy1, cx0:cx1]
                        if crop.size == 0:
                            crop = aligned
                        crop_thumb = cv2.resize(crop, (160, 160), interpolation=cv2.INTER_AREA)
                        crop_jpeg = encode_jpeg(crop_thumb, quality=88)
                        crop_sha = hashlib.sha256(crop_jpeg).hexdigest()
                        quality = compute_face_quality(aligned, yaw_proxy=yaw_proxy, roll_deg=roll_deg)

                        h_ratio = round(oh / max(1.0, float(img_h)), 4)
                        dist_est, vol_pct = estimate_distance_and_volume(h_ratio)

                        results.append(
                            {
                                "engine_id": "sface_onnx_v1",
                                "embedding": emb,
                                "embedding_dim": int(emb.shape[0]),
                                "bbox_px": [ox, oy, ow, oh],
                                "bbox_norm": [
                                    round(ox / max(1.0, float(img_w)), 4),
                                    round(oy / max(1.0, float(img_h)), 4),
                                    round(ow / max(1.0, float(img_w)), 4),
                                    h_ratio,
                                ],
                                "face_height_ratio": h_ratio,
                                "detection_score": round(clamp(det_score, 0.0, 1.0), 4),
                                "landmarks_5pt": lm,
                                "quality_score": quality,
                                "pose": {"yaw_proxy": yaw_proxy, "roll_deg": roll_deg},
                                "gaze_on_screen": gaze_on_screen,
                                "distance_estimate": dist_est,
                                "suggested_volume_pct": vol_pct,
                                "crop_jpeg": crop_jpeg,
                                "crop_sha256": crop_sha,
                            }
                        )
            return results

        # Fallback geometric_hog_v1 path (Haar cascade if faces found, or whole-image fallback for cropped portraits/tests)
        boxes: list[tuple[int, int, int, int]] = []
        try:
            cascade_path = str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml")
            cascade = cv2.CascadeClassifier(cascade_path)
            if not cascade.empty():
                gray = cv2.cvtColor(det_img, cv2.COLOR_BGR2GRAY)
                found = cascade.detectMultiScale(gray, scaleFactor=1.12, minNeighbors=4, minSize=(min_face_size_px, min_face_size_px))
                for fx, fy, fw, fh in found[: max(1, int(max_faces))]:
                    boxes.append((int(fx / scale), int(fy / scale), int(fw / scale), int(fh / scale)))
        except Exception:
            pass

        if not boxes and allow_whole_image_fallback and min(img_w, img_h) >= min_face_size_px:
            margin_x = int(img_w * 0.08)
            margin_y = int(img_h * 0.08)
            boxes.append((margin_x, margin_y, max(1, img_w - 2 * margin_x), max(1, img_h - 2 * margin_y)))

        for ox, oy, ow, oh in boxes:
            crop = bgr[max(0, oy) : min(img_h, oy + oh), max(0, ox) : min(img_w, ox + ow)]
            if crop.size == 0:
                continue
            emb = compute_geometric_embedding(crop)
            crop_thumb = cv2.resize(crop, (160, 160), interpolation=cv2.INTER_AREA)
            crop_jpeg = encode_jpeg(crop_thumb, quality=88)
            crop_sha = hashlib.sha256(crop_jpeg).hexdigest()
            quality = compute_face_quality(crop)
            h_ratio = round(oh / max(1.0, float(img_h)), 4)
            dist_est, vol_pct = estimate_distance_and_volume(h_ratio)
            results.append(
                {
                    "engine_id": "geometric_hog_v1",
                    "embedding": emb,
                    "embedding_dim": int(emb.shape[0]),
                    "bbox_px": [ox, oy, ow, oh],
                    "bbox_norm": [
                        round(ox / max(1.0, float(img_w)), 4),
                        round(oy / max(1.0, float(img_h)), 4),
                        round(ow / max(1.0, float(img_w)), 4),
                        h_ratio,
                    ],
                    "face_height_ratio": h_ratio,
                    "detection_score": 0.85,
                    "landmarks_5pt": {},
                    "quality_score": quality,
                    "pose": {"yaw_proxy": 0.0, "roll_deg": 0.0},
                    "gaze_on_screen": True,
                    "distance_estimate": dist_est,
                    "suggested_volume_pct": vol_pct,
                    "crop_jpeg": crop_jpeg,
                    "crop_sha256": crop_sha,
                }
            )
        return results


def render_preview_frame(
    bgr: np.ndarray,
    envelopes: list[dict[str, Any]],
    *,
    preview_mode: str = "overlay",
) -> bytes:
    """Render live Studio webcam preview JPEG in `overlay`, `landmarks_only`, `privacy_blur`, or `raw` mode."""
    if cv2 is None:
        return b""
    mode = (preview_mode or "overlay").strip().lower()
    h, w = bgr.shape[:2]

    if mode == "raw":
        return encode_jpeg(bgr, quality=80)

    if mode == "landmarks_only":
        canvas = np.full((h, w, 3), (28, 16, 8), dtype=np.uint8)  # Deep midnight-navy #08101c (BGR)
    else:
        canvas = bgr.copy()

    for env in envelopes:
        sig = env.get("modality_signals") or {}
        bbox = sig.get("bbox_px") or []
        if len(bbox) != 4:
            continue
        x, y, bw, bh = [int(v) for v in bbox]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(w, x + bw), min(h, y + bh)

        if mode == "privacy_blur" and x1 > x0 and y1 > y0:
            roi = canvas[y0:y1, x0:x1]
            k = max(25, (min(bw, bh) // 3) | 1)
            canvas[y0:y1, x0:x1] = cv2.GaussianBlur(roi, (k, k), 0)

        matched = env.get("decision") == "matched"
        # Roshi Gold (#d4a853 -> BGR 83,168,212) for matched, Sky Cyan (#38bdf8 -> BGR 248,189,56) for unknown
        color = (83, 168, 212) if matched else (248, 189, 56)

        # Draw crisp viewfinder corner brackets
        clen = max(12, min(bw, bh) // 5)
        thick = 2
        cv2.line(canvas, (x0, y0), (x0 + clen, y0), color, thick)
        cv2.line(canvas, (x0, y0), (x0, y0 + clen), color, thick)
        cv2.line(canvas, (x1, y0), (x1 - clen, y0), color, thick)
        cv2.line(canvas, (x1, y0), (x1, y0 + clen), color, thick)
        cv2.line(canvas, (x0, y1), (x0 + clen, y1), color, thick)
        cv2.line(canvas, (x0, y1), (x0, y1 - clen), color, thick)
        cv2.line(canvas, (x1, y1), (x1 - clen, y1), color, thick)
        cv2.line(canvas, (x1, y1), (x1, y1 - clen), color, thick)

        # 5-point landmarks constellation
        lm = sig.get("landmarks_5pt") or {}
        pts: list[tuple[int, int]] = []
        for k_name in ("right_eye", "left_eye", "nose", "right_mouth", "left_mouth"):
            pt = lm.get(k_name)
            if isinstance(pt, (list, tuple)) and len(pt) == 2:
                px, py = int(float(pt[0]) * w), int(float(pt[1]) * h)
                pts.append((px, py))
                cv2.circle(canvas, (px, py), 3, (248, 189, 56), -1)
        if mode == "landmarks_only" and len(pts) == 5:
            cv2.line(canvas, pts[0], pts[1], (83, 168, 212), 1)
            cv2.line(canvas, pts[0], pts[2], (248, 189, 56), 1)
            cv2.line(canvas, pts[1], pts[2], (248, 189, 56), 1)
            cv2.line(canvas, pts[2], pts[3], (83, 168, 212), 1)
            cv2.line(canvas, pts[2], pts[4], (83, 168, 212), 1)
            cv2.line(canvas, pts[3], pts[4], (248, 189, 56), 1)

        # Identity pill label
        if matched:
            conf_pct = int(round(float(env.get("confidence") or 0.0) * 100))
            label = f"{env.get('display_name', 'Person')} ({conf_pct}%)"
        elif env.get("decision") == "ambiguous":
            label = "Ambiguous Match"
        else:
            label = "Unknown Face"

        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.56, 1)
        ty0 = max(4, y0 - th - 12)
        cv2.rectangle(canvas, (x0, ty0), (min(w - 2, x0 + tw + 14), ty0 + th + 10), (20, 14, 8), -1)
        cv2.rectangle(canvas, (x0, ty0), (min(w - 2, x0 + tw + 14), ty0 + th + 10), color, 1)
        cv2.putText(canvas, label, (x0 + 7, ty0 + th + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.56, color, 1, cv2.LINE_AA)

    return encode_jpeg(canvas, quality=80)


def list_cameras(max_index: int = 5) -> list[dict[str, Any]]:
    """Probe available local camera indices safely."""
    if cv2 is None:
        return []
    found: list[dict[str, Any]] = []
    backend = cv2.CAP_DSHOW if hasattr(cv2, "CAP_DSHOW") and (os.name == "nt") else cv2.CAP_ANY
    for idx in range(max_index):
        cap = cv2.VideoCapture(idx, backend)
        try:
            if cap.isOpened():
                w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                found.append({"index": idx, "width": w, "height": h, "label": f"Camera {idx} ({w}x{h})"})
        finally:
            cap.release()
    return found


import os


class LiveFaceMonitor:
    """Continuous on-demand webcam monitor maintaining live multi-person presence & MJPEG stream."""

    def __init__(
        self,
        *,
        engine: FaceRecognitionEngine,
        identify_frame_fn: Callable[[np.ndarray, str], dict[str, Any]],
        on_presence_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.engine = engine
        self.identify_frame_fn = identify_frame_fn
        self.on_presence_event = on_presence_event
        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._cap: Any = None
        self._running = False
        self._camera_index = 0
        self._preview_mode = "overlay"
        self._fps = 6.0
        self._last_frame_bgr: np.ndarray | None = None
        self._last_jpeg: bytes = b""
        self._last_envelopes: list[dict[str, Any]] = []
        self._last_presence: dict[str, Any] = build_presence_payload(
            faces=[],
            camera_active=False,
            engine_id=engine.engine_id,
        )
        self._last_error: str = ""
        self._last_recognized_set: set[str] = set()

    @property
    def is_running(self) -> bool:
        return bool(self._running and self._thread and self._thread.is_alive())

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.is_running,
                "camera_index": self._camera_index,
                "preview_mode": self._preview_mode,
                "fps": self._fps,
                "last_error": self._last_error,
                "presence": dict(self._last_presence),
            }

    def set_config(self, *, preview_mode: str | None = None, fps: float | None = None, camera_index: int | None = None) -> dict[str, Any]:
        with self._lock:
            if preview_mode in ("overlay", "landmarks_only", "privacy_blur", "raw"):
                self._preview_mode = preview_mode
            if fps is not None:
                self._fps = clamp(float(fps), 0.5, 20.0)
            if camera_index is not None:
                self._camera_index = max(0, int(camera_index))
        return self.get_status()

    def start(self, *, camera_index: int | None = None, preview_mode: str | None = None, fps: float | None = None) -> dict[str, Any]:
        if cv2 is None:
            return {"status": "error", "error": "opencv-python is not available."}
        self.set_config(preview_mode=preview_mode, fps=fps, camera_index=camera_index)
        if self.is_running:
            return {"status": "already_running", **self.get_status()}
        self._stop_evt.clear()
        self._running = True
        self._last_error = ""
        self._thread = threading.Thread(target=self._loop, name="roshi-face-id-cam", daemon=True)
        self._thread.start()
        # Wait briefly for camera open
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and self._running:
            with self._lock:
                if self._last_frame_bgr is not None or self._last_error:
                    break
            time.sleep(0.05)
        return {"status": "started" if not self._last_error else "error", **self.get_status()}

    def stop(self) -> dict[str, Any]:
        self._stop_evt.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=2.5)
        self._running = False
        with self._lock:
            self._last_presence = build_presence_payload(
                faces=[],
                camera_active=False,
                engine_id=self.engine.engine_id,
                camera_index=self._camera_index,
                preview_mode=self._preview_mode,
            )
        return {"status": "stopped", **self.get_status()}

    def grab_single_frame(self, *, camera_index: int | None = None) -> np.ndarray:
        """Grab one fresh BGR frame (reuses running live camera if active, else opens briefly)."""
        with self._lock:
            if self.is_running and self._last_frame_bgr is not None:
                return self._last_frame_bgr.copy()
        if cv2 is None:
            raise RuntimeError("opencv-python is required for webcam capture.")
        idx = self._camera_index if camera_index is None else int(camera_index)
        backend = cv2.CAP_DSHOW if hasattr(cv2, "CAP_DSHOW") and (os.name == "nt") else cv2.CAP_ANY
        cap = cv2.VideoCapture(idx, backend)
        try:
            if not cap.isOpened():
                raise RuntimeError(f"Could not open webcam at index {idx}.")
            # Warm up 3 frames for auto-exposure
            frame = None
            for _ in range(4):
                ok, frm = cap.read()
                if ok and frm is not None:
                    frame = frm
                time.sleep(0.04)
            if frame is None:
                raise RuntimeError(f"Webcam {idx} returned no frame.")
            return frame
        finally:
            cap.release()

    def capture_burst(self, *, count: int = 5, interval_sec: float = 0.35, camera_index: int | None = None) -> list[np.ndarray]:
        """Capture multiple webcam frames spaced across `interval_sec` for multi-angle enrollment."""
        n = max(1, min(15, int(count)))
        frames: list[np.ndarray] = []
        if self.is_running:
            for i in range(n):
                with self._lock:
                    if self._last_frame_bgr is not None:
                        frames.append(self._last_frame_bgr.copy())
                if i + 1 < n:
                    time.sleep(max(0.08, float(interval_sec)))
            if frames:
                return frames

        if cv2 is None:
            raise RuntimeError("opencv-python is required for webcam capture.")
        idx = self._camera_index if camera_index is None else int(camera_index)
        backend = cv2.CAP_DSHOW if hasattr(cv2, "CAP_DSHOW") and (os.name == "nt") else cv2.CAP_ANY
        cap = cv2.VideoCapture(idx, backend)
        try:
            if not cap.isOpened():
                raise RuntimeError(f"Could not open webcam at index {idx}.")
            for _ in range(3):
                cap.read()
                time.sleep(0.04)
            for i in range(n):
                ok, frm = cap.read()
                if ok and frm is not None:
                    frames.append(frm)
                if i + 1 < n:
                    time.sleep(max(0.08, float(interval_sec)))
            return frames
        finally:
            cap.release()

    def get_latest_presence(self, *, probe_if_stopped: bool = False) -> dict[str, Any]:
        with self._lock:
            if self.is_running:
                return dict(self._last_presence)
        if probe_if_stopped:
            try:
                frame = self.grab_single_frame()
                res = self.identify_frame_fn(frame, "presence_probe")
                pres = build_presence_payload(
                    faces=res.get("faces") or [],
                    camera_active=False,
                    engine_id=res.get("engine_id") or self.engine.engine_id,
                    camera_index=self._camera_index,
                    preview_mode=self._preview_mode,
                )
                with self._lock:
                    self._last_presence = pres
                return dict(pres)
            except Exception as exc:
                return {
                    **build_presence_payload(faces=[], camera_active=False, engine_id=self.engine.engine_id),
                    "probe_error": str(exc),
                }
        with self._lock:
            return dict(self._last_presence)

    def get_latest_jpeg(self) -> bytes:
        with self._lock:
            return self._last_jpeg

    def _loop(self) -> None:
        idx = self._camera_index
        backend = cv2.CAP_DSHOW if hasattr(cv2, "CAP_DSHOW") and (os.name == "nt") else cv2.CAP_ANY
        cap = cv2.VideoCapture(idx, backend)
        if not cap.isOpened():
            with self._lock:
                self._last_error = f"Unable to open webcam index {idx} (check OS camera permissions or index)."
                self._running = False
            return
        self._cap = cap
        try:
            while not self._stop_evt.is_set():
                t0 = time.monotonic()
                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.08)
                    continue
                try:
                    res = self.identify_frame_fn(frame, "live_webcam")
                    envelopes = res.get("faces") or []
                    with self._lock:
                        pmode = self._preview_mode
                        fps = self._fps
                    jpeg = render_preview_frame(frame, envelopes, preview_mode=pmode)
                    pres = build_presence_payload(
                        faces=envelopes,
                        camera_active=True,
                        engine_id=res.get("engine_id") or self.engine.engine_id,
                        camera_index=idx,
                        preview_mode=pmode,
                    )
                    cur_ids = {p["person_id"] for p in pres.get("recognized_people") or []}
                    changed = cur_ids != self._last_recognized_set
                    self._last_recognized_set = cur_ids
                    with self._lock:
                        self._last_frame_bgr = frame
                        self._last_jpeg = jpeg
                        self._last_envelopes = envelopes
                        self._last_presence = pres
                        self._last_error = ""
                    if changed and self.on_presence_event is not None:
                        try:
                            self.on_presence_event(pres)
                        except Exception:
                            pass
                except Exception as exc:
                    with self._lock:
                        self._last_error = str(exc)
                period = 1.0 / max(0.5, float(self._fps))
                elapsed = time.monotonic() - t0
                if elapsed < period:
                    self._stop_evt.wait(period - elapsed)
        finally:
            try:
                cap.release()
            except Exception:
                pass
            self._cap = None
            self._running = False
