from pathlib import Path

import pytest
from PIL import Image

from roicards.config import load_config
from roicards.data import Person
from roicards.render import output_filename, render_card

LABEL = "Power List 2026 Real Estate"


def person(**kw) -> Person:
    base = dict(first_name="Michael", last_name="Russo", title="CEO", company="Russo Development")
    return Person(**{**base, **kw})


# --- Output filename contract with the importer plugin ----------------------

def test_filename_default_matches_plugin_construction():
    # plugin: $lastname . ', ' . $firstname . ' - ' . $image_label
    assert output_filename(person(), LABEL) == "Russo, Michael - Power List 2026 Real Estate.png"


def test_filename_uses_image_file_name_trimmed():
    p = person(image_file_name="  Custom Name - Something  ")
    assert output_filename(p, LABEL) == "Custom Name - Something.png"


def test_filename_does_not_double_png_extension():
    assert output_filename(person(image_file_name="Russo Card.png"), LABEL) == "Russo Card.png"


def test_filename_keeps_apostrophes_and_accents():
    p = person(first_name="José", last_name="O'Brien-Peña")
    assert output_filename(p, LABEL) == "O'Brien-Peña, José - Power List 2026 Real Estate.png"


def test_filename_removes_only_windows_illegal_characters():
    p = person(first_name='A/B', last_name='C:D?')
    assert output_filename(p, LABEL) == "CD, AB - Power List 2026 Real Estate.png"


# --- Render smoke test -------------------------------------------------------

ARIAL = Path("C:/Windows/Fonts/arial.ttf")


@pytest.mark.skipif(not ARIAL.exists(), reason="needs a system TTF font")
def test_render_produces_card_at_export_size(tmp_path):
    Image.new("RGB", (1536, 1000), (123, 86, 141)).save(tmp_path / "background.png")
    font = ARIAL.as_posix()
    (tmp_path / "config.yaml").write_text(f"""
list_name: Test
image_label: {LABEL}
canvas: {{ width: 768, height: 500, scale: 2 }}
background: background.png
photo_frame: {{ x: 480.5, y: 99, w: 233.5, h: 351, radius: 14, border: {{ width: 2, color: "#7897AA" }} }}
text:
  anchor_right_x: 475
  max_width: 300
  name:     {{ font: "{font}", size: 36, min_size: 22, color: "#FFFFFF", y: 281 }}
  position: {{ font: "{font}", size: 17, min_size: 11, color: "#EADDF2", y: 313 }}
  company:  {{ font: "{font}", size: 17, min_size: 11, color: "#D6C5E1", y: 341 }}
output: {{ scale: 1 }}
""", encoding="utf-8")
    cfg = load_config(tmp_path)
    photo = Image.new("RGB", (600, 800), (10, 200, 30))

    result = render_card(cfg, person(), photo)

    assert result.image.size == (768, 500)
    assert result.image.getpixel((600, 250)) == pytest.approx((10, 200, 30), abs=2)   # photo inside frame
    assert result.image.getpixel((100, 100)) == (123, 86, 141)                        # background untouched
    assert all(abs(tb.bbox[2] - 475) < 3 for tb in result.text_boxes)                 # right-aligned
    assert result.flags == []


@pytest.mark.skipif(not ARIAL.exists(), reason="needs a system TTF font")
def test_long_text_shrinks_then_flags(tmp_path):
    Image.new("RGB", (768, 500), (0, 0, 0)).save(tmp_path / "background.png")
    font = ARIAL.as_posix()
    (tmp_path / "config.yaml").write_text(f"""
list_name: Test
image_label: X
canvas: {{ width: 768, height: 500, scale: 2 }}
background: background.png
photo_frame: {{ x: 480, y: 100, w: 230, h: 350 }}
text:
  anchor_right_x: 475
  max_width: 300
  name:     {{ font: "{font}", size: 36, min_size: 22, color: "#FFFFFF", y: 281 }}
  position: {{ font: "{font}", size: 17, min_size: 11, color: "#FFFFFF", y: 313 }}
  company:  {{ font: "{font}", size: 17, min_size: 11, color: "#FFFFFF", y: 341 }}
""", encoding="utf-8")
    cfg = load_config(tmp_path)
    long_title = "Executive Vice President of Commercial Real Estate Development"
    result = render_card(cfg, person(title=long_title), Image.new("RGB", (100, 100)))

    position = next(tb for tb in result.text_boxes if tb.label == "position")
    assert position.size == 11
    assert "text_overflow" in result.flags  # wrapping arrives in milestone 5
