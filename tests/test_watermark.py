"""Watermark choice from Packet details: the skin's picture, the user's own picture, or none."""

import re

import pytest
from builders import jpeg_header, png
from lxml import etree

from app.watermark import A_NS, R_NS, V_NS, WP_NS, apply_watermark, check_complete, find_watermarks, image_info

HEADERS = ["word/header1.xml", "word/header2.xml", "word/header3.xml"]
R = "{%s}" % R_NS


def marks(parts, name):
    return find_watermarks(etree.fromstring(parts[name]))


def rel_targets(parts, header):
    rels = etree.fromstring(parts[f"word/_rels/{header.split('/')[1]}.rels"])
    return {rel.get("Id"): rel.get("Target") for rel in rels}


def shape_rel(shape):
    if shape.tag == f"{{{V_NS}}}shape":
        return shape.find(f"{{{V_NS}}}imagedata").get(R + "id")
    return shape.find(f".//{{{A_NS}}}blip").get(R + "embed")


# ---- reading the picture ----------------------------------------------------------------------

def test_a_photo_cut_off_before_its_picture_data_is_refused():
    scan = b"\xff\xda\x00\x02 data \xff\xd9"
    thumbnail = b"\xff\xd8" + scan
    exif = b"\xff\xe1" + (len(thumbnail) + 2).to_bytes(2, "big") + thumbnail
    start = b"\xff\xd8" + exif + jpeg_header(40, 20)[2:]
    check_complete(start + scan)
    with pytest.raises(ValueError, match="damaged"):
        check_complete(start)  # only the thumbnail inside it is complete


def test_png_and_jpeg_sizes_are_read():
    info = image_info(png(40, 20))
    assert (info.ext, info.content_type, info.width, info.height) == ("png", "image/png", 40, 20)
    info = image_info(jpeg_header(300, 150))
    assert (info.ext, info.content_type, info.width, info.height) == ("jpeg", "image/jpeg", 300, 150)


@pytest.mark.parametrize("data", [b"", b"GIF89a....", b"<svg/>", b"\xff\xd8\xff\xe0\x00"])
def test_other_files_are_refused(data):
    with pytest.raises(ValueError, match="PNG or JPEG|damaged"):
        image_info(data)


def test_a_huge_picture_is_refused():
    with pytest.raises(ValueError, match="pixels"):
        image_info(png(1, 1)[:16] + (20_000).to_bytes(4, "big") + (10).to_bytes(4, "big"))


# ---- the skin's watermarks ---------------------------------------------------------------------

def test_every_skin_header_has_a_watermark(skin_parts):
    assert all(marks(skin_parts, h) for h in HEADERS)


def test_default_leaves_the_skin_as_it_is(skin_parts):
    assert apply_watermark(skin_parts, "default") == skin_parts


def test_unknown_choice_is_refused(skin_parts):
    with pytest.raises(ValueError):
        apply_watermark(skin_parts, "sparkles")


# ---- none -------------------------------------------------------------------------------------

def test_none_removes_every_watermark_but_keeps_the_logo_and_text(skin_parts):
    out = apply_watermark(skin_parts, "none")
    assert not any(marks(out, h) for h in HEADERS)
    header = etree.fromstring(out["word/header2.xml"])
    assert header.find(f".//{{{WP_NS}}}anchor") is not None  # logo and rule line are still there
    text = lambda xml: "".join(etree.fromstring(xml).itertext())  # noqa: E731
    assert text(out["word/header2.xml"]) == text(skin_parts["word/header2.xml"])


# ---- custom -----------------------------------------------------------------------------------

def test_custom_shows_the_picture_once_per_header(skin_parts):
    picture = png(200, 100)
    out = apply_watermark(skin_parts, "custom", picture)
    assert out["word/media/watermark_custom.png"] == picture
    for h in HEADERS:
        shapes = marks(out, h)
        assert len(shapes) == 1, h
        assert rel_targets(out, h)[shape_rel(shapes[0])] == "media/watermark_custom.png"


def test_custom_picture_keeps_its_shape_inside_the_skin_box(skin_parts):
    out = apply_watermark(skin_parts, "custom", png(200, 100))  # 2:1
    shape = marks(out, "word/header2.xml")[0]
    width = float(re.search(r"(?<![-\w])width:([\d.]+)pt", shape.get("style")).group(1))
    height = float(re.search(r"(?<![-\w])height:([\d.]+)pt", shape.get("style")).group(1))
    assert width == pytest.approx(467.45, abs=0.01)  # the skin box is 467.45 x 520.45 pt
    assert width / height == pytest.approx(2, rel=0.01)


def test_custom_picture_is_behind_the_text_and_washed_out(skin_parts):
    out = apply_watermark(skin_parts, "custom", png(10, 10))
    for h in HEADERS:
        shape = marks(out, h)[0]
        if shape.tag == f"{{{V_NS}}}shape":
            assert re.search(r"z-index:-\d", shape.get("style"))
            assert shape.find(f"{{{V_NS}}}imagedata").get("gain")
        else:
            assert shape.get("behindDoc") == "1"
            assert shape.find(f".//{{{A_NS}}}lum") is not None


def test_custom_jpeg_gets_a_content_type(skin_parts):
    out = apply_watermark(skin_parts, "custom", jpeg_header(50, 50))
    assert "word/media/watermark_custom.jpeg" in out
    assert b'Extension="jpeg"' in out["[Content_Types].xml"]


def test_custom_without_a_picture_is_refused(skin_parts):
    with pytest.raises(ValueError):
        apply_watermark(skin_parts, "custom", None)
