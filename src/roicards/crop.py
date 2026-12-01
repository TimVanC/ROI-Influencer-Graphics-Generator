"""Headshot loading and face-aware cropping.

Detection: MediaPipe BlazeFace (models/blaze_face_short_range.tflite), with
OpenCV's Haar cascade as a fallback. Crops are cached in .cache/crops/ keyed
by the file's content hash plus the crop settings, so re-renders are instant.
"""

import hashlib
import io
import logging
import os

os.environ.setdefault("GLOG_minloglevel", "2")  # quiet MediaPipe/LiteRT startup chatter
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageCms, ImageOps
from pillow_heif import register_heif_opener

from .config import Crop

register_heif_opener()
log = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".tif", ".tiff", ".avif"}
SRGB = ImageCms.createProfile("sRGB")
MODEL_PATH = Path(__file__).resolve().parents[2] / "models" / "blaze_face_short_range.tflite"


def _is_image(path: Path) -> bool:
    """Files with a known extension pass; a file with no extension (an emailed
    'James E. Hanson') is sniffed."""
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        return True
    if path.suffix or path.name.startswith("."):
        return False
    try:
        with Image.open(path):
            return True
    except Exception:
        return False


def list_headshots(folder: Path) -> list[Path]:
    """Every image under folder, subfolders included, sorted."""
    if not folder.exists():
        return []
    return sorted(p for p in folder.rglob("*") if p.is_file() and _is_image(p))


def load_image(path: Path) -> Image.Image:
    """Open a headshot, apply EXIF orientation, return sRGB.

    Print-ready files (often CMYK TIFFs) are converted through their
    embedded ICC profile; a plain convert("RGB") gets the colors wrong.
    """
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        icc = im.info.get("icc_profile")
        if icc and im.mode in ("CMYK", "RGB"):
            try:
                src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                return ImageCms.profileToProfile(im, src, SRGB, outputMode="RGB")
            except ImageCms.PyCMSError as e:
                log.warning("%s: bad ICC profile (%s), converting without it", path.name, e)
        return im.convert("RGB")


# --- Face detection ---------------------------------------------------------

Box = tuple[int, int, int, int]  # x, y, w, h

_detector = None


def _mediapipe_detector():
    global _detector
    if _detector is None:
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        if not MODEL_PATH.exists():
            raise FileNotFoundError(f"Face model missing: {MODEL_PATH}")
        opts = vision.FaceDetectorOptions(
            base_options=BaseOptions(model_asset_path=str(MODEL_PATH)), min_detection_confidence=0.5
        )
        _detector = (mp, vision.FaceDetector.create_from_options(opts))
    return _detector


def detect_faces(image: Image.Image) -> tuple[list[Box], str]:
    """All faces found, largest first, plus which detector found them."""
    try:
        mp, det = _mediapipe_detector()
        result = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.asarray(image)))
        boxes = [
            (d.bounding_box.origin_x, d.bounding_box.origin_y, d.bounding_box.width, d.bounding_box.height)
            for d in result.detections
        ]
        if boxes:
            return sorted(boxes, key=lambda b: -b[2] * b[3]), "mediapipe"
    except Exception as e:  # mediapipe missing, broken install, model missing
        log.debug("MediaPipe detection failed (%s); trying OpenCV", e)

    gray = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    found = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(40, 40))
    boxes = [tuple(int(v) for v in b) for b in found]
    return sorted(boxes, key=lambda b: -b[2] * b[3]), "opencv"


# --- Crop geometry ----------------------------------------------------------

@dataclass
class CropResult:
    image: Image.Image            # exactly the requested size
    flags: list[str] = field(default_factory=list)
    face: Box | None = None       # in source pixels
    crop_box: Box | None = None   # in source pixels
    source_size: tuple[int, int] = (0, 0)  # crop size in source pixels, for the low_res check
    detector: str = ""


def crop_box_for_face(image_size: tuple[int, int], face: Box, aspect: float, settings: Crop) -> Box:
    """Crop rectangle (x, y, w, h) so the face is face_height_ratio of the crop
    height and its center sits face_center_y down from the top (FR-2.3).
    Clamped to the image; if the crop doesn't fit, it's shrunk instead of
    letting the face slide out of position.
    """
    W, H = image_size
    fx, fy, fw, fh = face
    cx, cy = fx + fw / 2, fy + fh / 2

    ch = fh / settings.face_height_ratio
    cw = ch * aspect
    if cw > W or ch > H:  # too big for the image: shrink, keep aspect
        k = min(W / cw, H / ch)
        cw, ch = cw * k, ch * k

    x = cx - cw / 2
    y = cy - settings.face_center_y * ch
    x = min(max(x, 0), W - cw)
    y = min(max(y, 0), H - ch)
    return round(x), round(y), round(cw), round(ch)


def fallback_box(image_size: tuple[int, int], aspect: float) -> Box:
    """No face: largest crop that fits, biased to the upper third (FR-2.4)."""
    W, H = image_size
    if W / H > aspect:
        cw, ch = H * aspect, H
    else:
        cw, ch = W, W / aspect
    x = (W - cw) / 2
    y = (H - ch) * 0.2
    return round(x), round(y), round(cw), round(ch)


def crop_headshot(image: Image.Image, size: tuple[int, int], settings: Crop) -> CropResult:
    """Crop `image` for a frame of `size` pixels (at render scale)."""
    aspect = size[0] / size[1]
    faces, detector = detect_faces(image)
    result = CropResult(image=image, detector=detector)

    if faces:
        result.face = faces[0]
        box = crop_box_for_face(image.size, faces[0], aspect, settings)
        if len(faces) > 1:
            result.flags.append("multi_face")
        fx, fy, fw, fh = faces[0]
        bx, by, bw, bh = box
        if fx < bx or fy < by or fx + fw > bx + bw or fy + fh > by + bh:
            result.flags.append("face_cut")
    else:
        box = fallback_box(image.size, aspect)
        result.flags.append("crop_fallback")

    x, y, w, h = box
    result.crop_box = box
    result.source_size = (w, h)
    result.image = image.crop((x, y, x + w, y + h)).resize(size, Image.Resampling.LANCZOS)
    return result


# --- Cache ------------------------------------------------------------------

def file_hash(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def cached_crop(path: Path, size: tuple[int, int], settings: Crop, cache_dir: Path) -> CropResult:
    """crop_headshot with a disk cache (FR-2.6). Flags are stored alongside."""
    key = f"{file_hash(path)}-{size[0]}x{size[1]}-{settings.face_height_ratio}-{settings.face_center_y}-v2"
    png = cache_dir / f"{key}.png"
    meta = cache_dir / f"{key}.txt"
    if png.exists() and meta.exists():
        lines = meta.read_text().splitlines() + ["", ""]
        w, h = (int(v) for v in lines[0].split())
        flags = [f for f in lines[1].split() if f]
        return CropResult(image=Image.open(png).convert("RGB"), flags=flags, source_size=(w, h), detector="cache")

    result = crop_headshot(load_image(path), size, settings)
    cache_dir.mkdir(parents=True, exist_ok=True)
    result.image.save(png)
    meta.write_text(f"{result.source_size[0]} {result.source_size[1]}\n{' '.join(result.flags)}\n")
    return result


def low_res(result: CropResult, export_size: tuple[int, int]) -> bool:
    """FR-2.5: the source crop is smaller than the frame on the exported card."""
    w, h = result.source_size
    return w < export_size[0] or h < export_size[1]
