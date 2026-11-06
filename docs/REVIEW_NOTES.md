# Engineering Review Notes

Source: `/plan-eng-review` of the plan in chat. Not persisted by gstack (its state directory
was unavailable). These notes are the durable copy.

## Findings

| ID | Severity | Confidence | Finding |
|---|---|---|---|
| F1 | P0 | 9/10 | Old to New is not a pure restyle (word counts 1148 vs 1067; Directions removed; 3-blank rows collapsed; items reordered). "Output text equals input" fails on the client's own sample. |
| F2 | P1 | 8/10 | An exact-match fingerprint would miss nearly every weekly packet. |
| F3 | P1 | 8/10 | "Metadata only" can leak via heading text or free-text style names; AI output must be treated as untrusted. |
| F4 | P2 | 7/10 | LibreOffice page count is approximate vs Word. |
| F5 | P2 | 7/10 | Build on the New docx as a template package, not a bare `python-docx`. |
| F6 | P2 | 7/10 | No feedback loop after the real output exists (preview is placeholder only). |
| F7 | P2 | 7/10 | Failure modes unhandled: OpenRouter 429/timeouts, invalid JSON, LO hangs, zip bombs, XXE. |
| F8 | P2 | 7/10 | `validate_in`/`validate_out` need one shared package helper. |

## Decisions

| ID | Question | Answer |
|---|---|---|
| D1 | Code structure | Original about 12-file layout |
| D2 | What "no content lost" means | Explicit allowed-edit rules |
| D3 | Known-template detection | Role sequence with tolerance for counts |
| D4 | Fixing results after seeing real output | Draft until the real output is approved |
| D5 | Rulebook check | Closed schema with hard floors, one repair retry |
| D6 | Output build | New docx as template package |

## Not decided (recommended)

- Shared `docx_parts` helper: **included in the scaffold**.
- LibreOffice timeout and per-job profile: **dropped for the quick POC** (plain subprocess timeout only).
- Zip-bomb, upload-size and XML-entity limits: **dropped for the quick POC** (see the scope cut in DESIGN.md).

## Not done

- Outside-voice (second-model) review.
- Reality-row checks (`bun` missing).
- Test-plan artifact and review log.
