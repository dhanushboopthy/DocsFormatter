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
    "roles": ["title", "subtitle", "intro_text", "definition_line+", "section_heading", "word_list_item+", "..."]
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
    {"id": "r2", "match": {"role": "word_list_item+"}, "op": "move_to_table", "args": {"columns": 3}},
    {"id": "r3", "match": {"role": "directions"}, "op": "drop_label", "args": {"label_role": "directions_prefix"}}
  ]
}
```

| Field | Notes |
|---|---|
| `rulebook_id` | `[a-z0-9_]+`, stable across versions |
| `version` | Integer, starts at 1 |
| `status` | `draft` or `approved` (D4) |
| `created_by` | `hand`, `ai`, or `ai+chat` |
| `fingerprint` | Hash and role sequence (see DESIGN section 6) |
| `skin` | Path inside the repo, allowlisted to `skin/` |
| `header_footer` | Where the Level, Subject and Week values come from; only `form.*` is allowed |
| `layout` | Numbers only; every value is range-checked (section 4) |
| `allowed_edits` | The D2 list of content edits this rulebook may perform |
| `rules` | Ordered list; first matching rule per block wins unless `continue: true` |

## 3. Operations (closed set)

An unknown `op` is a schema error. Initial set (to be refined with more samples):

| `op` | Args | Effect |
|---|---|---|
| `set_paragraph_style` | `style` | Apply a style defined in the skin's `styles.xml` |
| `set_font` | `size_pt`, `bold`, `italic` | Direct formatting override (range-checked) |
| `set_spacing` | `before_pt`, `after_pt`, `line` | Paragraph spacing (range-checked) |
| `keep_with_next` | none | Keep heading with following block |
| `page_break_before` | none | Start block on a new page |
| `move_to_table` | `columns`, `border` | Place consecutive blocks in a table grid |
| `side_by_side` | `columns` | Flow short items in columns |
| `renumber` | `scheme` (`1)`, `a)`, `i)`) | Re-letter items (allowed edit) |
| `drop_label` | `label_role` | Remove a leading label such as `Directions:` (allowed edit) |
| `collapse_repeated_blanks` | `from`, `to` | Reduce repeated write-in blanks (allowed edit) |
| `insert_answer_line` | `length` | Add a ruled line (structure only, no text) |
| `reorder` | `by` (`source_order` or role order) | Change order of blocks (allowed edit) |

`allowed_edit` ops (`renumber`, `drop_label`, `collapse_repeated_blanks`, `reorder`) change content
shape and must appear in `allowed_edits`. `validate_out` uses that list to explain, and permit,
the differences between Old and output text.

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
`id` fields and `style` names present in the skin, any document text. The schema uses
`additionalProperties: false` throughout.

## 6. Matching

A rulebook matches when its `fingerprint.roles` equals the document's collapsed role sequence,
with `+` roles allowed to repeat any number of times (at least once). Rules bind to roles, not to
positions or counts.

## 7. Versioning and status

- AI drafts start as `draft`, `created_by: "ai"`.
- Each chat revision creates version N+1, `created_by: "ai+chat"`.
- User approval of the **real output** (D4) sets `status: "approved"` on that version.
- The store only returns `approved` rulebooks for automatic lookups.
