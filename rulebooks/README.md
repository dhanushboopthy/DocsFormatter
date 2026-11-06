# Rulebooks

`ela_prefix_spelling.v1.json` is the first, hand-written rulebook for the sample pair.

It is a **draft starting point**, not verified:
- The role sequence is a guess from the Old file's headings; `fingerprint.py` must compute the real hash.
- The rule list is a sketch of the New look. Allowed edits (`drop_label`, `renumber`,
  `collapse_repeated_blanks`, `reorder`) are unconfirmed by the client (docs/OPEN_QUESTIONS.md #1).
- It will not pass `rulebook_schema.validate_rulebook` until that module is built and the
  `fingerprint.hash` is filled in.

Set `status` to `approved` only after the real output for the sample has been checked by a person.
Spec: [../docs/RULEBOOK_SPEC.md](../docs/RULEBOOK_SPEC.md).
