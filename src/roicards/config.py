"""Pydantic models for a list's config.yaml."""

from pathlib import Path

import yaml
from pydantic import BaseModel


class Canvas(BaseModel):
    width: int
    height: int
    scale: int = 2  # render scale


class Border(BaseModel):
    width: float = 2
    color: str = "#7897AA"


class Shadow(BaseModel):
    offset_x: float = 0
    offset_y: float = 8
    blur: float = 12
    opacity: float = 0.25
    color: str = "#000000"


class PhotoFrame(BaseModel):
    x: float
    y: float
    w: float
    h: float
    radius: float = 14
    border: Border | None = None
    shadow: Shadow | None = None


class TextLine(BaseModel):
    font: Path
    size: float
    min_size: float
    color: str
    y: float  # baseline, 1x units


class TextBlock(BaseModel):
    anchor_right_x: float
    max_width: float
    name: TextLine
    position: TextLine
    company: TextLine


class Crop(BaseModel):
    face_height_ratio: float = 0.42
    face_center_y: float = 0.38


class Output(BaseModel):
    format: str = "png"
    dir: Path = Path("output")
    scale: int = 1  # export scale


class ListConfig(BaseModel):
    list_name: str
    image_label: str
    canvas: Canvas
    background: Path
    photo_frame: PhotoFrame
    text: TextBlock
    crop: Crop = Crop()
    output: Output = Output()
    list_dir: Path = Path(".")


def _resolve(list_dir: Path, path: Path) -> Path:
    """Find a relative path in the list folder or any folder above it.

    This lets config.yaml say `fonts/Montserrat-Bold.ttf` and pick up the
    repo-level fonts/ folder, while a list can still ship its own fonts/.
    """
    if path.is_absolute():
        return path
    for base in [list_dir, *list_dir.parents]:
        if (base / path).exists():
            return base / path
    return list_dir / path  # missing; the caller reports it


def load_config(list_dir: Path) -> ListConfig:
    list_dir = list_dir.resolve()
    config_path = list_dir / "config.yaml"
    if not config_path.exists():
        raise FileNotFoundError(f"No config.yaml in {list_dir}")
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    cfg = ListConfig(**raw, list_dir=list_dir)

    cfg.background = _resolve(list_dir, cfg.background)
    for line in (cfg.text.name, cfg.text.position, cfg.text.company):
        line.font = _resolve(list_dir, line.font)
    if not cfg.output.dir.is_absolute():
        cfg.output.dir = list_dir / cfg.output.dir
    return cfg
