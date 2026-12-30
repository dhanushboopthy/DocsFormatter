# Rulebook Specification

A rulebook is a JSON file that tells `transform.py` how to turn one Old-layout family of
documents into the New house style. It contains **structure and style rules only, never document text**.

## 1. File location and naming

`rulebooks/<rulebook_id>.v<version>.json`, for example `ela_prefix_spelling.v1.json`.
Revisions are new files. Nothing is overwritten.

## 2. Top-level shape

```json
{
  "rulebook_id": "ela_prefix_spelling",
  "version": 1,
  "status": "approved",
  "created_by": "hand",
  "fingerprint": {
    "hash": "<sha256 of collapsed role sequence>",
    "roles": ["title", "plain_text+", "subsection_heading", "table_4col", "section_heading", "directions", "numbered_item+", "..."]
  },
  "skin": "skin/template.docx",
  "header_footer": {
    "level": "form.level",
    "subject": "form.subject",
    "week": "form.week"
  },
  "layout": {
    "page": {"size": "letter", "margins_in": {"top": 1.0, "right": 1.0, "bottom": 1.0, "left": 1.0}},
    "body_font": {"family": "from_skin", "size_pt": 12},
    "paragraph_spacing_pt": {"before": 0, "after": 6},
    "line_spacing": 1.08
  },
  "allowed_edits": ["drop_label", "renumber", "collapse_repeated_blanks"],
  "rules": [
    {"id": "r1", "match": {"role": "title"}, "op": "set_paragraph_style", "args": {"style": "from_skin:Title"}},
    {"id": "r2", "match": {"role": "numbered_item+"}, "op": "side_by_side", "args": {"columns": 2}, "continue": true},
    {"id": "r3", "match": {"role": "directions"}, "op": "drop_label", "args": {"label_role": "directions_prefix"}}
  ]
}
```

| Field | Notes |
|---|---|
| `rulebook_id` | `[a-z0-9_]+`, stable across versions |
| `version` | Integer, starts at 1 |
| `status` | `draft` or `approved` (D4). The value in the file is the status when it was saved; a sidecar `<id>.v<N>.status.json` overrides it after promotion (the file itself is never edited) |
| `created_by` | `hand`; `app` (planned by the app's rules); `app+chat` or `ai+chat` (changed as a user asked, without or with the AI); `ai` in older files |
| `fingerprint` | Hash and role sequence (see DESIGN section 6) |
| `skin` | Path inside the repo, `skin/...` (the path check is cut for the POC; the transform uses `SKIN_PATH`) |
| `header_footer` | Where the Level, Subject and Week values come from; only `form.*` is allowed |
| `layout` | Numbers only; every value is range-checked (section 4) |
| `allowed_edits` | The D2 list of content edits this rulebook may perform |
| `rules` | Ordered list; first matching rule per block wins unless `continue: true` |

## 3. Operations (closed set)

An unknown `op` is a schema error. Only some of them work so far (`WORKING_OPS` in `app/rulebook_schema.py`):
`set_paragraph_style`, `keep_with_next`, `side_by_side`, `renumber` to `1)`, `drop_label` and
`collapse_repeated_blanks`. The AI is only offered these, and a plan with any other is refused. In an older saved
rulebook the others are skipped, and the result carries a warning.

| `op` | Args | Effect |
|---|---|---|
| `set_paragraph_style` | `style` | Apply a style defined in the skin's `styles.xml` |
| `set_font` | `size_pt`, `bold`, `italic` | Direct formatting override (range-checked) |
| `set_spacing` | `before_pt`, `after_pt`, `line` | Paragraph spacing (range-checked) |
| `keep_with_next` | none | Keep heading with following block |
| `page_break_before` | none | Start block on a new page |
| `move_to_table` | `columns`, `border` | Place consecutive blocks in a table grid |
| `side_by_side` | `columns`, `fit` | Flow short items in columns. With `fit: true` each group gets what suits its length: one column for long questions, one more than `columns` for a list of single words |
| `renumber` | `scheme` (`1)`, `a)`, `i)`) | Re-letter items (allowed edit) |
| `drop_label` | `label_role` | Remove a leading label such as `Directions:` (allowed edit) |
| `collapse_repeated_blanks` | `from`, `to` | Reduce repeated write-in blanks (allowed edit) |
| `insert_answer_line` | `length` | Add a ruled line (structure only, no text) |
| `reorder` | `by` (`source_order` or role order) | Change order of blocks (allowed edit) |

`allowed_edit` ops (`renumber`, `drop_label`, `collapse_repeated_blanks`, `reorder`) change content
shape and must appear in `allowed_edits`. `validate_out` uses the edits that actually fired
(`TransformResult.applied_edits`) to explain, and permit, the differences between Old and output text.

**Supported by the transform in the POC:** `set_paragraph_style`, `keep_with_next`, `side_by_side`,
`drop_label`, `renumber` (scheme `1)` only) and `collapse_repeated_blanks`. The other ops validate but are
skipped, and reported in `skipped_ops`. `side_by_side` is layout, not a content edit: runs of 2 or more
matching items become a borderless table filled row by row, so reading order is kept. The text rules of the
three edits live in `app/edits.py`.

## 4. Hard floors and limits

Enforced by `rulebook_schema.py`, regardless of who wrote the rulebook. Values are configurable
and are **placeholders until the client confirms them**.

| Setting | Default | Notes |
|---|---|---|
| `body_font.size_pt` minimum | 11 | Readable for young children |
| `margins_in` minimum, any side | 0.5 | Printer safe |
| `paragraph_spacing_pt` max | 24 | Avoid wasted space |
| `line_spacing` range | 1.0 to 2.0 | |
| `columns` range | 1 to 4 | |

## 5. What a rulebook must never contain

File paths other than `skin/...`, URLs, shell or script text, free-form strings except the
`id` fields and `style` names present in the skin, any document text. Unknown keys are rejected throughout.
In the POC the validator checks structure, ranges, floors and declared edits; the path, URL and script-text
checks are cut. A style the skin does not define is rejected by the transform.

## 6. Matching

A rulebook matches when its `fingerprint.roles` **equals** the document's collapsed role sequence. Counts
are already absorbed by the collapsing (`role+`, and `[a+/b+]+` for repeating pairs), so 24 or 30 items give
the same sequence. A rule's `match.role` matches a block whose role equals it with any trailing `+` removed.
Rules bind to roles, not to positions or counts.

## 7. Versioning and status

- New plans start as `draft`, `created_by: "app"`, `rulebook_id: layout_<first 8 chars of the hash>`. The
  draft lives only in the job until the user approves the real pages (D4); then it is saved as the next free
  version number of that id, and approved through the sidecar status file.
- Each change the user asks for makes a new draft, `created_by: "app+chat"`, or `"ai+chat"` when the AI made it. Only the
  one that is approved is saved.
- The store only returns `approved` rulebooks for automatic lookups, newest version first.
