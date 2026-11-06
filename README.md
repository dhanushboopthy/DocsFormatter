# ELA Packet Formatter (POC)

Converts weekly ELA homework packets (`.docx`) from the "Old" plain format into the fixed
"New" house style: header, footer and watermark on every page, cleaner headings, and a more
space-efficient layout (target: about 30% fewer pages, no content lost).

If an uploaded file is in a layout the service has not seen before, an LLM drafts a
**rulebook** from the file's *structure metadata only* (never its text). The user previews it,
approves it, and it is saved for all future packets with that layout.

## Documentation

| Doc | What it covers |
|---|---|
| [docs/DESIGN.md](docs/DESIGN.md) | Requirements, decision log, architecture, flows, modules, validation, privacy, tests, build plan |
| [docs/RULEBOOK_SPEC.md](docs/RULEBOOK_SPEC.md) | Rulebook JSON format, operation list, hard floors, allowed-edit rules |
| [docs/SAMPLE_ANALYSIS.md](docs/SAMPLE_ANALYSIS.md) | Evidence from the Old vs New sample pair |
| [docs/OPEN_QUESTIONS.md](docs/OPEN_QUESTIONS.md) | What we still need from the client |
| [docs/REVIEW_NOTES.md](docs/REVIEW_NOTES.md) | Engineering review findings and the decisions D1 to D6 |

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp env.example .env           # add OPENROUTER_API_KEY (AI_MOCK=1 works without a key)
uvicorn app.main:app --reload
# open http://127.0.0.1:8000
pytest
```

Requires LibreOffice (`soffice`) on `PATH` for page counts and "does it open" checks.

Client files (`*.docx`) are not in git. Put the two samples in the project root and the New file
copy at `skin/template.docx` before running the sample tests; tests skip when they are missing.

## Layout

```
app/
  main.py            FastAPI app and routes
  config.py          Settings (env vars, limits, floors)
  jobs.py            Per-job working directory and state (job.json)
  pipeline.py        Runs one upload: validate, fingerprint, rulebook, transform, validate output
  edits.py           The three content edits as text rules (shared by transform and validate_out)
  docx_parts.py      Open a .docx package safely, expose parts (shared by validators)
  validate_in.py     Input validation (zip, XML, encryption, macros, size)
  fingerprint.py     Structure fingerprint: ordered block roles, no text
  rulebook_schema.py Closed JSON schema and hard floors
  rulebook_store.py  JSON file store, versions, draft/approved status
  ai_client.py       OpenRouter client, metadata-only payloads
  preview.py         Placeholder (structure-only) preview
  transform.py       Apply rulebook onto the New skin, write the output docx
  validate_out.py    Output validation (valid docx, content rules, LibreOffice, pages)
  static/            Plain HTML/JS UI
rulebooks/           Saved rulebooks (JSON)
skin/                template.docx = the New file used as the template package
tests/               pytest
docs/                Design docs
```

## Status

Scaffold only. Every module has its contract and TODOs; see the build order in
[docs/DESIGN.md](docs/DESIGN.md#13-build-plan).
