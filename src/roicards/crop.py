"""Headshot loading and cropping.

Milestone 1 uses a plain center crop biased toward the top of the photo.
Face-aware cropping (MediaPipe + OpenCV fallback) and the crop cache
arrive in milestone 3.
"""

import io
from pathlib import Path

from PIL import Image, ImageCms, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".tif", ".tiff"}
SRGB = ImageCms.createProfile("sRGB")


def load_image(path: Path) -> Image.Image:
    """Open a headshot, apply EXIF orientation, return sRGB.

    Print-ready files (often CMYK TIFFs) are converted through their
    embedded ICC profile; a plain convert("RGB") gets the colors wrong.
    """
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        icc = im.info.get("icc_profile")
        if icc and im.mode in ("CMYK", "RGB"):
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            return ImageCms.profileToProfile(im, src, SRGB, outputMode="RGB")
        return im.convert("RGB")


def center_crop(photo: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Fill `size` exactly, cropping the overflow. Keeps more of the top,
    where faces usually are."""
    return ImageOps.fit(photo, size, Image.Resampling.LANCZOS, centering=(0.5, 0.3))
