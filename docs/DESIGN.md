# Design: ELA Packet Formatter (POC)

Status: scaffold stage. Decisions D1 to D6 come from the engineering review (see
[REVIEW_NOTES.md](REVIEW_NOTES.md)).

## POC scope cut (quick POC) - read this first

This is a quick proof of concept, not a production service. Where the rest of this document describes
hardening or reliability work, the table below overrides it. The point is to prove the flow
(validate, fingerprint, rulebook, transform, validate, AI draft with preview and chat, approve, save),
not to harden it.

| Kept (core to the POC) | Dropped for the POC (listed as known limitations) |
|---|---|
| Input validation: valid zip, required parts, XML parses, not encrypted or macro, non-empty | Zip-bomb caps, upload-size limits, XXE / `defusedxml`, zip-slip guard |
| Fingerprint, rulebook, draft/approved lifecycle, preview, chat revise | Closed-schema strictness beyond an op list and basic ranges; the font/margin floors become simple checks |
| Metadata-only AI payload and the test that no document word is sent (client's core rule) | Bounded backoff for 429/timeouts; automatic repair retry (one plain retry at most) |
| Output validation: opens, no content lost, page count | LibreOffice process-group kill and per-job profile; a plain subprocess timeout is enough |
| One working directory per job | TTL cleanup of old jobs, concurrency handling |
| `AI_MOCK=1` for development | Persistence beyond JSON files, auth, deployment |

Build order is in [POC_STORY.md](POC_STORY.md) (8 pieces, test-first, one commit each).

## 1. Problem

The client produces homework packets for levels K, A, B, C and D, about 30 packets per level
per year (about 150 a year). Today a packet arrives in a plain "Old" format and is converted to
the "New" house style by hand plus AI. The client wants a service that:

1. Adds a header, footer and watermark to every page.
2. Formats content better, especially headings.
3. Presents all content in a more space-efficient way (target: about 30% fewer pages).

## 2. Goals and non-goals

Goals
- A user uploads a `.docx` in a browser and gets the converted `.docx` back.
- Known layouts convert with no AI call.
- Unknown layouts get a rulebook drafted by an LLM from **structure metadata only**, reviewed by
  the user, then saved for reuse.
- The input and output files are validated (not corrupted, not missing content).

Non-goals (POC)
- Subjects other than ELA.
- Authentication, multi-tenant storage, a database.
- Editing document text. The LLM never sees or changes text.
- Per-level watermark images (one shared set).

## 3. Decision log

| # | Decision | Source |
|---|---|---|
| U1 | Level (K/A/B/C/D), Subject and Week come from an upload form | User |
| U2 | Same watermark and branding images for all levels | User |
| U3 | About 30% page reduction is a **warning**, not a hard failure; spacing has hard floors | User |
| U4 | ELA only | User |
| U5 | LLM via OpenRouter (OpenAI-compatible), key in `OPENROUTER_API_KEY` | User |
| U6 | Preview before applying a new rulebook is a **placeholder** (structure-only) preview | User |
| D1 | Keep the original, one-module-per-concern layout (about 12 files) | Review |
| D2 | "No content lost" = explicit **allowed-edit rules**, enforced by `validate_out` | Review |
| D3 | Fingerprint = ordered **block roles** with tolerance for counts, no text | Review |
| D4 | A new rulebook is **draft** until the user approves the real output; only approved rulebooks auto-apply | Review |
| D5 | Rulebook validated by a **closed schema with hard floors**; one automatic repair retry | Review |
| D6 | The New docx is the **template package**; header/footer/media/styles copied verbatim; body written with `lxml` | Review |
| A1 | Stack: Python 3.11+, FastAPI, `lxml`, `defusedxml`, `jsonschema`, `httpx`, plain HTML/JS | Assumed, unconfirmed |
| A2 | Rulebooks stored as JSON files on disk | Assumed, unconfirmed |

## 4. End-to-end flow

```
 Browser: pick file + Level + Subject + Week
    │ POST /api/jobs
    ▼
 validate_in ──fail──► error shown, nothing stored
    │ ok
    ▼
 fingerprint (block roles, local only)
    │
    ▼
 rulebook_store.lookup(fingerprint, status=approved)
    │ hit                                         │ miss
    │                                             ▼
    │                         ai_client.draft_rulebook(metadata only)
    │                                             │ JSON (untrusted)
    │                                             ▼
    │                         rulebook_schema.validate ──fail──► 1 repair retry, then error
    │                                             ▼
    │                         preview (placeholders) ◄──── chat feedback ──┐
    │                                             │ user: "OK"             │ revise
    │                                             ▼                        │
    │                         store rulebook as DRAFT ─────────────────────┘
    ▼◄────────────────────────────────────────────┘
 transform (skin + rulebook + form values)
    ▼
 validate_out ──fail──► error + diagnostics, output withheld
    ▼
 User sees real output (download + local rendered view)
    │ miss path only: "Looks good" ─► rulebook promoted to APPROVED
    │ not happy ─► chat ─► revise rulebook ─► re-run transform
    ▼
 download
```

Job states: `UPLOADED → VALIDATED → FINGERPRINTED → (RULEBOOK_DRAFTING → PREVIEW_PENDING →
PREVIEW_APPROVED)? → TRANSFORMED → OUTPUT_VALIDATED → DELIVERED`, plus `FAILED` with a reason.

## 5. Architecture

### 5.1 Modules (D1: original layout)

| Module | Responsibility |
|---|---|
| `main.py` | FastAPI routes, serves `static/`, request size limits |
| `config.py` | Env vars, size limits, floors, paths |
| `jobs.py` | Per-job temp directory, state machine, cleanup |
| `docx_parts.py` | Open a package safely (zip-bomb guard, `defusedxml`), list/read parts, write a new package. Shared by `validate_in`, `fingerprint`, `transform`, `validate_out` |
| `validate_in.py` | Input checks (section 7) |
| `fingerprint.py` | Document to ordered block roles plus a metadata record for the LLM (section 6) |
| `rulebook_schema.py` | Closed JSON Schema, hard floors, allowed-edit registry |
| `rulebook_store.py` | Read/write `rulebooks/*.json`, versions, status, lookup by fingerprint |
| `ai_client.py` | OpenRouter calls: draft and revise. Builds the metadata-only payload and asserts it is text-free |
| `preview.py` | Rulebook plus fingerprint to a placeholder preview (HTML) |
| `transform.py` | Apply rulebook onto the skin, produce the output `.docx` |
| `validate_out.py` | Output checks (section 8) |

### 5.2 Template package (D6)

`skin/template.docx` is the New sample. The transform:
- copies verbatim: `word/header{1,2,3}.xml`, `word/footer{1,2,3}.xml`, `word/media/*`, their
  `_rels`, `styles.xml`, `numbering.xml`, `theme`, `settings.xml`, `fontTable.xml`,
  `[Content_Types].xml`;
- replaces only the Level, Subject and Week text in `header2.xml` (default header, "Level D ... English")
  and `footer2.xml` (default footer, "Week 1 ... © 2016 - 2026 Matrix Square"). Replacement is at
  **paragraph level** because Word splits text across runs;
- generates a fresh `word/document.xml` from the Old content and the rulebook;
- does not carry over Old's embedded fonts (`word/fonts/*.odttf`, about 3 MB).

The sample's section has `headerReference` even/default/first and no `titlePg`. The transform
must preserve the section properties as they are, otherwise the watermark can disappear on some pages.

### 5.3 Why not `python-docx`

It cannot create drawings or watermarks and does not model the three header variants well.
We would patch XML anyway, so we work on XML directly and use one small helper (`docx_parts.py`).

## 6. Fingerprint and metadata (D3, privacy)

### 6.1 Block roles

The document body is parsed into an ordered list of blocks. Each block gets one **role** from a
closed set, based on style, position, formatting and shape, **never on the words**.

Initial role set (derived from the Old sample, to be tuned with more samples):

`title`, `subtitle`, `intro_text`, `definition_line`, `section_heading`, `subsection_heading`,
`word_list_item`, `directions`, `sort_table`, `practice_row`, `matching_item`, `build_item`,
`fill_blank_item`, `proofreading_block`, `check_up_item`, `writing_prompt`, `choice_item`,
`page_break`, `other`

### 6.2 Fingerprint

- Ordered role sequence, with consecutive repeats collapsed (`word_list_item x24` becomes `word_list_item+`).
- Repeatable roles are marked `+`, so 24 vs 30 words, or 6 vs 8 items, still match.
- An unknown or new role in the sequence is a **miss**.
- Stored as a stable hash of the collapsed sequence plus the sequence itself.

### 6.3 Metadata sent to the LLM

Allowed: role sequence, repeat counts (as numbers), table row/column counts, paragraph style
IDs (allowlisted names or a hash), numeric formatting (font size, spacing, indent), presence of
images/headers/footers, page-break positions.

Not allowed: any paragraph or run text, heading text, table cell text, filenames, document
properties, author/company fields, style *names* that are not on the allowlist.

Placeholders for shape only, for example `[TEXT len=14]` or `[TABLE 3x3]`.

`ai_client.build_payload()` asserts the final payload does not contain any word from the
document (tested, see section 11). The chat message from the user is sent as typed, with a UI
notice: "Describe the layout problem. Do not paste document text."

## 7. Input validation (`validate_in`)

| Check | Reject when |
|---|---|
| Extension and content type | Not `.docx`, or content type mismatch |
| Size | Over `MAX_UPLOAD_MB` |
| Zip integrity | Not a zip, truncated, CRC errors |
| Zip bomb | Uncompressed size over `MAX_UNCOMPRESSED_MB`, too many entries, high ratio |
| Required parts | Missing `[Content_Types].xml`, `_rels/.rels`, `word/document.xml` |
| XML well-formed | Any part fails to parse (`defusedxml`, no entities, no external loads) |
| Encryption | Encrypted package (`EncryptedPackage` / no readable zip) |
| Macros | `vbaProject.bin` or macro-enabled content type |
| External links | `TargetMode="External"` relationships are recorded and dropped, not followed |
| Empty body | No text-bearing paragraph |

Output: a result object with `ok`, `errors[]` and `warnings[]`; the user sees plain-language messages.

## 8. Output validation (`validate_out`)

1. Valid zip, all parts parse, every relationship target exists, content types complete.
2. Header and footer present on every section reference; watermark media present and referenced.
3. **Content rules (D2):** every text-bearing paragraph and table cell of the Old document is either
   present verbatim in the output, or is covered by a named allowed-edit rule that the rulebook
   declares (for example `drop_label` for "Directions:"). Anything else fails and lists the missing text.
4. Tables, images and lists: counts match what the rulebook expects.
5. LibreOffice opens and converts to PDF within `LO_TIMEOUT_S`; PDF page count is read.
6. Page saving: `(old_pages - new_pages) / old_pages` is reported. Below `PAGE_REDUCTION_TARGET`
   (30%) is a **warning**. The count is labelled **approximate**, because the Old file reports Word's
   page count (14) and LibreOffice paginates differently.
7. Form values appear in the header and footer exactly once.

## 9. Rulebook lifecycle (D4, D5)

```
 (AI draft) ─► schema ok? ─► DRAFT ─► user approves real output ─► APPROVED
                 │ no                      │ chat feedback
                 ▼                         ▼
          1 repair retry            new version (v+1), re-run
```

- Only `APPROVED` rulebooks are auto-applied for future uploads.
- A `DRAFT` is applied only to the job that created it.
- Every revision is a new version file; old versions stay on disk for rollback.
- The hand-written first rulebook is committed as `approved`.

See [RULEBOOK_SPEC.md](RULEBOOK_SPEC.md).

## 10. HTTP API

| Method and path | Purpose |
|---|---|
| `POST /api/jobs` | Multipart: file, level, subject, week. Runs validation and fingerprint. Returns `job_id`, state, and either `rulebook_id` (hit) or a drafted rulebook (miss) |
| `GET /api/jobs/{id}` | State, validation messages, warnings |
| `POST /api/jobs/{id}/retry` | Try the AI draft again after it failed (the upload is kept) |
| `GET /api/jobs/{id}/preview` | Placeholder preview HTML for a drafted rulebook |
| `POST /api/jobs/{id}/preview/approve` | Approve the preview; run the transform |
| `POST /api/jobs/{id}/chat` | Body `{message}`. Revises the rulebook; returns a new preview |
| `POST /api/jobs/{id}/output/approve` | Promote DRAFT to APPROVED |
| `GET /api/jobs/{id}/output.docx` | Download |
| `GET /api/jobs/{id}/output.pdf` | LibreOffice render for viewing |
| `GET /healthz` | Liveness |

## 11. Failure modes

| Failure | Handling |
|---|---|
| OpenRouter timeout or 429 | Bounded retry with backoff; then a clear message; the upload is kept |
| LLM returns invalid JSON or fails the schema | One repair retry with the exact validator error; then fail |
| LibreOffice hangs | Subprocess timeout, kill process group, per-job profile dir (`-env:UserInstallation`) |
| Concurrent uploads | Per-job directory under `JOBS_DIR`; no shared mutable state |
| Zip bomb, XXE | Caps in `docx_parts`; `defusedxml` |
| Rulebook asks for a font below floor | Schema rejects before preview |
| Word splits "Level D" across runs | Replacement at paragraph level; test with split runs |
| Job directory growth | TTL cleanup (`JOB_TTL_HOURS`) |

## 12. Test plan

Framework: `pytest`. LibreOffice is the integration oracle.

| Area | Must test |
|---|---|
| `validate_in` | valid; not a zip; truncated; bad XML; encrypted; macro; zip bomb; oversize |
| `fingerprint` | same roles with different counts hit; a new role is a miss; heading text change leaves hash unchanged |
| `rulebook_schema` | rejects unknown op; font below floor; any path, URL or code-like string |
| `transform` | header/footer values replaced (including split runs); every Old paragraph accounted for; tables, images, rels intact |
| `validate_out` | detects dropped content; accepts allowed edits |
| **Privacy (critical)** | capture the exact HTTP payload to OpenRouter; assert it contains none of the document's words |
| **Fidelity (critical)** | Old sample to output passes `validate_out` using the committed rulebook |
| E2E | upload to output opens in LibreOffice; page count reported |
| LLM eval | draft prompt returns schema-valid JSON on 3 sample structures |

Avoid snapshot tests of full `document.xml`; they break on harmless changes.

## 13. Build plan

1. `docx_parts` and `validate_in` (+ tests).
2. `fingerprint` (+ tests on the Old sample).
3. `rulebook_schema` and the hand-written `rulebooks/ela_prefix_spelling.v1.json`.
4. `transform` against the template package; header/footer/watermark first, then body.
5. `validate_out` (+ fidelity test).
6. `rulebook_store`, `jobs`, API routes for the known-template path. **Milestone: Old sample converts end to end.**
7. `ai_client` (with a mock mode), `preview`, chat loop, draft/approve flow.
8. UI polish, TTL cleanup, docs.

## 14. Risks

| Risk | Mitigation |
|---|---|
| One sample pair only; role heuristics may overfit | Get 2 to 3 more pairs before finalising roles (see OPEN_QUESTIONS) |
| New sample contains manual content edits | D2 allowed-edit rules; client confirms the list |
| Page savings partly from content cuts, not spacing | Report both; the rulebook declares which edits cause savings |
| LibreOffice vs Word pagination | Label LO page count as approximate |
| Prompt injection via style names or chat | Allowlisted style names, closed schema, no execution of AI output |

## 15. Configuration

See `.env.example`. Key values: `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `MAX_UPLOAD_MB`,
`MAX_UNCOMPRESSED_MB`, `LO_TIMEOUT_S`, `PAGE_REDUCTION_TARGET`, `FONT_MIN_PT`, `MARGIN_MIN_IN`,
`JOBS_DIR`, `RULEBOOKS_DIR`, `JOB_TTL_HOURS`, `AI_MOCK`.
