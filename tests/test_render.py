from pathlib import Path

import pytest
from PIL import Image

from roicards.config import load_config
from roicards.data import Person
from roicards.render import find_slug_collisions, output_filename, render_card, wp_slug

LABEL = "ROI Influencers Real Estate 2026"


def person(**kw) -> Person:
    base = dict(first_name="Michael", last_name="Russo", title="CEO", company="Russo Development")
    return Person(**{**base, **kw})


# --- Output filename contract with the importer plugin ----------------------

def test_filename_default_matches_plugin_construction():
    # plugin: $lastname . ', ' . $firstname . ' - ' . $image_label
    assert output_filename(person(), LABEL) == "Russo, Michael - ROI Influencers Real Estate 2026.png"


def test_filename_uses_image_file_name_trimmed():
    p = person(image_file_name="  Custom Name - Something  ")
    assert output_filename(p, LABEL) == "Custom Name - Something.png"


def test_filename_does_not_double_png_extension():
    assert output_filename(person(image_file_name="Russo Card.png"), LABEL) == "Russo Card.png"


def test_filename_interior_period_becomes_dash_like_sanitize_title():
    # sanitize_title("Gonchar, Meryl A.G. - ...") == "gonchar-meryl-a-g-...", and WordPress
    # keeps dots in uploaded names, so the card must be saved as "A-G" (seen on a real import)
    p = person(first_name="Meryl A.G.", last_name="Gonchar")
    assert output_filename(p, LABEL) == "Gonchar, Meryl A-G - ROI Influencers Real Estate 2026.png"


def test_filename_strips_accents_keeps_apostrophes():
    p = person(first_name="José", last_name="O'Brien-Peña")
    assert output_filename(p, LABEL) == "O'Brien-Pena, Jose - ROI Influencers Real Estate 2026.png"


def test_filename_removes_colon_ampersand_period_and_windows_illegal():
    p = person(first_name="Mary", last_name="St. John & Co: A/B?")
    assert output_filename(p, LABEL) == "St John Co AB, Mary - ROI Influencers Real Estate 2026.png"


def test_card_keeps_accents():
    assert person(first_name="José", last_name="Peña").display_name == "José Peña"


def test_filename_slug_matches_plugin_slug():
    # plugin matches sanitize_title(raw) inside the uploaded filename; our cleaning must not change the slug
    for first, last in [("José", "Peña"), ("Mary", "St. John"), ("Sean", "O'Brien"), ("Al", "Smith Jr."),
                        ("Meryl A.G.", "Gonchar"), ("James E.", "Hanson II"), ("Peter", "Cocoziello, Jr.")]:
        raw = f"{last}, {first} - {LABEL}"
        assert wp_slug(output_filename(person(first_name=first, last_name=last), LABEL)[:-4]) == wp_slug(raw)


def test_slug_collisions():
    names = [
        "Smith, John - ROI Influencers Real Estate 2026.png",
        "Goldsmith, John - ROI Influencers Real Estate 2026.png",
        "Russo, Michael - ROI Influencers Real Estate 2026.png",
    ]
    assert find_slug_collisions(names) == [(names[0], names[1])]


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
def test_long_text_shrinks_then_wraps(tmp_path):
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
    assert "text_wrapped" in result.flags       # shrunk to min_size, then wrapped
    assert "text_overflow" not in result.flags  # both halves fit in 300 px at 11


# --- Text wrapping -------------------------------------------------------------

@pytest.mark.skipif(not ARIAL.exists(), reason="needs a system TTF font")
def test_very_long_line_wraps_at_min_size_and_pushes_lines_down(tmp_path):
    from roicards.render import layout_text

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
  max_width: 200
  name:     {{ font: "{font}", size: 36, min_size: 22, color: "#FFFFFF", y: 261 }}
  position: {{ font: "{font}", size: 17, min_size: 14, color: "#FFFFFF", y: 293 }}
  company:  {{ font: "{font}", size: 17, min_size: 14, color: "#FFFFFF", y: 322 }}
""", encoding="utf-8")
    cfg = load_config(tmp_path)
    p = person(title="Executive Vice President of Commercial Real Estate Development")
    placed = layout_text(cfg, p)
    (name, name_b), (pos, pos_b), (co, co_b) = placed

    assert len(pos.lines) == 2 and pos.size == 14
    assert pos.overflow  # still too wide for 200 px even when wrapped at 14
    step = 14 * 1.25
    assert pos_b[1] - pos_b[0] == pytest.approx(step)
    # name stays put; company pushed down by one line
    assert name_b[0] == pytest.approx(261)
    assert co_b[0] == pytest.approx(322 + step)

    result = render_card(cfg, p, Image.new("RGB", (100, 100)))
    assert "text_wrapped" in result.flags and "text_overflow" in result.flags
