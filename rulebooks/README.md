# Rulebooks

`ela_prefix_spelling.v1.json` is the hand-written rulebook for the client sample (Example 1).

- Its `fingerprint` (hash and 51-entry role sequence) was computed from the real Old file by
  `app/fingerprint.py`. It was computed again when directions became known by their label: one more line is found. `tests/test_rulebook_store.py` checks that the sample finds this rulebook.
- It validates against `app/rulebook_schema.py`.
- Its **allowed edits** (`drop_label`, `renumber`, `collapse_repeated_blanks`) and the rule list are an
  **assumption** from the sample analysis, not confirmed by the client (docs/OPEN_QUESTIONS.md #1,
  blocker B2). Its status is `approved` for the POC; a person should still check the real output.

Files are `<id>.v<N>.json` and are never edited. A draft becomes approved through a sidecar
`<id>.v<N>.status.json`, written by `promote` in `app/rulebook_store.py`.
Spec: [../docs/RULEBOOK_SPEC.md](../docs/RULEBOOK_SPEC.md).
