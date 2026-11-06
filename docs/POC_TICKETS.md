# POC Tickets (Jira-ready)

One block per ticket. Copy a block into Jira, or tell Claude the project key to create them.
Source of truth for detail: [POC_STORY.md](POC_STORY.md). Blockers: [POC_BLOCKERS.md](POC_BLOCKERS.md).

Suggested labels: `poc`, `ela`, `docx`. Types: Story (ELA-1), Sub-task (T0 to T15).

---

## ELA-1 (Story): Convert homework packets to the house style, including an unseen layout

**Description**
As a content editor, I want to upload a homework packet in my browser and get it back in the fixed
house style (header, footer, watermark, clean headings, about 30% fewer pages, nothing lost), so that I
do not have to reformat each packet by hand. When the layout is new, I want to review a preview and give
feedback before it is applied, and have the system remember the layout, without any document text being
sent to an AI service.

**Scope:** two examples. Example 1 is the client sample (known layout, hand-written rulebook).
Example 2 is a structurally different packet (unknown layout, LLM-drafted rulebook).

**Acceptance criteria**
- [ ] Example 1 converts end to end with no AI call and no preview; the output opens in Word and LibreOffice.
- [ ] Example 2 produces a drafted rulebook, a structure-only preview, accepts chat feedback, converts after approval, and is stored so the same layout takes the Example 1 path next time.
- [ ] Header, footer and watermark appear on every page of both outputs; Level, Subject and Week come from the form.
- [ ] Corrupt, encrypted, macro-enabled or non-docx uploads are rejected with a plain-language message.
- [ ] Output is validated automatically; a failing output is never offered for download.
- [ ] A captured outbound AI request contains none of the document's words.
- [ ] Page reduction is reported for both outputs; below 30% is a warning, not an error.

**Out of scope:** other subjects, authentication, database, per-level watermarks, more than two examples, deployment.
**Blocked by:** B1, B2, B3 (see POC_BLOCKERS.md)

---

## ELA-1-T0 (Sub-task): Prepare the second example (unknown layout)

**Acceptance criteria**
- [ ] Valid `.docx`, same kind of content (ELA word-study packet), different structure (heading order, table vs list, extra section or different activity count).
- [ ] No real student or private data.
- [ ] Its fingerprint does not match the sample's fingerprint (test).
- [ ] Stored under `samples/` with a one-line note on how it differs.

**Blocked by:** B1

## ELA-1-T1 (Sub-task): Package handling and input validation

Files: `docx_parts.py`, `validate_in.py`

**Acceptance criteria**
- [ ] Both examples validate as OK.
- [ ] Rejected with a specific plain-language message and nothing stored: non-zip, truncated zip, malformed XML, encrypted, macro-enabled, over `MAX_UPLOAD_MB`, zip exceeding uncompressed-size or entry caps.
- [ ] XML with an external entity is parsed without reading local files or the network.
- [ ] External relationships are recorded, not followed.
- [ ] All cases covered by tests in `tests/test_validate_in.py`.

## ELA-1-T2 (Sub-task): Fingerprint

Files: `fingerprint.py`

**Acceptance criteria**
- [ ] Every body block of both examples gets a role; `other` is below 10% of blocks.
- [ ] The two examples produce different fingerprints.
- [ ] 24 vs 30 word-list items, or a different number of practice rows, give the same fingerprint.
- [ ] Changing only heading text does not change the hash.
- [ ] The fingerprint object contains no text.

## ELA-1-T3 (Sub-task): Rulebook schema and hard floors

Files: `rulebook_schema.py`

**Acceptance criteria**
- [ ] The hand-written Example 1 rulebook validates.
- [ ] Rejected with a precise message: unknown op, font below `FONT_MIN_PT`, margin below `MARGIN_MIN_IN`, out-of-range value, non-`skin/` path, URL, script-like text.
- [ ] An allowed-edit op not listed in `allowed_edits` is rejected.
- [ ] Error messages are structured enough to feed back to the LLM for the repair retry.

**Blocked by:** B5 (final floor values; defaults usable meanwhile)

## ELA-1-T4 (Sub-task): Rulebook store and lifecycle

Files: `rulebook_store.py`

**Acceptance criteria**
- [ ] Saving writes a new `<id>.v<N>.json`; earlier versions are never overwritten.
- [ ] Automatic lookup returns only `approved` rulebooks that match the fingerprint; never a `draft`.
- [ ] Promotion draft to approved is recorded without losing earlier versions.
- [ ] After Example 2 is approved, a second upload of the same file hits the stored rulebook (no AI call).

## ELA-1-T5 (Sub-task): Example 1 rulebook; header, footer and watermark in the transform

Files: `transform.py` (part 1), `rulebooks/`

**Acceptance criteria**
- [ ] Output is built from `skin/template.docx`; header, footer, media, styles and numbering parts are byte-identical to the skin except the replaced header/footer text.
- [ ] Level, Subject and Week appear in the default header and footer exactly once each, also when text is split across runs (split-run fixture).
- [ ] Header, footer and watermark show on every page of a rendered PDF.
- [ ] Old's embedded fonts are not in the output package.

**Blocked by:** B2, B6

## ELA-1-T6 (Sub-task): Transform the body for Example 1

Files: `transform.py` (part 2)

**Acceptance criteria**
- [ ] Headings use the skin's heading style; word list and sort table are laid out as the rulebook specifies.
- [ ] Every text-bearing paragraph and table cell of the Old file is present verbatim or covered by a declared allowed edit (checked by T7).
- [ ] Tables, images and relationships are intact (all relationship targets exist).
- [ ] Output opens in LibreOffice without a repair prompt, and in Word (manual check, B8).

**Blocked by:** B2

## ELA-1-T7 (Sub-task): Output validation

Files: `validate_out.py`

**Acceptance criteria**
- [ ] Valid zip, parseable XML, complete content types, all relationship targets present.
- [ ] Example 1 output: zero unexplained missing text; deleting one paragraph in a test makes the report fail and name that text.
- [ ] LibreOffice converts to PDF within `LO_TIMEOUT_S`; a hanging conversion is killed and reported as failure.
- [ ] Old and new page counts and percentage saved are reported (labelled approximate); below 30% is a warning.
- [ ] A failing report prevents the download link from being offered.

**Blocked by:** B2

## ELA-1-T8 (Sub-task): Jobs and API for the known-layout path

Files: `jobs.py`, `main.py`

**Acceptance criteria**
- [ ] `POST /api/jobs` with Example 1 and valid form values returns a finished job; `output.docx` and `output.pdf` download.
- [ ] Invalid form values (level not in K/A/B/C/D, week out of range) are rejected before processing.
- [ ] Each job has its own directory; simultaneous uploads do not interfere.
- [ ] Expired job directories are removed after `JOB_TTL_HOURS`.
- [ ] Milestone: Example 1 converts end to end with no AI call.

## ELA-1-T9 (Sub-task): Metadata builder and privacy guard

Files: `ai_client.py` (part 1)

**Acceptance criteria**
- [ ] Metadata has roles, repeat counts, table dimensions, numeric formatting and allowlisted style ids only.
- [ ] Test captures the exact request body for Example 2 and asserts no word from the document appears; it fails if heading text or a non-allowlisted style name is added.
- [ ] User chat text is sent as typed; the UI shows "Describe the layout problem. Do not paste document text."

**Blocked by:** B1

## ELA-1-T10 (Sub-task): LLM drafting and revision

Files: `ai_client.py` (part 2)

**Acceptance criteria**
- [ ] With `AI_MOCK=1`, drafting returns a canned, schema-valid rulebook with no network call.
- [ ] With a real key, Example 2 returns a schema-valid rulebook; invalid JSON or a schema failure triggers exactly one repair retry with the validator's errors, then a clear error.
- [ ] 429 or timeout is retried with bounded backoff; the uploaded file is kept for retry.
- [ ] A chat message ("use 4 columns for the word list") produces version N+1 reflecting it and still passing the schema; a request below the font floor is refused.

**Blocked by:** B1, B3 (real run only)

## ELA-1-T11 (Sub-task): Placeholder preview

Files: `preview.py`

**Acceptance criteria**
- [ ] Preview for Example 2 shows header, footer and watermark bands and one labelled box per block ("Heading", "Table 3x3", "Word list x24").
- [ ] Preview HTML contains no document text (same word-list test as T9).
- [ ] After a chat revision, the preview reflects the new rulebook version.

**Blocked by:** B1

## ELA-1-T12 (Sub-task): Draft, preview approval and output approval flow

Files: `main.py`, `rulebook_store.py`

**Acceptance criteria**
- [ ] An unknown layout stops at `PREVIEW_PENDING` until the user approves.
- [ ] After preview approval the transform runs on the real file; the user can view and download the real output.
- [ ] The rulebook is stored as `draft` after preview approval and promoted to `approved` only when the user clicks "Looks good" on the real output.
- [ ] Chat feedback on the real output creates a new version and re-runs the transform.
- [ ] Rejecting or abandoning leaves no `approved` rulebook behind.

**Blocked by:** B1

## ELA-1-T13 (Sub-task): Browser UI

Files: `app/static/`

**Acceptance criteria**
- [ ] Upload form with file, Level (K/A/B/C/D), Subject (ELA) and Week; validation errors inline.
- [ ] Known layout: result step with validation checks, page saving and download links; no preview step.
- [ ] Unknown layout: preview step, chat box with history and approve button; then the result step with "Looks good, save this layout".
- [ ] Progress state while LibreOffice and the AI run; errors do not lose the upload.

## ELA-1-T14 (Sub-task): End-to-end tests and demo script

Files: `tests/`, `docs/DEMO.md`

**Acceptance criteria**
- [ ] Automated E2E, Example 1: upload, output validated, opens in LibreOffice, page saving reported.
- [ ] Automated E2E, Example 2 with `AI_MOCK=1`: draft, preview, chat revision, approve, output validated, rulebook saved; second upload takes the known path.
- [ ] One manual run of Example 2 with the real OpenRouter key recorded in `docs/DEMO.md` (model, date, result).
- [ ] Someone else can follow the demo script in under 10 minutes.

**Blocked by:** B1, B3 (real run)

## ELA-1-T15 (Sub-task): Docs update

**Acceptance criteria**
- [ ] README quick start works from a clean clone.
- [ ] DESIGN.md and RULEBOOK_SPEC.md match the implemented operations, roles and floors.
- [ ] OPEN_QUESTIONS.md shows the client's answers or what is still open.

---

## Estimates (rough, CC-assisted)

| Group | Tickets | Estimate |
|---|---|---|
| Foundation | T0 to T4 | 1.5 to 2 days |
| Transform and validation | T5 to T7 | 2 to 3 days |
| API and known path | T8 | 0.5 day |
| AI and preview | T9 to T12 | 2 to 3 days |
| UI, E2E, docs | T13 to T15 | 1.5 to 2 days |
