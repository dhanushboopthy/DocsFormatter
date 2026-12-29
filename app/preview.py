"""Placeholder (structure-only) preview. (Decision U6)

Renders the rulebook applied to the layout as labelled boxes ("Title", "Table 6x4", "Numbered items
x24") with header, footer and watermark bands. Built from structure metadata only, so no document
text can appear. Every word on the page comes from the constants below.
"""

from __future__ import annotations

import html
import re

from app.transform import _matching_rules

ROLE_LABELS = {
    "title": "Title",
    "section_heading": "Heading",
    "subsection_heading": "Subheading",
    "directions": "Directions",
    "numbered_item": "Numbered items",
    "plain_text": "Text",
    "image": "Image",
    "page_break": "Page break",
}
COUNTED = {"numbered_item", "plain_text"}  # repeatable roles: the label shows how many
WATERMARK_BANDS = {
    "default": "Watermark on every page",
    "custom": "Your watermark image on every page",
    "none": "No watermark",
}

# Every phrase the page can show besides role labels, form values and numbers.
UI_PHRASES = [
    "Structure preview: no document text is shown", "Layout version", "Header", "Footer", *WATERMARK_BANDS.values(),
    "Page number", "Repeating group", "style", "keep with next", "column", "columns by length", "drop label", "renumber",
    "collapse blanks", "to", "page break before", "Level", "Week", "Text pt", "Margins in", "Space pt", "Line spacing", "top right bottom left",
]
PREVIEW_WORDS = frozenset(re.findall(r"[a-z]+", " ".join([*ROLE_LABELS.values(), *UI_PHRASES, "draft approved"]).lower()))

# Same Fluent colours as static/styles.css; the preview is its own document, so it cannot share the file.
_CSS = """body{font:14px/20px "Segoe UI",Selawik,"Open Sans",system-ui,sans-serif;color:#242424;background:#f5f5f5;margin:0;padding:16px}
.page{max-width:620px;margin:auto;background:#fff;border-radius:4px;box-shadow:0 0 2px rgba(0,0,0,.12),0 2px 4px rgba(0,0,0,.14);padding:20px}
.note{font-size:12px;line-height:16px;color:#616161;margin-bottom:12px}
.band{background:#ebf3fc;color:#0c3b5e;border-radius:4px;padding:6px 12px;margin:8px 0;font-size:12px;line-height:16px}
.band.wm{background:#f5f5f5;color:#616161}
.box{border:1px solid #d1d1d1;border-radius:4px;padding:8px 12px;margin:8px 0}
.box b{font-weight:600}
.box span{display:block;font-size:12px;line-height:16px;color:#616161;margin-top:2px}"""


def _tags(role: str, rules: list[dict]) -> list[str]:
    tags = []
    for rule in _matching_rules(rules, role):
        op, args = rule["op"], rule.get("args", {})
        if op == "set_paragraph_style":
            tags.append("style " + str(args.get("style", "")).split(":", 1)[-1])
        elif op == "keep_with_next":
            tags.append("keep with next")
        elif op == "side_by_side":
            n = args.get("columns", 2)
            tags.append(f"1 to {n + 1} columns by length" if args.get("fit") else "1 column" if n == 1 else f"{n} columns")
        elif op == "drop_label":
            tags.append("drop label")
        elif op == "renumber":
            tags.append(f"renumber {args.get('scheme', '')}")
        elif op == "collapse_repeated_blanks":
            tags.append(f"collapse blanks {args.get('from', 3)} to {args.get('to', 1)}")
        elif op == "page_break_before":
            tags.append("page break before")
        else:
            tags.append(op.replace("_", " "))
    return tags


def _sizes(layout: dict) -> str:
    """For example "Text 12 pt · Margins 1 in"."""
    size, margins = layout.get("body_font", {}).get("size_pt"), layout.get("page", {}).get("margins_in", {})
    values = {k: f"{float(v):g}" for k, v in margins.items() if k in ("top", "right", "bottom", "left")}
    same = len(set(values.values())) == 1
    shown = next(iter(values.values())) + " in" if same else ", ".join(f"{k} {v} in" for k, v in values.items())
    return " · ".join(filter(None, [size and f"Text {float(size):g} pt", values and f"Margins {shown}"]))


def _spacing(layout: dict) -> str:
    """For example "Space 6 pt · Line spacing 1.08"."""
    after, lines = layout.get("paragraph_spacing_pt", {}).get("after"), layout.get("line_spacing")
    return " · ".join(filter(None, [after is not None and f"Space {float(after):g} pt", lines and f"Line spacing {float(lines):g}"]))


def describe(rulebook: dict) -> list[str]:
    """What a layout does, one line for the page and one for each kind of block, to compare versions."""
    rules = rulebook.get("rules", [])
    roles = dict.fromkeys(rule["match"]["role"].rstrip("+") for rule in rules)
    lines = [f"{ROLE_LABELS.get(role, 'Table' if role.startswith('table_') else 'Block')}: {' · '.join(_tags(role, rules))}" for role in roles]
    return list(dict.fromkeys(filter(None, [_sizes(rulebook["layout"]), _spacing(rulebook["layout"]), *lines])))


def _box(label: str, tags: list[str]) -> str:
    detail = f"<span>{html.escape(' · '.join(tags))}</span>" if tags else ""
    return f'<div class="box"><b>{html.escape(label)}</b>{detail}</div>'


def render_preview_html(rulebook: dict, metadata: dict, form: dict) -> str:
    rules = rulebook.get("rules", [])
    tables = iter(metadata.get("tables", []))
    counts = metadata.get("role_counts", {})
    boxes = []
    for entry in metadata["role_sequence"]:
        if entry.startswith("["):  # a repeating group such as [numbered_item+/plain_text+]+
            a, b = [r.strip("+") for r in entry.strip("[]+").split("/")]
            tags = [t for r in (a, b) for t in _tags(r, rules)]
            boxes.append(_box(f"Repeating group ({ROLE_LABELS.get(a, a)} + {ROLE_LABELS.get(b, b)})", tags))
            continue
        role = entry.rstrip("+")
        if role.startswith("table_"):
            t = next(tables, None)
            label = f"Table {t['rows']}x{t['columns']}" if t else "Table"
        else:
            label = ROLE_LABELS.get(role, "Block")
            if role in COUNTED and counts.get(role):
                label += f" x{counts[role]}"
        boxes.append(_box(label, _tags(role, rules)))

    subject = str(form["subject"])
    return (
        '<!doctype html><html><head><meta charset="utf-8"><style>' + _CSS + "</style></head><body>"
        '<div class="page">'
        f'<div class="note">Structure preview: no document text is shown. '
        f"Layout version {int(rulebook['version'])} ({html.escape(str(rulebook['status']))})</div>"
        f'<div class="band">Header · Level {html.escape(str(form["level"]))} · {html.escape(subject)}</div>'
        f'<div class="band wm">{WATERMARK_BANDS.get(form.get("watermark"), WATERMARK_BANDS["default"])}</div>'
        + f'<div class="band wm">{html.escape(" · ".join(filter(None, [_sizes(rulebook["layout"]), _spacing(rulebook["layout"])])))}</div>'
        + "".join(boxes)
        + f'<div class="band">Footer · Week {int(form["week"])} · Page number</div>'
        "</div></body></html>"
    )
