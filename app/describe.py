"""A layout in words: what it does, for the Manage page, and what a change made different, for the review.

Made from the rulebook alone, so no text of a document can appear.
"""

from __future__ import annotations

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


def _sizes(layout: dict) -> list[str]:
    """For example "Text 12 pt" and "Margins 1 in"."""
    size, margins = layout.get("body_font", {}).get("size_pt"), layout.get("page", {}).get("margins_in", {})
    values = {k: f"{float(v):g}" for k, v in margins.items() if k in ("top", "right", "bottom", "left")}
    same = len(set(values.values())) == 1
    shown = next(iter(values.values())) + " in" if same else ", ".join(f"{k} {v} in" for k, v in values.items())
    return [t for t in (size and f"Text {float(size):g} pt", values and f"Margins {shown}") if t]


def _spacing(layout: dict) -> list[str]:
    """For example "Space 6 pt" and "Line spacing 1.08"."""
    after, lines = layout.get("paragraph_spacing_pt", {}).get("after"), layout.get("line_spacing")
    return [t for t in (after is not None and f"Space {float(after):g} pt", lines and f"Line spacing {float(lines):g}") if t]


def _parts(rulebook: dict) -> list[tuple[str, list[str]]]:
    """(kind of block, what happens to it), the page itself first, without a name."""
    rules, layout = rulebook.get("rules", []), rulebook["layout"]
    roles = dict.fromkeys(rule["match"]["role"].rstrip("+") for rule in rules)
    label = lambda role: ROLE_LABELS.get(role, "Table" if role.startswith("table_") else "Block")  # noqa: E731
    return [("", _sizes(layout)), ("", _spacing(layout)), *((label(role), _tags(role, rules)) for role in roles)]


def _line(label: str, tags: list[str]) -> str:
    return f"{label}: {' · '.join(tags)}" if label else " · ".join(tags)


def describe(rulebook: dict) -> list[str]:
    """What a layout does, one line for the page and one for each kind of block, to compare versions."""
    return list(dict.fromkeys(filter(None, (_line(*part) for part in _parts(rulebook)))))


def changes(before: dict, after: dict) -> list[str]:
    """What `after` does that `before` did not, such as "Numbered items: 3 columns"."""
    known = {(label, tag) for label, tags in _parts(before) for tag in tags}
    found = [(label, [tag for tag in tags if (label, tag) not in known]) for label, tags in _parts(after)]
    return list(dict.fromkeys(_line(label, tags) for label, tags in found if tags))
