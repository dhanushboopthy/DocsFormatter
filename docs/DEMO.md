# Demo script

About 10 minutes. It shows both POC examples through the browser: the client's known layout (no AI),
and a new layout (planned by the app without an AI, compared before and after, changed, approved, then remembered).

## Before you start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp env.example .env              # no key needed
python scripts/run_demo.py       # then open http://127.0.0.1:8000
```

`run_demo.py` starts from clean data every time. With plain `uvicorn`, a layout you saved while rehearsing is
remembered, and part 2 would skip the review step.

You need LibreOffice (`soffice`) and `pdftoppm` (package `poppler-utils`) installed: without them the pages, which are
what the demo is about, are not shown. Put the two client files in the project root: `ELA Grade 4 Week 1 Old.docx` and
`#Week1_LevelD_ELA New.docx`, and copy the New file to `skin/template.docx`. They are client data and are
not in git. The second example is already in `samples/`; regenerate it with
`python scripts/make_second_example.py`.

## 1. A known layout: the client sample (about 2 minutes)

1. Drop in `ELA Grade 4 Week 1 Old.docx`. Nothing else is asked.
2. **"Your document is ready"** appears with the finished pages, without a review: this layout is already approved.
3. The name says Week 1 but no level, so the pages say "Level K". Open **Page header**, choose Level **D** and
   click **Update the pages**.
4. Under **Watermark**, choose **None** and then **Matrix Square** again: the pages follow.
5. Download the Word file and open it: header (logo, "Level D", "ELA"), footer ("Week 1", copyright, page number)
   and the watermark on every page; headings in the house style; word lists and activities in two columns;
   `Directions:` labels dropped and numbering as `1)`.

## 2. A new layout: the synthetic second example (about 5 minutes)

1. Click **Documents** and drop in `samples/second_example_suffixes.docx`.
2. **"Compare the pages, then approve"** appears: the original on the left, the finished pages on the right. Scroll one
   side, and the other follows. The app made this layout by itself, without an AI.
3. In the box below, type `use 4 columns for the word list` and send. The pages on the right are made again, and the
   app says what is different now. (Try `make it prettier`: it explains what it understands. With an AI key, that
   request goes to the AI.)
4. Click **Approve**. Only now is the layout saved, and the finished document can be downloaded.

## 3. The layout is remembered (about 1 minute)

Click **Documents** and drop in `second_example_suffixes.docx` again. It is ready immediately: **no review, no AI
call**.

## 4. Show that an AI would see only structure (about 2 minutes)

```bash
pytest tests/test_e2e.py -k "only_with_the_structure or leak_check or no_ai" -v
```

The first test runs Example 2 through the real API with a key set. It shows that the plan makes no request at all, that
the change a user asks for makes one, and that no word of the document is in it. `test_the_leak_check_itself_catches_a_leak`
proves that the check does notice a leak. `test_example_1_uses_no_ai_at_all` shows zero requests for the
known layout.

## Real AI run (needs your key): not done yet

Everything above works without an AI or uses a simulated model. A key is only needed for free wording in "Something to
change?", and one run with a real OpenRouter model is still to do (blocker B3). Set in `.env`: `OPENROUTER_API_KEY=...`, `OPENROUTER_MODEL=<model>`, `AI_MOCK=0`, restart the
server, and repeat part 2. Record the result here:

| Date | Model | Change accepted by the validator? | Notes |
|---|---|---|---|
| _not run yet_ | | | |

What to watch: whether the draft passes validation on the first try, whether it uses only supported
operations (otherwise they are listed as skipped), and whether a chat request such as "put the word list in
4 columns" changes the pages.

## Known limits to say out loud

- One real sample pair; the roles were tuned on it and on one invented packet.
- The allowed-edit list is an assumption (three edits); the client has not confirmed it.
- LibreOffice page counts are approximate; open the output in Word once to confirm it opens there.
- The demo runs without sign-in, as only your computer can reach it. A server has individual accounts; everyone
  shares the saved layouts.
