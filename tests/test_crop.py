from PIL import Image

from roicards import crop
from roicards.config import Crop

SETTINGS = Crop(face_height_ratio=0.5, face_center_y=0.4)
ASPECT = 2 / 3  # tall frame


def test_face_sized_and_positioned():
    # 200 px face in a big image: crop height 400, width 266, face center 40% down
    x, y, w, h = crop.crop_box_for_face((2000, 2000), (900, 900, 200, 200), ASPECT, SETTINGS)
    assert (w, h) == (267, 400)
    face_cx, face_cy = 1000, 1000
    assert abs((x + w / 2) - face_cx) <= 1
    assert abs((y + 0.4 * h) - face_cy) <= 1


def test_crop_clamped_to_image_edges():
    x, y, w, h = crop.crop_box_for_face((1000, 1000), (0, 0, 200, 200), ASPECT, SETTINGS)
    assert (x, y) == (0, 0) and x + w <= 1000 and y + h <= 1000


def test_crop_shrinks_when_it_would_not_fit():
    # Face fills most of a small landscape image: the crop must shrink to the image height
    x, y, w, h = crop.crop_box_for_face((800, 470), (207, 132, 285, 285), ASPECT, SETTINGS)
    assert h == 470 and w == round(470 * ASPECT)
    assert 0 <= x <= 800 - w


def test_fallback_box_upper_third():
    x, y, w, h = crop.fallback_box((1000, 3000), ASPECT)
    assert w == 1000 and h == 1500
    assert y == 300  # 20% of the slack, not centered


def test_crop_headshot_no_face_flags_fallback(monkeypatch):
    monkeypatch.setattr(crop, "detect_faces", lambda im: ([], "none"))
    r = crop.crop_headshot(Image.new("RGB", (150, 150), "white"), (200, 300), SETTINGS)
    assert r.image.size == (200, 300)
    assert "crop_fallback" in r.flags
    assert r.source_size == (100, 150) and crop.low_res(r, (200, 300)) and not crop.low_res(r, (100, 150))


def test_crop_headshot_multi_face_uses_largest(monkeypatch):
    monkeypatch.setattr(crop, "detect_faces", lambda im: ([(100, 100, 300, 300), (700, 100, 100, 100)], "test"))
    r = crop.crop_headshot(Image.new("RGB", (1000, 1000), "white"), (200, 300), SETTINGS)
    assert r.face == (100, 100, 300, 300)
    assert "multi_face" in r.flags and not crop.low_res(r, (200, 300))


def test_cached_crop_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(crop, "detect_faces", lambda im: ([], "none"))
    src = tmp_path / "a.png"
    Image.new("RGB", (400, 400), "red").save(src)
    cache = tmp_path / "cache"
    first = crop.cached_crop(src, (100, 150), SETTINGS, cache)
    second = crop.cached_crop(src, (100, 150), SETTINGS, cache)
    assert first.detector == "none" and second.detector == "cache"
    assert second.flags == first.flags and second.image.size == (100, 150)
    assert second.source_size == first.source_size
    assert len(list(cache.glob("*.png"))) == 1


def test_detects_real_face_in_sample_if_present():
    from pathlib import Path

    sample = Path("lists/real-estate-2026/headshots/sample.jpg")
    if not sample.exists():
        return  # headshots are git-ignored
    faces, detector = crop.detect_faces(crop.load_image(sample))
    assert len(faces) == 1 and detector == "mediapipe"


def test_list_headshots_accepts_avif_and_extensionless_images(tmp_path):
    Image.new("RGB", (10, 10)).save(tmp_path / "a.avif")
    Image.new("RGB", (10, 10)).save(tmp_path / "noext", format="JPEG")
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "README").write_text("x")
    assert [p.name for p in crop.list_headshots(tmp_path)] == ["a.avif", "noext"]
