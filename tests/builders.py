"""Tiny builders for synthetic Word bodies used by several test files."""

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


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
