# Design: ELA Packet Formatter (POC)

Status: **POC built** in 8 test-first pieces (see [POC_STORY.md](POC_STORY.md)); this document describes
what exists, and marks what was cut. Decisions D1 to D6 come from the engineering review (see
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

**Added since, for client demos** (this overrides the table and later "not handled" notes): upload and unpacked
size limits, entry-count limit, no XML entities or DOCTYPEs, deletion of jobs after `JOB_TTL_HOURS`, and a
container image. **Added for production:** individual accounts, an admin page and packet history in SQLite (see
Accounts in the README), and a line of work (`app/worker.py`): a request answers at once with `working` set, the
page asks again until it is null, one action at a time per packet, and after a crash or restart the packet goes back
to how it was, with a `notice`. A busy AI service is asked once more.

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
| U3 | About 30% page reduction is a goal, not a hard failure, and since December 2026 not shown to users; spacing has hard floors | User |
| U4 | ~~ELA only~~ Subject is typed freely (ELA and earlier subjects are suggested) and shown in the header exactly as typed; ELA is no longer shown as "English" | User |
| U5 | LLM via OpenRouter (OpenAI-compatible), key in `OPENROUTER_API_KEY` | User |
| U6 | ~~Preview before applying a new rulebook is a **placeholder** (structure-only) preview~~ Since December 2026 a new layout is converted at once, and the user compares the real pages side by side: one review instead of two | User, client |
| U7 | No technical details on the pages people see; nothing but the file is asked for at upload; the watermark is chosen on the finished document | Client |
| D1 | Keep the original, one-module-per-concern layout (about 12 files) | Review |
| D2 | "No content lost" = explicit **allowed-edit rules**, enforced by `validate_out` | Review |
| D3 | Fingerprint = ordered **block roles** with tolerance for counts, no text | Review |
| D4 | A new rulebook is **draft** until the user approves the real output; only approved rulebooks auto-apply | Review |
| D5 | Rulebook validated by a **closed schema with hard floors**. The model proposes only layout, allowed edits and rules; we build the rest. (Automatic repair retry: cut for the POC) | Review |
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
    │                         planner.draft_rulebook(metadata only), by rules, no AI
    │                                             ▼
    │                         rulebook_schema.validate ──fail──► clear error, upload kept, "Try again"
    │                                             ▼
    │                         draft kept in the job
    ▼◄────────────────────────────────────────────┘
 transform (skin + rulebook + form values) ◄──────────────────────────────┐
    ▼                                                                      │
 validate_out ──fail──► error + diagnostics, output withheld              │
    ▼                                                                      │
 miss path only: the user compares the pages, before and after            │
    │ "Approve" ─► rulebook saved as APPROVED                              │
    │ not happy ─► chat ─► revise the draft ───────────────────────────────┤
    ▼                                                                      │
 finished: download as Word or PDF                                        │
    │ another watermark, level, subject or week ───────────────────────────┘
```

Job states: `UPLOADED → VALIDATED → FINGERPRINTED → (RULEBOOK_DRAFTING)? → TRANSFORMED → OUTPUT_VALIDATED →
DELIVERED`, plus `FAILED` with a reason, and `REJECTED` when the person does not want a new layout. `PREVIEW_PENDING` and
`PREVIEW_APPROVED` are from before December 2026: such a packet offers "Try again".

## 5. Architecture

### 5.0 The parts

It is not decided yet whether the client gets a website, a container or a program for Windows. So the app is made of
independent parts, and only the last line differs between the three. A part uses only the parts named in the last
column. `tests/test_parts.py` holds the list of files of each part and fails when one reaches into a part it should not.

| Part | What it does | Uses |
|---|---|---|
| Engine | Reads, plans, converts and checks Word files: a file in, a file and a report out | - |
| Page maker (`page_maker/`) | Makes PDFs with Word or LibreOffice, and pictures of their pages | - |
| Storage | Jobs, layouts, people, history, backups. The only part with database commands | Engine |
| Work | One document from upload to approval, and the line of documents that wait | The three above |
| Server | Web addresses, sign-in, health check | All above |
| Screens (`static/`) | What people see. Knows only the web addresses in section 10 | - |
| Start | **Website and container:** `uvicorn app.main:app` (`Dockerfile`, `deploy/`). **Windows:** `desktop.py` | Server |

All of them read their settings from `config.py`. Another program for the PDFs is one more file in `page_maker/`; another
database changes only the storage part.

### 5.1 Modules (D1: original layout)

| Module | Responsibility |
|---|---|
| `main.py` | FastAPI routes (thin), serves `static/`; maps pipeline errors to HTTP (400, 404, 409, 422) |
| `config.py` | Env vars, floors, paths, switches (`CHECK_PAGES`, `AI_MOCK`) |
| `jobs.py` | One directory per upload; state saved as `job.json` (no cleanup in the POC) |
| `pipeline.py` | **Orchestration** of one upload: validate, fingerprint, lookup or new plan, convert, validate output, chat/approve, later changes of watermark and header. The only place a rulebook is promoted |
| `docx_parts.py` | Open a package, read/write parts (`open_package`, `read_parts`, `write_package`). Shared by every other module |
| `validate_in.py` | Input checks (section 7) |
| `fingerprint.py` | Document to ordered block roles and a hash (section 6) |
| `edits.py` | The three content edits as pure text rules; shared by `transform` and `validate_out` so they cannot disagree |
| `rulebook_schema.py` | Rulebook validation: closed keys, ranges, floors, allowed-edit registry |
| `rulebook_store.py` | `rulebooks/<id>.v<N>.json` files, never edited; status via a sidecar file; lookup by fingerprint |
| `roles.py` | What each line is (section 6.1), only by rules |
| `planner.py` | Plans a new layout by rules, and changes it as the user asks: with the AI if there is a key, else by rules |
| `ai_client.py` | Metadata builder, rulebook envelope, OpenRouter call for a change. The model never builds the envelope |
| `describe.py` | A rulebook in words, and what a change made different (no document text) |
| `page_maker/` | A Word file to PDF, with Word or LibreOffice; counts the pages of a PDF and draws them |
| `pages.py` | The before and after pages of a job: has both PDFs made and counted, and a page drawn when someone looks at it |
| `header.py`, `brand.py` | Level, subject and week for an upload that does not say them; the client's logo and watermark from the skin |
| `transform.py` | Header/footer values, body builder, declared edits; writes the output `.docx` from the skin |
| `validate_out.py` | Output checks (section 8), except the page counts |
| `desktop.py` | Starts the server and its pages as a program on one computer (docs/WINDOWS.md) |
| `scripts/make_second_example.py` | Generates the synthetic Example 2 packet in `samples/` |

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
closed set, by the rules in `app/roles.py`: from its style, position, formatting and shape, compared with the size of
the ordinary text of the same document. Of the words only the label "Directions:" and the way a line is numbered count.

The role set was cut down to **shape-only** roles after inspecting the sample (the first draft had 19
content-flavoured roles such as `matching_item`, which can only be told apart by reading text):

| Role | Detected from |
|---|---|
| `title` | Word's Title or Heading 1 at the start, or the largest bold line there. Up to two short lines, such as a name, may stand above it |
| `section_heading` | Heading 1, also through a style of their own; or a short bold line at least 2 pt larger than the text |
| `subsection_heading` | Heading 2 to 9; a smaller size of heading; or a short bold line in the size of the text that stands alone and is no sentence, label or repeated word |
| `directions` | starts with "Directions:" or "Instructions:" in any size, or looks like the lines that do |
| `numbered_item` | numbered by Word, or starts like `12.`, `3)`, `(3)`, `3:`, `#3`, `Q3.` (repeatable). `A.` and `a)` are answers to choose from, so ordinary text |
| `plain_text` | any other paragraph (repeatable) |
| `table_<N>col` | a table with N columns (rows are ignored) |
| `image`, `page_break` | a paragraph holding a drawing or a page break; a numbered line with a picture in it stays `numbered_item` |
| `other` | a table wider than 12 columns |

Blank paragraphs produce no block. Looking at a paragraph's first characters to spot a number happens
locally; only the role name is kept.

### 6.2 Fingerprint

- Ordered role sequence. Consecutive repeatable roles collapse to `role+` (a single item is also
  `role+`), so 24 vs 30 words, or 6 vs 8 items, give the same fingerprint (D3).
- A repeating **pair** of repeatable entries (a question plus its answer lines, repeated) collapses to
  one `[a+/b+]+` entry. Headings are never collapsed, so two sections stay two sections.
- Matching is **equality** of the collapsed sequences. Any difference is a miss.
- Stored as the sequence plus its SHA-256. The sample reduces from 174 blocks to 51 entries.

### 6.3 Metadata sent to the LLM

It is sent only when a user writes a change in the box and a key is set. New layouts are planned here, without an AI.

`ai_client.build_metadata()` returns only: the role sequence and counts per role, table sizes
(`rows`, `columns`), the font sizes found per role, the style ids that are on a fixed allow-list
(`Normal`, `Heading1`, `Heading2`, `Title`, `Subtitle`), the allowed operations and floors, and the
fingerprint hash. Nothing else.

Never sent: paragraph, heading or cell text, filenames, document properties (title, author, company),
style *names* off the allow-list.

Proven by tests: (1) a **whitelist** test, every word in the metadata is from the code's own vocabulary;
(2) the exact outgoing HTTP request is captured and contains no document word (`tests/test_privacy.py`,
`tests/test_ai_client.py`, `tests/test_e2e.py`, including a canary showing the check detects a leak);
(3) the system prompt is identical for every document. The chat message is sent as typed, and the UI
says: "Describe the layout problem. Do not paste document text."

## 7. Input validation (`validate_in`)

| Check | Reject when | Built? |
|---|---|---|
| Extension | Not `.docx` | yes |
| Zip integrity | Not a zip, truncated, CRC errors | yes |
| Required parts | Missing `[Content_Types].xml`, `_rels/.rels`, `word/document.xml` | yes |
| XML well-formed | Any part fails to parse (message names the part) | yes (plain lxml parsing) |
| Encryption | Password-protected Office file (OLE signature) | yes |
| Macros | `word/vbaProject.bin` present | yes (filename only) |
| External links | `TargetMode="External"` relationships are recorded, not followed | yes |
| Empty body | No text and no image in the body | yes |
| Size, zip bomb, XML entities (XXE), zip-slip | | **cut for the POC**: do not expose to untrusted users |

Output: an `InputReport` with `ok`, `errors[]`, `warnings[]` and `external_links[]`; the user sees
plain-language messages.

## 8. Output validation (`validate_out`)

1. `check_package`: valid zip, all parts parse, every internal relationship target exists, every part
   has a content type.
2. `check_header_footer`: the **default** header and footer are resolved through the page setup and
   relationships (they are the ones every page uses); Level, subject label and Week each appear exactly
   once with the form's values; the default header still holds the watermark/logo images.
3. `check_structure`: the output has at least as many tables and images as the Old. `check_tables` (`tables.py`): each
   table of the Old is in the output with the same rows, columns, merged cells and text in each cell, in the same order.
   Tables that the layout adds for questions side by side are passed over; a table may only get narrower.
4. **Content rule (D2), `missing_old_text`:** each Old paragraph or table cell must appear in the output
   verbatim, or as a form a *declared* edit can produce (`edits.apply_edits`, all subsets of the applied
   edits). Each output line accounts for one Old line, so deleting one of two identical lines is caught.
   Failures list the missing text. `check_order` then refuses text that is added or in another order.
   Automatic numbers, pictures, link addresses and notes are each compared with the Old too (`check_lists`,
   `check_pictures`, `check_links`, `check_notes`).
5. After these checks, `pages.py` has the page maker convert both files to PDF (time limit `LO_TIMEOUT_S`; the program
   and what it started are ended on a hang); page counts are read from the PDFs, and the pages people compare are made
   from them. The PDF of the original is kept (`work/before.pdf`), so later rounds convert only the result.
   `CHECK_PAGES=0` skips this step.
6. Page saving: `1 - new/old`, **approximate** (LibreOffice paginates differently from Word). It is in the report. The
   target (`PAGE_REDUCTION_TARGET`, 30%) is ours, not the user's: only `scripts/check_packets.py` mentions it.

What was changed to make things fit (a picture made smaller, a table narrowed) is in the report only. What a person
should look at, such as a floating text box that may cover text, is also shown with the result, as a neutral note.

There is a report (`report_page.py`), offered in the page only when a packet failed, as the client wants no technical
details; `GET /api/jobs/{id}/report.html` has it for every packet: its id, the time, the version of the app
(`config.VERSION`), each check with its result, how much of everything is in the original and in the result, page counts,
what to look at, and how many lines the declared edits changed. **It has no text of the packet in it**, only the name of
the file, so its owner can send it to whoever looks into a problem. The missing text itself is only in `job.json`, and in
the table that `scripts/check_packets.py` writes.

A failing report means the output file is deleted and never offered. Measured on the samples: Example 1
14 to 7 pages (about 50%), Example 2 5 to 3 pages (about 40%).

## 9. Rulebook lifecycle (D4, D5)

```
 (new plan) ─► valid? ─► kept in the job, converted ─► user approves the pages ─► saved as APPROVED
                 │ no                 ▲        │ chat
                 ▼                    └────────┘ new draft, converted again
          error, "Try again"
```

- Only `APPROVED` rulebooks are auto-applied for future uploads (`lookup_approved`).
- A draft is stored and promoted **only** by `pipeline.approve_output`. An abandoned job leaves no file behind.
- An admin can give a layout a name (table `layout_names`). Without one it is "Layout 2". The Manage page draws a small page
  from the block roles; no picture of a real page is kept, as that would be a packet's text for ever.
- Files are `<id>.v<N>.json` and are never edited. Promotion writes a sidecar `<id>.v<N>.status.json`
  whose status overrides the one inside the file.
- The newest approved version is used. An admin can go back to an earlier one on the Manage page: `<id>.use` then holds
  its number, and no version file changes. Approving a new version, or choosing the newest, removes `<id>.use`.
  `<id>.off` means the layout is switched off; choosing a version switches it on again.
- Who approved, rejected or switched a layout, or went back to an earlier version, and when, is recorded in `var/app.db` (`app/audit.py`), without names of
  files or text. The record is kept for good and is part of the backup.
- A second job for the same layout gets the next free version number.
- The rulebook id of an AI draft is `layout_` plus the first 8 characters of the fingerprint hash.
- The hand-written first rulebook is committed as `approved`.

See [RULEBOOK_SPEC.md](RULEBOOK_SPEC.md).

## 10. HTTP API

| Method and path | Purpose |
|---|---|
| `POST /api/jobs` | Multipart: file, and optionally level, subject, week (else see `header.py`) and watermark (`default`, `custom` or `none`) with watermark_image (PNG/JPEG, for `custom`). Runs validation and fingerprint. Returns `job_id`, state, and either `rulebook_id` (hit) or a drafted rulebook (miss) |
| `GET /api/jobs/{id}` | State, validation messages, warnings |
| `POST /api/jobs/{id}/retry` | Plan the layout again, or convert again, after it stopped (the upload is kept) |
| `DELETE /api/jobs/{id}` | The owner deletes the files and the line in the list; 409 while the document is being worked on |
| `GET /api/jobs/{id}/pages/{before or after}/{n}.jpg` | A picture of a page. `?size=small` is for lists, and does not count as using the packet |
| `POST /api/jobs/{id}/chat` | Body `{message}`. Revises the draft of a layout that is being reviewed, and converts again |
| `POST /api/jobs/{id}/output/approve` | Save the layout as APPROVED |
| `POST /api/jobs/{id}/details` | Multipart, all optional: level, subject, week, watermark, watermark_image. Converts a finished packet again; if that fails, the earlier result stays |
| `POST /api/jobs/{id}/reject` | No to a new layout. The result is deleted, the upload stays; `retry` plans it again |
| `GET /api/jobs/{id}/output.docx` | Download |
| `GET /api/jobs/{id}/output.pdf` | LibreOffice render for viewing |
| `GET /api/jobs/{id}/report.html` | The validation report to download, also for a packet that failed |
| `POST /api/sign-in`, `POST /api/sign-out`, `GET /api/me`, `POST /api/password` | Session cookie and own password |
| `GET /api/packets` | The person's own packet history |
| `GET /api/batches/{batch}` | The packets the person uploaded together, with status. The page makes up the random id and sends it as `batch` with each `POST /api/jobs` |
| `GET /api/batches/{batch}/packets.zip` | The Word files of that batch that are ready |
| `GET`, `POST /api/admin/people`; `POST /api/admin/people/{id}` and `/{id}/reset` | Admin: list, add, disable or enable, new temporary password |
| `GET /api/admin/layouts`; `POST /api/admin/layouts/{id}` | Admin: list saved layouts with who approved them, switch one on or off, or name it |
| `GET /api/admin/layouts/{id}/versions`; `POST /api/admin/layouts/{id}/versions/{version}` | Admin: the approved versions of a layout with what each does; use this version from the next packet on |
| `GET /api/admin/layouts/history` | Admin: the latest decisions about layouts: who, when, what, which version |
| `GET /brand/logo`, `GET /brand/watermark` | The client's pictures from the skin |
| `GET /healthz` | Health check, open to everyone |

Everything except signing in, the logo, the health check and the static files needs a signed-in person (401). Someone
else's job answers 404, also to an admin. With sign-in switched off, as in the program for one computer, the person
there may use everything about layouts, but nothing about people.

## 11. Failure modes

| Failure | Handling |
|---|---|
| OpenRouter timeout, 429 or network error | Plain message, the upload is kept, `POST /retry` ("Try again"). No automatic retry or backoff |
| LLM returns invalid JSON or fails the schema | A message with the validator's errors; the user can retry. No automatic repair retry |
| LibreOffice hangs | Subprocess timeout, process group killed, per-job profile dir (`-env:UserInstallation`) |
| A crash inside the conversion | The first time, the job becomes `FAILED` with a message; the output file is deleted. When a change was asked for, the earlier result is put back |
| The app stops during a conversion | It is finished first. If there is no time for that, the next start puts the job back |
| A saved layout that cannot be read | That version is not used, and the log says so; all others work |
| Concurrent uploads | One directory per job; not load-tested |
| Zip bomb, XXE, oversize upload | Limits before anything is unpacked, and for each part that is parsed; a DOCTYPE is refused (`app/docx_parts.py`) |
| Rulebook asks for a font below floor | Refused in chat with the reason |
| Word splits "Level D" across runs | Replacement at paragraph level; tested with split runs |
| Job directories grow | Deleted after `JOB_TTL_HOURS` on a server. On your own computer they stay until the person deletes them. A layout is only saved when it is approved |

## 12. Test plan

Framework: `pytest` (about 200 tests). Plain `pytest` skips two optional groups: `pytest -m libreoffice`
(real LibreOffice conversions; the oracle for "it opens" and page counts) and `pytest -m browser`
(headless Chromium via Playwright).

| File | What it proves |
|---|---|
| `test_validate_in.py` | valid file passes; not a zip, truncated, missing part, bad XML, encrypted, macro, empty body rejected |
| `test_fingerprint.py` | roles; same hash for different counts and heading text; different structure differs; no text inside |
| `test_rulebook_schema.py`, `test_rulebook_store.py` | unknown op, floors, ranges, undeclared edits; versioning, sidecar status, drafts never returned by lookup |
| `test_transform_header_footer.py`, `test_transform_body.py` | values replaced across split runs; restyle, strip, spacers, tables, the three edits; **every Old text survives** |
| `test_validate_out.py` | package, header/footer/watermark, tables, content rule incl. deleted line, LibreOffice pages |
| `test_privacy.py`, `test_ai_client.py` | **metadata whitelist; captured request has no document words**; mock, real calls (HTTP mocked), errors |
| `test_flow.py` | a new layout: converted at once, changed, approved, remembered, and never stored before that |
| `test_finish.py` | page pictures, changes on the finished document, what the upload fills in, the client's logo |
| `test_jobs.py`, `test_api.py` | job state; API status codes; a failing output is never offered |
| `test_second_example.py` | the synthetic Example 2 is an unknown layout and converts with a real page saving |
| `test_e2e.py` | both examples end to end; Example 2's real requests carry structure only (with a leak canary); Example 1 uses no AI |
| `test_ui.py` | the page in a real browser: known layout, before and after, changes, approval, watermark, errors, progress |

Not tested: the real OpenRouter model (needs `OPENROUTER_API_KEY`), Word itself, browsers other than
Chromium. Avoid snapshot tests of full `document.xml`; they break on harmless changes.

## 13. Build plan

Done, test-first, one commit per piece (hashes and status in [POC_STORY.md](POC_STORY.md)):

1. `docx_parts` and `validate_in`.
2. `fingerprint`.
3. `rulebook_schema` and `rulebook_store`, with the hand-written `ela_prefix_spelling.v1.json`.
4. `transform`: header/footer values (4a), then body, edits and output file (4b).
5. `validate_out`.
6. `jobs`, `pipeline` and the API for the known layout. **Milestone: the client sample converts end to end.**
7. `ai_client` with a mock mode and privacy tests (7a); `preview` and the approval flow (7b).
8. The synthetic second example (8a), the browser page (8b), end-to-end tests, demo and docs (8c).

Still open: the client's allowed-edit list, a real-model run (needs the key), more real sample pairs.

## 14. Risks

| Risk | Mitigation |
|---|---|
| One sample pair only; role heuristics may overfit | Get 2 to 3 more pairs before finalising roles (see OPEN_QUESTIONS) |
| New sample contains manual content edits | D2 allowed-edit rules; client confirms the list |
| Page savings partly from content cuts, not spacing | Report both; the rulebook declares which edits cause savings |
| LibreOffice vs Word pagination | Label LO page count as approximate |
| Prompt injection via style names or chat | Allowlisted style names, closed schema, no execution of AI output |

## 15. Configuration

See `env.example`. Key values: `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `OPENROUTER_BASE_URL`,
`AI_MOCK` (1 = never ask the AI, even with a key), `AI_TIMEOUT_S`, `CHECK_PAGES` (1 = make PDFs), `PAGE_MAKER`,
`LO_TIMEOUT_S`, `PAGE_REDUCTION_TARGET`, `FONT_MIN_PT`, `MARGIN_MIN_IN`, `WEEK_MIN`, `WEEK_MAX`,
`JOBS_DIR`, `RULEBOOKS_DIR`, `SKIN_PATH`. The `MAX_*` size limits in `env.example` are placeholders:
nothing enforces them in the POC.
