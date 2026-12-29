# POC Blockers and Open Items

Things that must be settled or supplied before the POC story ([POC_STORY.md](POC_STORY.md)) can be finished.
Update the Status column as items close.

| # | Item | Owner | Blocks | Status |
|---|---|---|---|---|
| B1 | **Second example (unknown layout).** Decision: we create a **synthetic** ELA word-study packet with a different structure (piece 8). Swap in a real client packet later if one arrives. | Us | T0, T9 to T14 | Settled (synthetic) |
| B2 | **Client's allowed-edit list.** Which Old→New differences are rules (drop `Directions:` labels, add `Name/Date`, renumber `1)` `a)` `i)`, collapse "write each word three times" to one line, reorder items, reword instructions, add `mid- + term`) and which were one-off manual edits. See OPEN_QUESTIONS #1. Decision: **guess from the sample analysis** and mark as an assumption; confirm with the client later. | Client | T5, T6, T7 | Assumed |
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
- Packets with charts, comments, links inside the document or their own header are refused for now, see
  [WORD_FEATURES.md](WORD_FEATURES.md). How many real packets that concerns is not known yet.
- LibreOffice page counts are approximate compared with Word.
- Stack, JSON-file storage and the floors are assumptions until confirmed.
- Upload limits, safe XML parsing, 24-hour clean-up on a server, individual accounts, a line of work that survives
  a restart, and uploading many packets at once are in place. The setup of a server with HTTPS, backups and an
  alarm is ready ([SERVER.md](SERVER.md)); still missing is the server itself.
- The allowed-edit list is a guess (B2) and the second example is synthetic (B1).
