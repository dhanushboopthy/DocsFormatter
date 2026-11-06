# Sample Analysis: Old vs New

Files (project root):
- Input: `ELA Grade 4 Week 1 Old.docx`
- Target: `#Week1_LevelD_ELA New.docx`

All figures come from unzipping both files and reading `docProps/app.xml`, `word/document.xml`
and the header/footer parts.

## 1. Package comparison

| | Old | New |
|---|---|---|
| Pages (Word's own count) | 14 | 10 (about 29% fewer) |
| Words (Word's count) | 1641 | 1344 |
| Words (our text-run count) | 1148 | 1067 |
| `document.xml` size | about 150 KB | about 730 KB |
| Paragraphs (`<w:p>`) | 326 | 363 |
| Tables | 2 | 11 |
| Drawings | 0 | 85 |
| Paragraph styles used | `Heading1`, `Heading2` | none (direct formatting) |
| Header parts | none | `header1/2/3.xml` (even/default/first) |
| Footer parts | none | `footer1/2/3.xml` |
| Media | none | 3 PNG images (about 15 KB, 50 KB, 4 KB) |
| Numbering | none | `numbering.xml` |
| Embedded fonts | 2 `.odttf`, about 3.2 MB | none |
| `styles.xml` | about 33 KB | about 388 KB |

New section properties: US Letter, 1 inch margins, header/footer 0.5 inch, header and footer
references for `even`, `default` and `first`, no `titlePg`.

## 2. Header and footer text (default variants)

- `header2.xml`: `Level D` ... `English`, plus drawings (watermark/branding)
- `footer2.xml`: a ruled line, `Week 1` ... `© 2016 - 2026 Matrix Square`, plus drawings

Level, Subject and Week are the three values the upload form supplies (U1).

## 3. Old structure (headings in order)

1. Prefixes: ex-, in-, mid- (`Heading1`)
2. Spelling – Word Study Packet; intro paragraph; three definition lines
3. This Week's Word List (`Heading2`), 24 words, a closing line
4. Word Sort by Prefix, with directions and a 3-column table
5. Spelling Practice and "Spelling Practice, continued": 24 rows, each with 3 write-in blanks
6. Match the Word to Its Meaning: 12 blank lines with definitions
7. Build the Word: prefix plus base word items
8. Fill in the Blank
9. Proofreading Practice
10. Spelling Check-Up B
11. Writing Application
12. Which Sentence Uses the Word Correctly?

## 4. Key finding: New is not a pure restyle

Comparing the text of the two files:

| Change | Old | New |
|---|---|---|
| Name/Date line | none | `Name: Date:` added at the top |
| Directions labels | `Directions: ...` on each section | label removed, instruction text kept |
| Section numbering | none | `1)`, `2)`, `3)`, ... |
| Item lettering | `1.` ... `24.` | `a)` ... `x)`, nested `i)` |
| Spelling practice | each word written three times (3 blanks per row) | single list `a)` to `x)` |
| Match the Word | `____ 1. definition` | `a)` then `- definition`, ruled line after |
| Build the Word | 6+ items in one order | items reordered; `mid- + term` added |
| "Spelling Check-Up B" etc. | present | wording reduced |

Word-level diff highlights: 14 `Directions` removed, 2 "three times" removed, extra letters from list
markers added (`a`...`x`), a duplicate `invisible` at `x)`, and typos `Incorect`, `excit` that
are probably intentional proofreading items.

**Consequence:** a rule "output text equals input text" fails on the client's own approved sample.
Decision D2: define the legitimate edits as named allowed-edit rules and enforce those.
The client must confirm the list (see OPEN_QUESTIONS).

## 5. Page savings

14 to 10 pages comes from both spacing/layout and content shape (collapsing the 3-blank rows).
`validate_out` reports the saving and warns below 30% (U3). LibreOffice's page count is
approximate relative to Word's.

## 6. What is not known yet

- How much real packets vary week to week and level to level (one sample pair only).
- Whether the watermark is identical on all pages, including the first (header1/3 are `first`/`even` variants).
- Exact padding, fonts and colours of the New layout, which will be read from the template package rather than re-specified.
