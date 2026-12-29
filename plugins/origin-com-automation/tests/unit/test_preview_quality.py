import numpy as np
import pytest
from PIL import Image, ImageDraw

from origin_com_automation.graphs import preview


def _inspect(tmp_path, image, **kwargs):
    path = tmp_path / "chart.png"
    image.save(path)
    return preview.inspect_png(path, watermark={"status": "not_detected"}, **kwargs)


@pytest.mark.parametrize("fill", ["white", "navy", (75, 75, 75, 0)])
def test_solid_or_invisible_page_is_blank(tmp_path, fill):
    metrics = _inspect(tmp_path, Image.new("RGBA", (12, 8), fill))
    assert metrics["blank"] and metrics["warnings"][0].startswith("BLANK_PREVIEW")
    assert metrics["margins_px"] is None
    assert metrics["edge_contacts"] == []


def test_colored_background_and_edge_warning(tmp_path):
    image = Image.new("RGB", (11, 12), "navy")
    ImageDraw.Draw(image).rectangle((0, 3, 8, 7), fill="yellow")
    metrics = _inspect(tmp_path, image)
    assert metrics["content_bbox"] == [0, 0, 10, 11]
    assert metrics["margins_px"] == dict(left=0, right=2, top=3, bottom=4)
    assert metrics["edge_contacts"] == ["left"]
    assert metrics["warnings"][0].startswith("POSSIBLE_CLIPPING")
    assert not metrics["blank"]


def test_alpha_affects_contrast_but_not_color_count(tmp_path):
    image = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((1, 1, 8, 8), fill=(0, 0, 0, 5))
    metrics = _inspect(tmp_path, image, expected_colors=["000000"])
    assert metrics["warnings"][0].startswith("LOW_CONTRAST")
    assert metrics["expected_color_pixels"]["000000"] == 64
    assert metrics["unique_color_count"] == 1


@pytest.mark.parametrize("tolerance", [0, 12, 255])
def test_strips_match_direct_counts_and_bbox(tmp_path, monkeypatch, tolerance):
    random = np.random.default_rng(1)
    pixels = random.integers(0, 256, size=(30, 54, 4), dtype=np.uint8)
    pixels[:4] = 255
    pixels[-1] = 0
    pixels[7] = pixels[14]
    pixels[11, 0] = [12, 243, 12, 1]
    pixels[12, 2] = [0, 255, 0, 0]
    image = Image.fromarray(pixels)
    colors = ["#00ff00", "FFFFFF", "#00ff00", "#000000"]
    before = _inspect(tmp_path, image, expected_colors=colors, tolerance=tolerance)
    monkeypatch.setattr(preview, "_STRIP_PIXELS", 120)
    metrics = _inspect(tmp_path, image, expected_colors=colors, tolerance=tolerance)
    assert before == metrics
    visible = pixels[:, :, :3][pixels[:, :, 3] > 0].astype(int)
    assert metrics["unique_color_count"] == len(np.unique(visible, axis=0))
    assert metrics["content_bbox"] == [0, 4, 53, 28]
    for color in colors:
        rgb = list(bytes.fromhex(color.removeprefix("#")))
        expected = np.count_nonzero(np.max(np.abs(visible - rgb), axis=1) <= tolerance)
        assert metrics["expected_color_pixels"][color] == expected


def test_indexed_png_with_transparent_white_border(tmp_path):
    image = Image.new("P", (13, 9), 0)
    image.putpalette([255, 255, 255, 255, 0, 0])
    image.info["transparency"] = 0
    ImageDraw.Draw(image).rectangle((2, 1, 11, 5), fill=1)
    metrics = _inspect(tmp_path, image, expected_colors=["#ff0000"])
    assert metrics["margins_px"] == dict(left=2, top=1, right=1, bottom=3)
    assert metrics["warnings"] == []
    assert metrics["expected_color_pixels"] == {"#ff0000": 50}


def test_invisible_ink_stays_invisible_across_strip_boundaries(tmp_path, monkeypatch):
    image = Image.new("RGBA", (10, 10), "white")
    image.putpixel((4, 3), (254, 254, 254, 1))
    monkeypatch.setattr(preview, "_STRIP_PIXELS", 50)
    metrics = _inspect(tmp_path, image, expected_colors=["#ffffff"])
    assert metrics["content_bbox"] == [4, 3, 4, 3]
    assert metrics["blank"]
    assert metrics["margins_px"] is None
