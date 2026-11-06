# POC Story: ELA Packet Formatter

Scope of the POC: **two examples only**.

| | Example 1: known layout | Example 2: unknown layout |
|---|---|---|
| Input | Client sample `ELA Grade 4 Week 1 Old.docx` | A second `.docx` with a different structure (see Dependencies) |
| Rulebook | Hand-written, `approved` | Does not exist; drafted by the LLM from metadata only |
| Path | validate → fingerprint → hit → transform → validate → download | validate → fingerprint → miss → AI draft → placeholder preview → (chat) → approve → transform → validate → approve output → save → download |
| Reference | `#Week1_LevelD_ELA New.docx` | None; judged by the acceptance criteria below |

Design references: [DESIGN.md](DESIGN.md), [RULEBOOK_SPEC.md](RULEBOOK_SPEC.md).

---

## STORY ELA-1: Convert homework packets to the house style, including a layout the system has not seen

**As** a content editor, **I want** to upload a homework packet in my browser and get it back in the fixed
house style (header, footer, watermark, clean headings, about 30% fewer pages, nothing lost),
**so that** I do not have to reformat each packet by hand. **When** the layout is new, **I want** to
review a preview and give feedback before it is applied, and have the system remember the layout,
**without** any document text being sent to an AI service.

### Story-level acceptance criteria

1. **Example 1** (client sample) converts end to end with no AI call and no preview step, and the
   output opens in Word and LibreOffice.
2. **Example 2** (unknown layout) produces a drafted rulebook, shows a structure-only preview, accepts
   chat feedback, converts after approval, and is stored so that uploading the same layout again
   follows the Example 1 path.
3. Header, footer and watermark appear on every page of both outputs, with Level, Subject and Week
   taken from the upload form.
4. Corrupt, encrypted, macro-enabled or non-docx uploads are rejected with a plain-language message.
5. The output is validated automatically; a failing output is never offered for download.
6. A captured outbound request to the AI service contains none of the document's words.
7. Page reduction is reported for both outputs; a result below 30% is shown as a warning, not an error.

### Out of scope

Other subjects or levels beyond the form options, authentication, a database, per-level watermarks,
more than the two examples, production deployment.

### Dependencies

| Need | Owner | Blocks |
|---|---|---|
| Allowed-edit list (OPEN_QUESTIONS #1) | Client | T5, T8 |
| Second sample `.docx` with a different layout (see T0) | Us / Client | Example 2 |
| `OPENROUTER_API_KEY` and model name (or `AI_MOCK=1` for development) | You | T10 |
| LibreOffice installed (`soffice`) | Done on this machine | T8 |

---

## Working method (quick POC, test-first)

This is a quick POC: no hardening or reliability extras (see the scope cut in [DESIGN.md](DESIGN.md)).
Work is split into 8 pieces. For each piece: write failing tests, make them pass, commit, then start the next.

| Piece | Covers | Status |
|---|---|---|
| 1 | T1 open and validate input | Done (`561ed72`) |
| 2 | T2 fingerprint | Done (`6b07a1b`) |
| 3 | T3 rulebook schema (light) + T4 store | Done (`bf24fda`) |
| 4a | T5 header and footer values | Done (`2400959`) |
| 4b | T5 + T6 body builder, declared edits, output file for Example 1 | Done (`60bd28d`) |
| 5 | T7 output validation | Done (`d7d1e0f`) |
| 6 | T8 jobs and API for the known path | Done (`0b98171`) |
| 7a | T9 + T10 metadata builder, privacy tests, AI client (mock and OpenRouter) | Done (`5eef5c5`) |
| 7b | T11 + T12 placeholder preview, draft/preview/approve/chat flow | Done (`2585d97`) |
| 8a | T0 synthetic second example (generator script + `samples/second_example_suffixes.docx`) | Done (`4936d1a`) |
| 8b | T13 browser page + Playwright tests | Done (`24e40ca`) |
| 8c | T14 end-to-end tests, demo script, T15 docs update | Done, awaiting commit |

Decision: the second example (T0) is a **synthetic** packet we create. The client's allowed-edit list (B2)
is **guessed from the sample analysis** and marked as an assumption in the rulebook.

## Subtasks

Order follows the build plan in DESIGN.md section 13. Each subtask is done only when its acceptance criteria pass.

### T0: Prepare the second example (unknown layout)

Create or obtain a second packet that is clearly **not** in the first rulebook's role sequence.

**Acceptance criteria**
- The file is a valid `.docx` with the same kind of content (an ELA word-study packet) but a different
  structure, for example: different heading order, a table where the sample has a list, one section the
  sample does not have, or a different number of activities.
- It contains no real student or private data.
- `fingerprint` of this file does **not** match the sample's fingerprint (checked by a test).
- Stored under `samples/` with a one-line note on how it differs.

### T1: Package handling and input validation (`docx_parts.py`, `validate_in.py`)

**Acceptance criteria**
- Both example files validate as OK.
- Each of these is rejected with a plain-language message: wrong extension, a non-zip file, a truncated zip,
  a missing required part, malformed XML, an encrypted file, a macro-enabled file, an empty body.
- External relationships are recorded and not followed.
- Tests for every case above pass (`tests/test_validate_in.py`).
- Dropped for the POC: zip-bomb and size caps, XXE protection, zip-slip guard.

### T2: Fingerprint (`fingerprint.py`)

**Acceptance criteria**
- Every body block of both examples gets a role; blocks labelled `other` are below 10% of blocks
  (threshold to be revisited after the real run).
- The two examples produce different fingerprints.
- The same sample with 24 vs 30 word-list items, or a different number of practice rows, yields the same fingerprint.
- Changing only heading text does not change the hash.
- The fingerprint object contains no text.

### T3: Rulebook schema, light (`rulebook_schema.py`)

**Acceptance criteria**
- The hand-written rulebook for Example 1 validates.
- Rejected with a clear message: unknown operation, body font below `FONT_MIN_PT`, a margin below
  `MARGIN_MIN_IN`, a value outside its numeric range.
- An allowed-edit operation (`renumber`, `drop_label`, `collapse_repeated_blanks`, `reorder`) not listed in
  `allowed_edits` is rejected.
- Dropped for the POC: path, URL and script-like text checks.

### T4: Rulebook store and lifecycle (`rulebook_store.py`)

**Acceptance criteria**
- Saving writes a new `<id>.v<N>.json` and never overwrites an earlier version.
- Lookup returns only `approved` rulebooks that match the fingerprint; a `draft` is never returned by an automatic lookup.
- Promoting a draft to approved is recorded without losing the earlier versions.
- After Example 2 is approved, a second upload of the same file hits the stored rulebook (no AI call).

### T5: Rulebook for Example 1 and transform of header, footer and watermark (`transform.py`, part 1)

**Acceptance criteria**
- The output is built from `skin/template.docx`: header, footer, media, styles and numbering parts are
  byte-identical to the skin, except the replaced header/footer text.
- Level, Subject and Week from the form appear in the default header and footer exactly once each,
  also when Word has split the text across runs (tested with a split-run fixture).
- Header, footer and watermark show on every page of a rendered PDF of the output.
- Old's embedded fonts are not in the output package.

### T6: Transform body for Example 1 (`transform.py`, part 2)

**Acceptance criteria**
- Headings use the skin's heading style; the word list and sort table are laid out as the rulebook specifies.
- Every text-bearing paragraph and table cell of the Old file is either present verbatim or covered by a
  declared allowed edit (checked by T7).
- Tables, images and relationships in the output are intact (all relationship targets exist).
- The output opens in LibreOffice without a repair prompt, and in Word (manual check, one time).

### T7: Output validation (`validate_out.py`)

**Acceptance criteria**
- Valid zip, parseable XML, complete content types, all relationship targets present.
- Content rule (D2): for the Example 1 output, the report lists zero unexplained missing text; if one
  paragraph is deleted from the output in a test, the report fails and names that text.
- LibreOffice converts the output to PDF (plain subprocess timeout; no process-group kill or per-job profile).
- Old and new page counts and the percentage saved are reported, labelled approximate; below 30% is a
  warning, not a failure.
- A failing report prevents the download link from being offered.

### T8: Jobs and API for the known-layout path (`jobs.py`, `main.py`)

**Acceptance criteria**
- `POST /api/jobs` with Example 1 and valid form values returns a finished job; `output.docx` and
  `output.pdf` download successfully.
- Invalid form values (level not in K/A/B/C/D, week out of range) are rejected before any processing.
- Each job runs in its own directory.
- Dropped for the POC: TTL cleanup of old jobs, concurrency handling.
- Milestone: Example 1 converts end to end, with no AI call.

### T9: Metadata builder and privacy guard (`ai_client.py`, part 1)

**Acceptance criteria**
- The metadata contains roles, repeat counts, table dimensions, numeric formatting and allowlisted
  style identifiers only.
- Test: capture the exact request body for Example 2 and assert that no word from the document appears
  in it. This test fails if a heading's text or a non-allowlisted style name is added to the payload.
- The user's chat message is sent as typed; the UI shows the notice "Describe the layout problem.
  Do not paste document text."

### T10: LLM drafting and revision (`ai_client.py`, part 2)

**Acceptance criteria**
- With `AI_MOCK=1`, drafting returns a canned, schema-valid rulebook with no network call.
- With a real key, Example 2 returns a rulebook that passes the schema; invalid JSON or a schema
  failure shows a clear error and the user can retry.
- Dropped for the POC: automatic repair retry, backoff on 429/timeouts.
- A chat message such as "use 4 columns for the word list" produces version N+1 that reflects the
  change and still passes the schema; a request to go below the font floor is refused by the schema.

### T11: Placeholder preview (`preview.py`)

**Acceptance criteria**
- The preview for Example 2 shows header, footer and watermark bands and one labelled box per
  block (for example "Heading", "Table 3x3", "Word list x24").
- The preview HTML contains no document text (checked by the same word-list test as T9).
- After a chat revision the preview changes to reflect the new rulebook version.

### T12: Draft, preview approval and output approval flow (`main.py`, `rulebook_store.py`)

**Acceptance criteria**
- For an unknown layout, the job stops at `PREVIEW_PENDING` until the user approves.
- After preview approval the transform runs on the real file, and the user can view and download the
  real output.
- The rulebook is stored as `draft` after preview approval and promoted to `approved` only when the
  user clicks "Looks good" on the real output (D4).
- If the user instead sends chat feedback on the real output, a new version is created and the transform re-runs.
- Rejecting or abandoning leaves no `approved` rulebook behind.

### T13: Browser UI (`static/`)

**Acceptance criteria**
- Upload form with file, Level (K/A/B/C/D), Subject (ELA) and Week; validation errors are shown inline.
- Known layout: result step shows validation checks, page saving, download links, no preview step.
- Unknown layout: preview step, chat box with message history, an approve button; then the result step
  with the "Looks good, save this layout" button.
- A visible progress state while LibreOffice and the AI run; errors do not lose the upload.

### T14: End-to-end tests and demo script

**Acceptance criteria**
- Automated E2E for Example 1: upload, output validated, opens in LibreOffice, page saving reported.
- Automated E2E for Example 2 with `AI_MOCK=1`: draft, preview, chat revision, approve, output
  validated, rulebook saved; a second upload of the same file takes the known path.
- One manual run of Example 2 with the real OpenRouter key, recorded in `docs/DEMO.md` (model, date, result).
- The demo script in `docs/DEMO.md` can be followed by someone else in under 10 minutes.

### T15: Docs update

**Acceptance criteria**
- README quick start works from a clean clone.
- DESIGN.md and RULEBOOK_SPEC.md match the implemented operations, roles and floors.
- OPEN_QUESTIONS.md shows the client's answers, or what is still open.

---

## Definition of done (story)

- All subtask acceptance criteria met; `pytest` passes (LibreOffice tests included).
- Example 1 and Example 2 demonstrated end to end, once with the mocked AI and once with the real key.
- The privacy test passes on both examples.
- Known limitations are written down, including: one sample pair only, approximate LibreOffice page count,
  role heuristics tuned on two examples.

## Demo script (summary)

1. Upload the client sample, Level D, ELA, Week 1: result appears with checks and page saving; open the docx.
2. Upload the second example: preview with placeholders appears; send one chat instruction; preview updates.
3. Approve; view the real output; click "Looks good".
4. Upload the second example again: it converts immediately, with no preview and no AI call.
5. Show the captured AI request and point out that it contains structure only.

## Suggested estimates (rough, CC-assisted)

| Group | Subtasks | Estimate |
|---|---|---|
| Foundation | T0 to T4 | 1.5 to 2 days |
| Transform and validation | T5 to T7 | 2 to 3 days |
| API and known path | T8 | 0.5 day |
| AI and preview | T9 to T12 | 2 to 3 days |
| UI, E2E, docs | T13 to T15 | 1.5 to 2 days |
