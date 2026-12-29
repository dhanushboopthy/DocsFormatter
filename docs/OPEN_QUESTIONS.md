# Open Questions (for the client)

Each question shows what the POC **assumed** meanwhile, so the client's answers can be checked against it.
Status of the blockers is in [POC_BLOCKERS.md](POC_BLOCKERS.md).

1. **Allowed edits (blocks the validator).** Which differences between Old and New are legitimate rules?
   From the sample: drop `Directions:` labels; add `Name/Date`; renumber to `1)`, `a)`, `i)`;
   collapse "write each word three times" to a single line; reorder items; reword some instructions;
   add `mid- + term`. Which of these are rules for every packet, and which were one-off manual edits?
   *In the POC:* assumed three rules, `drop_label`, `renumber` (to `1)`) and `collapse_repeated_blanks`
   (three blanks to one). Everything else is treated as a one-off, so it is not applied, and nothing may
   disappear without one of these three. Name/Date, `a)`/`i)`, reordering and rewording are **not built**.
2. **More samples.** Please supply 2 to 3 more Old/New pairs, ideally a different week and a different
   level (K, A, B, C), so block roles and the fingerprint can be tuned.
   *In the POC:* one real pair plus one synthetic packet; the roles are tuned on those two only.
3. **Floors.** Confirm the minimum body font (default 11 pt) and minimum margin (default 0.5 in).
   *In the POC:* 11 pt and 0.5 in, enforced when a rulebook is validated.
4. **Watermark.** Confirm it is the same image on all pages (including the first page) and all levels.
   *In the POC:* the skin's watermark and logos are used unchanged on every page, for every level.
5. **Header/footer text.** Confirm the form values: Level (K/A/B/C/D), Subject (English), Week (1 to 30),
   and whether `© 2016 - 2026 Matrix Square` should roll over each year.
   *In the POC:* Level K to D, Subject ELA shown as "English", Week 1 to 52; the copyright text is kept as
   it is in the skin.
6. **Page target.** Is "about 30% fewer pages" a goal (warning, as currently agreed) for every packet?
   *In the POC:* a warning below 30%. Measured: the client sample 14 to 7 pages, the synthetic packet 5 to 3
   (LibreOffice counts, approximate).
7. **Retention and privacy.** How long may uploaded packets be kept on the server?
   *Now:* on a server, deleted 24 hours after last use (`JOB_TTL_HOURS`); to be confirmed by the client. Only structure
   metadata is sent to the AI, never document text (proven by tests).
8. **Deployment.** Local tool, shared internal server, or cloud? This sets auth needs and where the
   OpenRouter key lives.
   *Now:* undecided. The container image runs in any of these. Sign-in is an optional shared list
   (`APP_USERS`); individual accounts are wanted later.
9. **Model choice.** Which OpenRouter model should be used for rulebook drafting?
   *In the POC:* built and tested against a mock and a simulated model; **never run against a real model**
   because no key or model name has been supplied yet.
