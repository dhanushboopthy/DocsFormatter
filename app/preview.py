"""Placeholder (structure-only) preview. (Decision U6)

Renders the rulebook applied to the layout as labelled boxes ("Title", "Table 6x4", "Numbered items
x24") with header, footer and watermark bands. Built from structure metadata only, so no document
text can appear, matching what the AI saw. Every word on the page comes from the constants below.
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
    "Structure preview: no document text is shown", "Rulebook", "Header", "Footer", *WATERMARK_BANDS.values(),
    "Page number", "Repeating group", "style", "keep with next", "columns", "drop label", "renumber",
    "collapse blanks", "to", "page break before", "Level", "Week",
]
PREVIEW_WORDS = frozenset(re.findall(r"[a-z]+", " ".join([*ROLE_LABELS.values(), *UI_PHRASES, "draft approved"]).lower()))

_CSS = """body{font-family:sans-serif;background:#eee;margin:0;padding:16px}
.page{max-width:620px;margin:auto;background:#fff;border:1px solid #bbb;padding:12px}
.note{font-size:12px;color:#555;margin-bottom:8px}
.band{background:#dde7f5;border:1px dashed #6b8cc7;padding:6px 10px;margin:6px 0;font-size:13px}
.band.wm{background:#f3ece0;border-color:#c9a36b}
.box{border:1px solid #888;background:#fafafa;padding:8px 10px;margin:6px 0;font-size:14px}
.box span{display:block;font-size:11px;color:#666;margin-top:3px}"""


def _tags(role: str, rules: list[dict]) -> list[str]:
    tags = []
    for rule in _matching_rules(rules, role):
        op, args = rule["op"], rule.get("args", {})
        if op == "set_paragraph_style":
            tags.append("style " + str(args.get("style", "")).split(":", 1)[-1])
        elif op == "keep_with_next":
            tags.append("keep with next")
        elif op == "side_by_side":
            tags.append(f"{args.get('columns', 2)} columns")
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
        f"Rulebook v{int(rulebook['version'])} ({html.escape(str(rulebook['status']))})</div>"
        f'<div class="band">Header · Level {html.escape(str(form["level"]))} · {html.escape(subject)}</div>'
        f'<div class="band wm">{WATERMARK_BANDS.get(form.get("watermark"), WATERMARK_BANDS["default"])}</div>'
        + "".join(boxes)
        + f'<div class="band">Footer · Week {int(form["week"])} · Page number</div>'
        "</div></body></html>"
    )
