# Demo script

About 10 minutes. It shows both POC examples through the browser: the client's known layout (no AI),
and a new layout (AI draft from structure only, preview, chat, approval, then remembered).

## Before you start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp env.example .env              # AI_MOCK=1 is the default: no key needed
python scripts/run_demo.py       # then open http://127.0.0.1:8000
```

`run_demo.py` starts from clean data every time. With plain `uvicorn`, a layout you saved while rehearsing is
remembered, and part 2 would skip the review step.

You need LibreOffice (`soffice`) installed for page counts and the PDF (set `CHECK_PAGES=0` in `.env` to
demo without it). Put the two client files in the project root: `ELA Grade 4 Week 1 Old.docx` and
`#Week1_LevelD_ELA New.docx`, and copy the New file to `skin/template.docx`. They are client data and are
not in git. The second example is already in `samples/`; regenerate it with
`python scripts/make_second_example.py`.

## 1. A known layout: the client sample (about 2 minutes)

1. Drop in `ELA Grade 4 Week 1 Old.docx`, open **Packet details**, set Level **D**, Subject **ELA**, Week **1**,
   click **Convert**.
2. A result appears **without any review step**: "All checks passed", the page counts (about 14 to 7, shown as
   approximate), the download button and the converted packet itself, as a PDF in the page. There is no "save this layout" button: this layout is already approved
   and the AI was not used.
3. Open the downloaded `.docx`: header (logo, "Level D", "English"), footer ("Week 1", copyright, page number)
   and the watermark on every page; headings in the house style; word lists and activities in two columns;
   `Directions:` labels dropped and numbering as `1)`.
4. Click **New packet**, try Level **B**, Week **7** and download again: the header and footer follow the form.

## 2. A new layout: the synthetic second example (about 5 minutes)

1. Choose `samples/second_example_suffixes.docx`, Level **A**, Week **3**, click **Convert**.
2. A **preview** appears instead of a result: header, footer and watermark bands and one labelled box per
   block ("Title", "Table 5x3", "Numbered items x…"), with the rules that apply. There are **no words from the
   document**. This is also exactly what the AI saw.
3. In the chat box, type `use 4 columns for the word list` and send. The log shows your message and
   "Layout updated (version 2)", and the preview now says "4 columns".
   (Try `make it prettier`: demo mode explains what it understands. A real model understands more.)
4. Click **Looks right, convert**. The real conversion runs; the result shows "All checks passed" and
   the download. Open it and check the layout.
5. Optional: chat again (`use 3 columns`). A new version is saved and the file is converted again.
6. Click **Save this layout**. Only now is the rulebook approved.

## 3. The layout is remembered (about 1 minute)

Click **New packet** and upload `second_example_suffixes.docx` again (Level **B**, Week **4**). It converts
immediately: **no preview, no AI call**, and the approve button does not appear.

## 4. Show that the AI saw only structure (about 2 minutes)

```bash
pytest tests/test_e2e.py -k "only_structure or leak_check or no_ai" -v
```

`test_example_2_sends_only_structure_to_the_ai` captures every outgoing request while Example 2 runs through
the real API, and checks that no word of the document is in any of them. `test_the_leak_check_itself_catches_a_leak`
proves that the check does notice a leak. `test_example_1_uses_no_ai_at_all` shows zero requests for the
known layout.

## Real AI run (needs your key): not done yet

Everything above uses the built-in mock or a simulated model. One run with a real OpenRouter model is still to
do (blocker B3). Set in `.env`: `OPENROUTER_API_KEY=...`, `OPENROUTER_MODEL=<model>`, `AI_MOCK=0`, restart the
server, and repeat part 2. Record the result here:

| Date | Model | Draft accepted by the validator? | Chat revision worked? | Notes |
|---|---|---|---|---|
| _not run yet_ | | | | |

What to watch: whether the draft passes validation on the first try, whether it uses only supported
operations (otherwise they are listed as skipped), and whether a chat request such as "put the word list in
4 columns" changes the preview.

## Known limits to say out loud

- One real sample pair; the roles were tuned on it and on one invented packet.
- The allowed-edit list is an assumption (three edits); the client has not confirmed it.
- LibreOffice page counts are approximate; open the output in Word once to confirm it opens there.
- Demo stage, not full production: sign-in is a simple shared list (`APP_USERS`), not individual accounts, and
  everyone signed in shares the same saved layouts.
