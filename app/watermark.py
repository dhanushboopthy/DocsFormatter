"""Watermark chosen in Packet details: the skin's own picture, the user's picture, or none.

The skin keeps its watermark as pictures inside its three headers (first page, even pages and the
default header every other page uses). Word names these shapes "WordPictureWatermark...", in both
forms it writes: a VML shape (every header) and a DrawingML picture (first and even page headers).
They are found by that name, so nothing here depends on relationship ids.

  default  the skin is left as it is
  none     every watermark is removed
  custom   one watermark per header shows the uploaded picture: fitted inside the skin's box with
           its shape kept, washed out like Word's "Washout" option, and placed behind the text.
           The other watermarks in that header are removed, so the picture never shows twice.
"""

from __future__ import annotations

import re
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass

from lxml import etree

from app.docx_parts import R_NS, W_NS

MODES = ("default", "custom", "none")
MEDIA_STEM = "word/media/watermark_custom"
MAX_SIDE_PX = 10_000

W = "{%s}" % W_NS
R = "{%s}" % R_NS
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
V_NS = "urn:schemas-microsoft-com:vml"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
IMAGE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
XPATH_NS = {"w": W_NS, "wp": WP_NS, "a": A_NS, "v": V_NS}

_HEADER = re.compile(r"word/header\d*\.xml")
_PREFIX = "WordPictureWatermark"
# Word's own "Washout" values: DrawingML luminance and VML gain / black level.
_WASHOUT_LUM = {"bright": "70000", "contrast": "-70000"}
_WASHOUT_VML = {"gain": "19661f", "blacklevel": "22938f"}


@dataclass(frozen=True)
class ImageInfo:
    ext: str
    content_type: str
    width: int
    height: int


def image_info(data: bytes) -> ImageInfo:
    """Type and pixel size of a PNG or JPEG, read from its header bytes.
    Raises ValueError with a message safe to show to a user."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR" and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        info = ImageInfo("png", "image/png", width, height)
    elif data[:3] == b"\xff\xd8\xff":
        width, height = _jpeg_size(data)
        info = ImageInfo("jpeg", "image/jpeg", width, height)
    else:
        raise ValueError("The watermark image must be a PNG or JPEG picture.")
    if not (0 < info.width <= MAX_SIDE_PX and 0 < info.height <= MAX_SIDE_PX):
        raise ValueError(f"The watermark image must be at most {MAX_SIDE_PX} pixels on each side.")
    return info


def check_complete(data: bytes) -> None:
    """Refuse a cut-off or damaged picture, which Word would show as an empty box on every page.
    `data` has passed image_info. Raises ValueError with a message safe to show to a user."""
    if data[:4] == b"\x89PNG":
        pos = 8
        while pos + 12 <= len(data):
            length, kind = struct.unpack(">I4s", data[pos:pos + 8])
            end = pos + 12 + length
            if end > len(data) or zlib.crc32(data[pos + 4:end - 4]) != int.from_bytes(data[end - 4:end], "big"):
                break
            if kind == b"IEND":
                return
            pos = end
    else:
        # The end marker must follow the picture's own last scan. Walking the segments skips a photo's
        # thumbnail, which has scan and end markers of its own.
        scan = next((i for marker, i in _jpeg_segments(data) if marker == 0xDA), None)
        if scan is not None and data.rfind(b"\xff\xd9") > data.rfind(b"\xff\xda") >= scan:
            return
    raise ValueError("The watermark image is damaged or incomplete. Please choose another copy of it.")


def _jpeg_segments(data: bytes) -> Iterator[tuple[int, int]]:
    """(marker, position) of each segment that has a length, up to and including the first scan."""
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            break
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # markers without a length
            i += 2
            continue
        yield marker, i
        if marker == 0xDA:  # picture data follows, not segments
            break
        i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]


def _jpeg_size(data: bytes) -> tuple[int, int]:
    for marker, i in _jpeg_segments(data):
        # Start-of-frame markers carry the size; C4, C8 and CC are other tables.
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC) and i + 9 <= len(data):
            height, width = struct.unpack(">HH", data[i + 5:i + 9])
            return width, height
    raise ValueError("The watermark image is a damaged JPEG: its size cannot be read.")


# ---- finding the watermark shapes ----------------------------------------------------------------

def find_watermarks(header: etree._Element) -> list[etree._Element]:
    """The header's watermark shapes, VML ones first: v:shape and wp:anchor elements."""
    vml = header.xpath(f".//v:shape[starts-with(@id, '{_PREFIX}')]", namespaces=XPATH_NS)
    drawing = header.xpath(f".//wp:anchor[wp:docPr[starts-with(@name, '{_PREFIX}')]]", namespaces=XPATH_NS)
    return [*vml, *drawing]


def _remove_run(shape: etree._Element) -> None:
    run = shape.xpath("ancestor::w:r[1]", namespaces=XPATH_NS)
    target = run[0] if run else shape
    target.getparent().remove(target)


def _xml(root: etree._Element) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


# ---- pointing a shape at the new picture ----------------------------------------------------------

def _fit(box_w: float, box_h: float, info: ImageInfo) -> tuple[float, float]:
    scale = min(box_w / info.width, box_h / info.height)
    return info.width * scale, info.height * scale


def _set_vml(shape: etree._Element, rel_id: str, info: ImageInfo) -> None:
    style = shape.get("style", "")
    width = re.search(r"(?<![-\w])width:([\d.]+)pt", style)
    height = re.search(r"(?<![-\w])height:([\d.]+)pt", style)
    if width and height:
        w, h = _fit(float(width.group(1)), float(height.group(1)), info)
        style = re.sub(r"(?<![-\w])width:[\d.]+pt", f"width:{w:.2f}pt", style)
        style = re.sub(r"(?<![-\w])height:[\d.]+pt", f"height:{h:.2f}pt", style)
    style = re.sub(r"z-index:(\d)", r"z-index:-\1", style)  # a negative z-index puts it behind the text
    shape.set("style", style)
    data = shape.find(f"{{{V_NS}}}imagedata")
    if data is None:
        data = etree.SubElement(shape, f"{{{V_NS}}}imagedata")
    data.set(R + "id", rel_id)
    for name, value in _WASHOUT_VML.items():
        data.set(name, value)


def _set_drawing(anchor: etree._Element, rel_id: str, info: ImageInfo) -> None:
    anchor.set("behindDoc", "1")
    extent = anchor.find(f"{{{WP_NS}}}extent")
    xfrm_ext = anchor.find(f".//{{{A_NS}}}xfrm/{{{A_NS}}}ext")
    if extent is not None:
        cx, cy = _fit(int(extent.get("cx")), int(extent.get("cy")), info)
        for el in (extent, xfrm_ext):
            if el is not None:
                el.set("cx", str(int(cx)))
                el.set("cy", str(int(cy)))
    blip = anchor.find(f".//{{{A_NS}}}blip")
    blip.set(R + "embed", rel_id)
    for old in blip.findall(f"{{{A_NS}}}lum"):
        blip.remove(old)
    blip.insert(0, etree.Element(f"{{{A_NS}}}lum", _WASHOUT_LUM))


def _add_image_rel(rels_xml: bytes, target: str) -> tuple[bytes, str]:
    root = etree.fromstring(rels_xml)
    taken = {rel.get("Id") for rel in root}
    n = 1
    while f"rIdWatermark{n}" in taken:
        n += 1
    rel_id = f"rIdWatermark{n}"
    etree.SubElement(root, f"{{{REL_NS}}}Relationship", Id=rel_id, Type=IMAGE_REL, Target=target)
    return _xml(root), rel_id


def _ensure_content_type(types_xml: bytes, info: ImageInfo) -> bytes:
    root = etree.fromstring(types_xml)
    if any(d.get("Extension", "").lower() == info.ext for d in root.findall(f"{{{CT_NS}}}Default")):
        return types_xml
    root.insert(0, etree.Element(f"{{{CT_NS}}}Default", Extension=info.ext, ContentType=info.content_type))
    return _xml(root)


# ---- applying the choice --------------------------------------------------------------------------

def apply_watermark(parts: dict[str, bytes], mode: str, image: bytes | None = None) -> dict[str, bytes]:
    """Return a new part mapping with the watermark chosen on the form. Raises ValueError for a bad
    mode, or for "custom" without a readable picture."""
    if mode not in MODES:
        raise ValueError(f"unknown watermark choice {mode!r}")
    if mode == "default":
        return parts
    info = image_info(image or b"") if mode == "custom" else None

    out = dict(parts)
    media = f"{MEDIA_STEM}.{info.ext}" if info else None
    for name in sorted(n for n in parts if _HEADER.fullmatch(n)):
        root = etree.fromstring(parts[name])
        shapes = find_watermarks(root)
        if not shapes:
            continue
        keep = shapes[0] if info else None
        for shape in shapes:
            if shape is not keep:
                _remove_run(shape)
        if keep is not None:
            rels_name = f"word/_rels/{name.rsplit('/', 1)[1]}.rels"
            out[rels_name], rel_id = _add_image_rel(parts[rels_name], media.removeprefix("word/"))
            if keep.tag == f"{{{V_NS}}}shape":
                _set_vml(keep, rel_id, info)
            else:
                _set_drawing(keep, rel_id, info)
        out[name] = _xml(root)

    if info:
        out[media] = image
        out["[Content_Types].xml"] = _ensure_content_type(parts["[Content_Types].xml"], info)
    return out
