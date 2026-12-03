"""Card rendering with Pillow.

Layer order (FR-3.2): background -> frame shadow -> photo masked to a rounded
rectangle -> frame border -> text. Everything is drawn at `canvas.scale`
(default 2x) and downsampled to `output.scale` with LANCZOS on export.
"""

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from .config import ListConfig, TextLine
from .data import Person

log = logging.getLogger(__name__)

SUPERSAMPLE = 4  # rounded corners are drawn this much larger, then shrunk, for smooth edges
FILENAME_REMOVE = set('\\/:*?"<>|&.')  # Windows-illegal, plus '&' and '.' (see output_filename)


# --- Output filename (contract with the WordPress importer plugin) ---------

def strip_accents(text: str) -> str:
    """Peña -> Pena. Used for filenames only; the card keeps accents."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def output_filename(person: Person, image_label: str) -> str:
    """Filename the importer plugin looks for (FR-3.5).

    Starts from the plugin's own construction:
        $raw = $lastname . ', ' . $firstname . ' - ' . $image_label;
        if ('' !== trim($imagefilename)) $raw = trim($imagefilename);
    The plugin then matches with sanitize_title($raw) as a case-insensitive
    substring of the uploaded file's name, so we only drop what would break
    that match or can't be saved on Windows:
      - accents are stripped (sanitize_title strips them too)
      - ':' '&' and other Windows-illegal characters are removed
      - '.' is removed, except between two letters/digits where it becomes
        '-': sanitize_title turns every '.' into '-', but WordPress keeps dots
        in uploaded filenames, so "A.G." has to be saved as "A-G" to match
        the slug "a-g" (verified against the plugin on a local WordPress)
    Apostrophes and commas stay as typed.
    """
    raw = person.image_file_name.strip() or f"{person.last_name}, {person.first_name} - {image_label}"
    stem = raw[:-4] if raw.lower().endswith(".png") else raw
    clean = strip_accents(stem)
    clean = re.sub(r"(?<=[A-Za-z0-9])\.(?=[A-Za-z0-9])", "-", clean)
    clean = "".join(ch for ch in clean if ch not in FILENAME_REMOVE)
    clean = re.sub(r"\s+", " ", clean).strip()
    if clean != stem:
        log.debug("Filename adjusted: %r -> %r", stem, clean)
    return clean + ".png"


def wp_slug(text: str) -> str:
    """Approximation of WordPress sanitize_title(), which the importer uses to match files."""
    s = strip_accents(text).lower().replace(".", "-")
    s = re.sub(r"[^a-z0-9 _-]", "", s)
    s = re.sub(r"\s+", "-", s)
    return re.sub(r"-+", "-", s).strip("-")


def find_slug_collisions(filenames: list[str]) -> list[tuple[str, str]]:
    """Pairs (a, b) where a's slug is inside b's slug, e.g. "smith-john" in
    "goldsmith-john". The importer could attach a's card to b's post."""
    slugs = {name: wp_slug(name.removesuffix(".png")) for name in filenames}
    return [
        (a, b)
        for a, sa in slugs.items()
        for b, sb in slugs.items()
        if a != b and sa in sb
    ]


# --- Rendering --------------------------------------------------------------

@dataclass
class TextBox:
    label: str
    text: str
    size: float           # font size used, 1x units
    bbox: tuple           # (left, top, right, bottom), 1x units
    baseline: float       # 1x units


@dataclass
class RenderResult:
    image: Image.Image                   # at export scale
    text_boxes: list[TextBox] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


@lru_cache(maxsize=64)
def _font(path: Path, size: float) -> ImageFont.FreeTypeFont:
    if not path.exists():
        raise FileNotFoundError(f"Font not found: {path}. Put the .ttf/.otf files in fonts/.")
    return ImageFont.truetype(str(path), size)


def _rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


@lru_cache(maxsize=8)
def _rounded_mask(size: tuple[int, int], radius: float) -> Image.Image:
    """Anti-aliased rounded-rectangle mask."""
    w, h = size
    big = Image.new("L", (w * SUPERSAMPLE, h * SUPERSAMPLE), 0)
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, w * SUPERSAMPLE - 1, h * SUPERSAMPLE - 1), radius=radius * SUPERSAMPLE, fill=255
    )
    return big.resize(size, Image.Resampling.LANCZOS)


@lru_cache(maxsize=8)
def _rounded_border(size: tuple[int, int], radius: float, width: float, color: str) -> Image.Image:
    """Anti-aliased rounded-rectangle outline, drawn inside the box (like Canva's stroke)."""
    w, h = size
    big = Image.new("RGBA", (w * SUPERSAMPLE, h * SUPERSAMPLE), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, w * SUPERSAMPLE - 1, h * SUPERSAMPLE - 1),
        radius=radius * SUPERSAMPLE,
        outline=_rgba(color),
        width=max(1, round(width * SUPERSAMPLE)),
    )
    return big.resize(size, Image.Resampling.LANCZOS)


@lru_cache(maxsize=8)
def _shadow_layer(size, box, radius, ox, oy, blur, opacity, color) -> Image.Image:
    x0, y0, x1, y1 = box
    shape = Image.new("L", size, 0)
    ImageDraw.Draw(shape).rounded_rectangle((x0 + ox, y0 + oy, x1 + ox - 1, y1 + oy - 1), radius=radius, fill=255)
    alpha = shape.filter(ImageFilter.GaussianBlur(blur)).point(lambda v: round(v * opacity))
    layer = Image.new("RGBA", size, _rgba(color))
    layer.putalpha(alpha)
    return layer


_backgrounds: dict[tuple, Image.Image] = {}


def _load_background(cfg: ListConfig, size: tuple[int, int]) -> Image.Image:
    """Loaded (and resized) once per run, then copied per card."""
    key = (cfg.background, size)
    if key not in _backgrounds:
        _backgrounds[key] = _read_background(cfg, size)
    return _backgrounds[key].copy()


def _read_background(cfg: ListConfig, size: tuple[int, int]) -> Image.Image:
    if not cfg.background.exists():
        raise FileNotFoundError(f"Background not found: {cfg.background}")
    bg = Image.open(cfg.background).convert("RGBA")
    if bg.size != size:
        expected_ratio = cfg.canvas.width / cfg.canvas.height
        if abs(bg.width / bg.height - expected_ratio) > 0.01:
            raise ValueError(
                f"background.png is {bg.width}x{bg.height}, which isn't the "
                f"{cfg.canvas.width}x{cfg.canvas.height} card shape."
            )
        if bg.width < size[0]:
            log.warning(
                "background.png is %dx%d, smaller than the %dx%d render size. "
                "Export it from Canva at %dx for crisp output.",
                bg.width, bg.height, size[0], size[1], cfg.canvas.scale,
            )
        bg = bg.resize(size, Image.Resampling.LANCZOS)
    return bg


LINE_HEIGHT = 1.25  # of font size, for wrapped second lines


@dataclass
class FittedLine:
    label: str
    lines: list[str]
    size: float
    overflow: bool


def _width(text: str, font_path: Path, size: float, scale: int) -> float:
    return _font(font_path, size * scale).getlength(text) / scale


def _best_split(text: str, font_path: Path, size: float, scale: int) -> list[str]:
    """Split at the word break that makes the wider half as narrow as possible."""
    words = text.split()
    if len(words) < 2:
        return [text]
    options = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    a, b = min(options, key=lambda ab: max(_width(ab[0], font_path, size, scale), _width(ab[1], font_path, size, scale)))
    return [a, b]


def fit_line(label: str, text: str, line: TextLine, max_width: float, scale: int) -> FittedLine:
    """Text fitting rules (PRD card layout spec), in order:
    1. configured size, one line;  2. shrink 1 pt at a time to min_size;
    3. still too wide: wrap onto two lines at min_size;  4. still too wide: flag text_overflow.
    Raise min_size in config.yaml to make long lines wrap sooner instead of shrinking."""
    size = line.size
    while size >= line.min_size:
        if _width(text, line.font, size, scale) <= max_width:
            return FittedLine(label, [text], size, False)
        size -= 1
    size = line.min_size
    parts = _best_split(text, line.font, size, scale)
    overflow = any(_width(part, line.font, size, scale) > max_width for part in parts)
    return FittedLine(label, parts, size, overflow)


def layout_text(cfg: ListConfig, person: Person) -> list[tuple[FittedLine, list[float]]]:
    """Fit all three lines and return each with its baselines (1x units).
    The name stays put; a wrapped position pushes the company down one line."""
    t, s = cfg.text, cfg.canvas.scale
    fitted = [
        fit_line("name", person.display_name, t.name, t.max_width, s),
        fit_line("position", person.title, t.position, t.max_width, s),
        fit_line("company", person.company, t.company, t.max_width, s),
    ]
    shift = 0.0
    placed = []
    for fl, line in zip(fitted, (t.name, t.position, t.company)):
        step = fl.size * LINE_HEIGHT
        baselines = [line.y + shift + i * step for i in range(len(fl.lines))]
        placed.append((fl, baselines))
        shift += step * (len(fl.lines) - 1)
    return placed


def render_card(cfg: ListConfig, person: Person, photo: Image.Image) -> RenderResult:
    """`photo` must already be cropped to the frame's aspect (see crop.py);
    it is resized to the frame here."""
    s = cfg.canvas.scale
    size = (cfg.canvas.width * s, cfg.canvas.height * s)
    card = _load_background(cfg, size)
    result = RenderResult(image=card)

    # Frame box in render pixels
    f = cfg.photo_frame
    x0, y0 = round(f.x * s), round(f.y * s)
    x1, y1 = round((f.x + f.w) * s), round((f.y + f.h) * s)
    box_size = (x1 - x0, y1 - y0)

    # Shadow / glow (identical for every card, so built once)
    if f.shadow:
        sh = f.shadow
        card.alpha_composite(_shadow_layer(size, (x0, y0, x1, y1), f.radius * s, round(sh.offset_x * s),
                                           round(sh.offset_y * s), sh.blur * s, sh.opacity, sh.color))

    # Photo, masked to the rounded frame
    fitted = photo.convert("RGB")
    if fitted.size != box_size:
        fitted = ImageOps.fit(fitted, box_size, Image.Resampling.LANCZOS, centering=(0.5, 0.3))
    fitted = fitted.convert("RGBA")
    fitted.putalpha(_rounded_mask(box_size, f.radius * s))
    card.alpha_composite(fitted, (x0, y0))

    # Border
    if f.border:
        card.alpha_composite(_rounded_border(box_size, f.radius * s, f.border.width * s, f.border.color), (x0, y0))

    # Text: right-aligned to anchor_right_x, positioned by baseline
    t = cfg.text
    draw = ImageDraw.Draw(card)
    for (fl, baselines), line in zip(layout_text(cfg, person), (t.name, t.position, t.company)):
        if fl.overflow:
            result.flags.append("text_overflow")
        if len(fl.lines) > 1:
            result.flags.append("text_wrapped")
        font = _font(line.font, fl.size * s)
        union = None
        for text, baseline in zip(fl.lines, baselines):
            xy = (t.anchor_right_x * s, baseline * s)
            draw.text(xy, text, font=font, fill=_rgba(line.color), anchor="rs")
            bb = draw.textbbox(xy, text, font=font, anchor="rs")
            union = bb if union is None else (min(union[0], bb[0]), min(union[1], bb[1]), max(union[2], bb[2]), max(union[3], bb[3]))
        result.text_boxes.append(TextBox(fl.label, " / ".join(fl.lines), fl.size, tuple(v / s for v in union), baselines[0]))

    # Export scale
    out_scale = cfg.output.scale
    if out_scale != s:
        card = card.resize(
            (cfg.canvas.width * out_scale, cfg.canvas.height * out_scale), Image.Resampling.LANCZOS
        )
    result.image = card.convert("RGB")
    result.flags = sorted(set(result.flags))
    return result


# --- Tuning aids for `preview` ---------------------------------------------

def draw_debug(image: Image.Image, cfg: ListConfig, result: RenderResult) -> Image.Image:
    """Overlay the frame, text boxes, baselines, anchor line and a 50 px grid.

    All labels are in 1x card coordinates, i.e. the numbers in config.yaml.
    """
    e = image.width / cfg.canvas.width  # export scale
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    small = ImageFont.load_default(size=max(9, round(9 * e)))

    def px(v: float) -> float:
        return v * e

    # Grid every 50 px
    for gx in range(0, cfg.canvas.width + 1, 50):
        d.line([(px(gx), 0), (px(gx), image.height)], fill=(255, 255, 255, 45), width=1)
        d.text((px(gx) + 2, 2), str(gx), font=small, fill=(255, 255, 255, 160))
    for gy in range(0, cfg.canvas.height + 1, 50):
        d.line([(0, px(gy)), (image.width, px(gy))], fill=(255, 255, 255, 45), width=1)
        d.text((2, px(gy) + 2), str(gy), font=small, fill=(255, 255, 255, 160))

    # Photo frame
    f = cfg.photo_frame
    d.rectangle([px(f.x), px(f.y), px(f.x + f.w) - 1, px(f.y + f.h) - 1], outline=(255, 40, 40, 255), width=1)
    d.text(
        (px(f.x) + 4, px(f.y) + 4),
        f"frame x{f.x:g} y{f.y:g} {f.w:g}x{f.h:g}",
        font=small, fill=(255, 40, 40, 255),
    )

    # Text anchor and max-width bound
    t = cfg.text
    left = t.anchor_right_x - t.max_width
    d.line([(px(t.anchor_right_x), 0), (px(t.anchor_right_x), image.height)], fill=(0, 230, 255, 200), width=1)
    d.line([(px(left), 0), (px(left), image.height)], fill=(0, 230, 255, 90), width=1)
    d.text((px(t.anchor_right_x) - 70 * e, image.height - 14 * e), f"anchor x{t.anchor_right_x:g}",
           font=small, fill=(0, 230, 255, 255))

    # Text boxes and baselines
    for tb in result.text_boxes:
        l, top, r, b = tb.bbox
        d.rectangle([px(l), px(top), px(r), px(b)], outline=(255, 220, 0, 230), width=1)
        d.line([(px(left), px(tb.baseline)), (px(t.anchor_right_x), px(tb.baseline))],
               fill=(255, 0, 200, 230), width=1)
        d.text((px(left) + 2, px(tb.baseline) - 11 * e),
               f"{tb.label} {tb.size:g}px  baseline y{tb.baseline:g}  box {l:.1f}..{r:.1f}",
               font=small, fill=(255, 220, 0, 255))

    return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")


def compare_sheet(render: Image.Image, reference: Image.Image) -> Image.Image:
    """2x2 sheet: Canva reference | render / 50% blend | amplified difference."""
    reference = reference.convert("RGB")
    if reference.size != render.size:
        log.warning("Reference is %dx%d, render is %dx%d; resizing reference to compare.",
                    *reference.size, *render.size)
        reference = reference.resize(render.size, Image.Resampling.LANCZOS)
    blend = Image.blend(reference, render, 0.5)
    diff = ImageChops.difference(reference, render).point(lambda v: min(255, v * 4))

    w, h = render.size
    pad = 24
    sheet = Image.new("RGB", (w * 2, (h + pad) * 2), (30, 30, 30))
    d = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=14)
    for i, (label, img) in enumerate([
        ("Canva reference", reference), ("Render", render),
        ("50% blend (ghosting = misalignment)", blend), ("Difference x4 (black = match)", diff),
    ]):
        cx, cy = (i % 2) * w, (i // 2) * (h + pad)
        d.text((cx + 6, cy + 4), label, font=font, fill=(230, 230, 230))
        sheet.paste(img, (cx, cy + pad))
    return sheet
