# Word features: kept, changed or refused

What happens to each thing a packet can contain. Nothing is dropped without a word: it is kept, changed on purpose,
or the packet is refused with a message that names it. Tests: `tests/test_content_loss.py`,
`tests/test_numbering.py`, `tests/test_pictures.py`, `tests/test_tables.py`, `tests/test_links_notes.py`,
`tests/test_hidden_loss.py`, `tests/test_unusual_documents.py`.

## Kept
| Feature | Note |
|---|---|
| Text, accents, symbols, tabs | Every line, once and in the same order; checked on each result |
| Bold, italic, underline, strike-through, raised and lowered text, hidden text, also when they come from a style | Headings get the look of the template |
| Tables, with merged cells and tables inside tables | Rows, columns, merged cells and the text of each cell are compared on each result. Also kept: the borders of a table style that the template does not have. Not kept: what such a style does only to some rows or columns, such as a bold first row |
| Headings | Get the look of the template |
| Numbers typed by hand, such as `1.` | May change to `1)`, see below |
| Automatic numbers and bullets, with their levels and restarts, also on empty lines | Compared on each result. A picture used as a bullet becomes the plain character |
| Lines to write on: underscores, underlined spaces or tabs, tab leaders, borders | Also when they come from a style |
| Formulas, checkbox symbols | Also symbols typed in a symbol font, such as Wingdings |
| Pictures, also in tables and groups | The same file, compared on each result. For changes in size and place see below |
| Links to web and email addresses, also on pictures and in notes | The same address, compared on each result. The address is copied, never opened |
| Footnotes and endnotes, with their links and lists | Compared on each result. They get the template's look for notes, and keep their kind of number (1, 2, 3 or a, b, c) and where it starts |
| Text boxes, shapes drawn in Word | Not moved: one that floats over empty lines can end up on top of text, as those lines are removed. The result says how many to check. Text in a box keeps its size, as the box does not grow, and no label or number in it is changed |
| Tracked changes | Stay tracked, except paragraphs that were moved: see below |
| Text from right to left | |

## Changed on purpose
| Feature | What happens |
|---|---|
| `Directions:` and `Instructions:` labels, `1.`, three blanks with only spaces between them | Removed, changed to `1)`, cut to one. Other labels, and the blanks of a sentence to fill in, stay. The client has not confirmed these |
| Fonts, colours, highlighting, alignment, page borders | Replaced by the template's. Letters to trace in a dotted font become ordinary letters |
| Tables wider than the page | Made narrower, in proportion. The validation report says how many |
| Table rows of a fixed height | May grow, so that no text is cut off |
| Text size, margins, spacing | As the layout says. Headings keep the size of their style. Smallest: 11 pt and 0.5 inch |
| Pictures larger than the page or their column | Made smaller, in proportion. The validation report says how many |
| Floating pictures | Text goes around them, never under or over them, and they stay between the margins. One that was fixed to a place on its page moves to its paragraph, and the validation report says so |
| The sharper SVG copy of a picture, and the original kept behind an effect | Left out. Word shows the ordinary picture that is stored beside it |
| Page size | US Letter |
| Empty lines, and section breaks between ordinary pages | Removed |
| A page number in the header or footer | Replaced by the template's own |

## Refused for now
| Feature | Why |
|---|---|
| Charts, embedded files | The file they point to does not move into the result |
| Pictures that are only linked, or not PNG, JPEG, GIF, BMP, TIFF, EMF or WMF | They are not in the packet, or Word may not show them |
| Floating pictures in the format of Word 2007 and before | They could end up on top of the text |
| Links and references to a place inside the document, tables of contents | The place they point to is not kept |
| Links to a file or anything else that is not a web or email address, also as a `HYPERLINK` field or on an old shape | They only work on the author's computer, or are unsafe |
| Footnotes and endnotes with a table, picture or other item in them, or whose numbering changes halfway | Only text, links and lists move into the template's notes, and the result is one section |
| Comments | Stored outside the text |
| Paragraphs that were moved while changes were tracked | The marks around them would come apart. Accept or reject the move in Word first |
| A large first letter (drop cap) | It would end up on a line of its own |
| A header or footer with words, a logo, or numbers that are not a page number, such as a date | The template's header and footer are used. The client must say which one counts |
| Landscape pages, text in columns, line numbers in the margin | The template's page setup is used |
| Lists that count in a way of their own, such as 001, 002, 003 | Only newer versions of Word know them |
| Fields that bring in another file (`INCLUDETEXT`, `LINK`, `DDE`) | They point outside the packet. `INCLUDEPICTURE`, common in text copied from the web, is kept with its stored picture and its address |
| Form fields and other blocks around the text | Not read yet |
| Macros, passwords, damaged files | Refused for safety |

Detection is in `app/features.py`. As a second net, the finished file is refused if it refers to something that is not
in it, if a table changed, or if its text is missing, added or out of order (`app/validate_out.py`).
