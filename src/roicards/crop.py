"""Headshot loading and cropping.

Milestone 1 uses a plain center crop biased toward the top of the photo.
Face-aware cropping (MediaPipe + OpenCV fallback) and the crop cache
arrive in milestone 3.
"""

from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic"}


def load_image(path: Path) -> Image.Image:
    """Open a headshot, apply EXIF orientation, return RGB."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        return im.convert("RGB")


def center_crop(photo: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Fill `size` exactly, cropping the overflow. Keeps more of the top,
    where faces usually are."""
    return ImageOps.fit(photo, size, Image.Resampling.LANCZOS, centering=(0.5, 0.3))
