"""Tiny builders for synthetic Word bodies (and watermark pictures) used by several test files."""

import struct
import zlib

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def png(width: int, height: int, rgba=(30, 60, 200, 255)) -> bytes:
    """A real, single-colour PNG."""
    return png_of(width, height, [bytes(rgba)] * (width * height))


def png_of(width: int, height: int, pixels: list[bytes]) -> bytes:
    """A PNG from its pixels, row by row, each of them red, green, blue and how solid it is."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + b"".join(pixels[y * width:(y + 1) * width]) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def pdf(*pages: str) -> bytes:
    """A real PDF with one line of large text on each page, as LibreOffice makes one of a document."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects = ["<</Type/Catalog/Pages 2 0 R>>", f"<</Type/Pages/Kids[{kids}]/Count {len(pages)}>>",
               "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    for i, text in enumerate(pages):
        drawing = f"BT /F1 40 Tf 60 700 Td ({text}) Tj ET"
        objects += [f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents {5 + 2 * i} 0 R/Resources<</Font<</F1 3 0 R>>>>>>",
                    f"<</Length {len(drawing)}>>\nstream\n{drawing}\nendstream"]
    out, places = "%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        places.append(len(out))
        out += f"{number} 0 obj\n{content}\nendobj\n"
    table = "".join(f"{place:010d} 00000 n \n" for place in places)
    return (f"{out}xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer\n<</Size {len(objects) + 1}/Root 1 0 R>>\n"
            f"startxref\n{len(out)}\n%%EOF\n").encode()


def jpeg_header(width: int, height: int) -> bytes:
    """The start of a JPEG (APP0, then a baseline start-of-frame): enough to read its size."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, height, width, 3) + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8" + app0 + sof


def run(text="", bold=False, sz=None, rpr_extra="", page_break=False, drawing=False) -> str:
    rpr = ""
    if bold or sz or rpr_extra:
        rpr = "<w:rPr>" + rpr_extra + ("<w:b/>" if bold else "") + (f'<w:sz w:val="{sz * 2}"/>' if sz else "") + "</w:rPr>"
    inner = f'<w:t xml:space="preserve">{text}</w:t>' if text else ""
    if page_break:
        inner += '<w:br w:type="page"/>'
    if drawing:
        inner += "<w:drawing/>"
    return f"<w:r>{rpr}{inner}</w:r>"


def para(*runs: str, style=None, ppr_extra="") -> str:
    ppr = ""
    if style or ppr_extra:
        ppr = "<w:pPr>" + (f'<w:pStyle w:val="{style}"/>' if style else "") + ppr_extra + "</w:pPr>"
    return f"<w:p>{ppr}{''.join(runs)}</w:p>"


def p(text="", style=None, bold=False, sz=None, page_break=False, drawing=False) -> str:
    return para(run(text, bold, sz, page_break=page_break, drawing=drawing), style=style)


def tbl(rows, cols, cell_text="zebra") -> str:
    cell = f"<w:tc><w:p><w:r><w:t>{cell_text}</w:t></w:r></w:p></w:tc>"
    row = "<w:tr>" + cell * cols + "</w:tr>"
    return "<w:tbl>" + row * rows + "</w:tbl>"


def doc(*blocks) -> str:
    return f'<?xml version="1.0"?><w:document xmlns:w="{W}"><w:body>{"".join(blocks)}</w:body></w:document>'
