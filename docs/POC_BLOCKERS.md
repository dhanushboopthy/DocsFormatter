# POC Blockers and Open Items

Things that must be settled or supplied before the POC story ([POC_STORY.md](POC_STORY.md)) can be finished.
Update the Status column as items close.

| # | Item | Owner | Blocks | Status |
|---|---|---|---|---|
| B1 | **Second example (unknown layout).** A `.docx` that is an ELA word-study packet but structurally different from the client sample (different heading order, a table where the sample has a list, an extra section, or a different number of activities). No real student data. Its fingerprint must not match the sample's. If none exists, we draft one. | You / Client | T0, T2, T9 to T14 (all of Example 2) | Open |
| B2 | **Client's allowed-edit list.** Which Old→New differences are rules (drop `Directions:` labels, add `Name/Date`, renumber `1)` `a)` `i)`, collapse "write each word three times" to one line, reorder items, reword instructions, add `mid- + term`) and which were one-off manual edits. See OPEN_QUESTIONS #1. | Client | T5, T6, T7 (the known-layout path and the content check) | Open |
| B3 | **OpenRouter key and model name** in `.env` (`OPENROUTER_API_KEY`, `OPENROUTER_MODEL`). Everything except the real-model run works with `AI_MOCK=1`. | You | T10 real run, demo step 5 | Open |
| B4 | **Jira tickets not created.** Needs the Jira project key (and issue types to use) before I create the story and subtasks through the Atlassian connection. Alternatively, import `docs/POC_TICKETS.md` by hand. | You | Tracking only | Open |
| B5 | **Floors confirmed.** Minimum body font (default 11 pt) and minimum margin (default 0.5 in) are placeholders. | Client | T3 final values | Open |
| B6 | **Watermark scope.** Confirm the same watermark appears on all pages, including the first, and for all levels. | Client | T5 | Open |
| B7 | **More Old/New pairs.** 2 to 3 more pairs from other weeks and levels would let us tune block roles beyond the POC. Not needed for the two-example POC, needed before wider use. | Client | Post-POC | Open |
| B8 | **Word check.** One manual open of each output in Word (LibreOffice is the automated oracle only). | You | T6 acceptance | Open |
| B9 | **Hosting and retention.** Local only for the POC; decide deployment and how long uploads may be kept (default 24 h) before sharing the tool. | You / Client | Post-POC | Open |

## Already settled (for reference)

| Topic | Decision |
|---|---|
| Level, Subject, Week | Upload form |
| Watermark images | Same for all levels, from the New file |
| Page target | About 30% as a warning only |
| Subjects | ELA only |
| AI | OpenRouter, metadata only |
| Preview | Placeholder, structure only |
| Review decisions | D1 to D6 in [REVIEW_NOTES.md](REVIEW_NOTES.md) |

## Known limitations to state in the demo

- One real sample pair; block-role heuristics tuned on two examples only.
- LibreOffice page counts are approximate compared with Word.
- Stack, JSON-file storage and the floors are assumptions until confirmed.
