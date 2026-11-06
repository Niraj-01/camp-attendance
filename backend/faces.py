"""InsightFace buffalo_l wrapper: detect faces, return normalised embeddings."""
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from .config import MIN_FACE_PX, MODEL_ROOT


@dataclass
class DetectedFace:
    bbox: np.ndarray          # x1, y1, x2, y2
    embedding: np.ndarray     # 512-d, L2-normalised
    det_score: float
    ied: float                # inter-eye distance in px

    @property
    def width(self) -> float:
        return float(self.bbox[2] - self.bbox[0])


@lru_cache(maxsize=1)
def _app():
    from insightface.app import FaceAnalysis
    app = FaceAnalysis(name="buffalo_l", root=MODEL_ROOT, providers=["CPUExecutionProvider"],
                       allowed_modules=["detection", "recognition"])
    app.prepare(ctx_id=-1, det_size=(640, 640))
    return app


def load_image(path_or_bytes) -> np.ndarray | None:
    if isinstance(path_or_bytes, (bytes, bytearray)):
        buf = np.frombuffer(path_or_bytes, np.uint8)
    else:
        buf = np.fromfile(str(path_or_bytes), np.uint8)   # works with non-ASCII Windows paths
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def shrink(img: np.ndarray, max_side: int = 1600) -> np.ndarray:
    """Phone photos are 12 MP+; the detector works at 640 anyway, so downscale first."""
    h, w = img.shape[:2]
    scale = max_side / max(h, w)
    if scale >= 1:
        return img
    return cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)


def detect(img: np.ndarray) -> list[DetectedFace]:
    raw, pad = _app().get(img), 0
    if not raw:
        # The detector misses faces that fill the whole frame (tight passport crops),
        # so retry with a white border and shift the boxes back afterwards.
        pad = max(img.shape[:2]) // 2
        raw = _app().get(cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_CONSTANT,
                                            value=(255, 255, 255)))
    faces = []
    for f in raw:
        emb = f.embedding / np.linalg.norm(f.embedding)
        ied = float(np.linalg.norm(f.kps[0] - f.kps[1]))
        bbox = (f.bbox - pad).astype(int)
        face = DetectedFace(bbox, emb.astype(np.float32), float(f.det_score), ied)
        if face.width >= min(MIN_FACE_PX, img.shape[1] // 2):
            faces.append(face)
    return sorted(faces, key=lambda f: f.width, reverse=True)


def crop(img: np.ndarray, bbox, pad: float = 0.35) -> np.ndarray:
    x1, y1, x2, y2 = bbox
    pw, ph = (x2 - x1) * pad, (y2 - y1) * pad
    h, w = img.shape[:2]
    x1, y1 = max(0, int(x1 - pw)), max(0, int(y1 - ph))
    x2, y2 = min(w, int(x2 + pw)), min(h, int(y2 + ph))
    return img[y1:y2, x1:x2]


def save_jpg(img: np.ndarray, path) -> None:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if ok:
        buf.tofile(str(path))
