# Word features: kept, changed or refused

What happens to each thing a packet can contain. Nothing is dropped without a word: it is kept, changed on purpose,
or the packet is refused with a message that names it. Tests: `tests/test_content_loss.py`.

## Kept
| Feature | Note |
|---|---|
| Text, accents, symbols, tabs | Every line, once and in the same order; checked on each result |
| Bold, italic, underline | |
| Tables, with merged cells and tables inside tables | |
| Headings | Get the look of the template |
| Numbers typed by hand, such as `1.` | May change to `1)`, see below |
| Automatic numbers and bullets, with their levels and restarts, also on empty lines | Compared on each result. A picture used as a bullet becomes the plain character |
| Lines to write on: underscores, underlined spaces or tabs, tab leaders, borders | |
| Formulas, checkbox symbols | |
| Text boxes, shapes drawn in Word | |
| Tracked changes | Stay tracked |

## Changed on purpose
| Feature | What happens |
|---|---|
| `Directions:` labels, `1.`, three blanks in a row | Removed, changed to `1)`, cut to one. The client has not confirmed these |
| Fonts, colours, highlighting, alignment | Replaced by the template's |
| Text size, margins, spacing | As the layout says. Headings keep the size of their style. Smallest: 11 pt and 0.5 inch |
| Page size | US Letter |
| Empty lines, and section breaks between ordinary pages | Removed |
| A page number in the header or footer | Replaced by the template's own |

## Refused for now
| Feature | Why |
|---|---|
| Pictures, charts, embedded files | The file they point to does not move into the result |
| Web links, links and references inside the document, tables of contents | The address or the target does not move |
| Footnotes, endnotes, comments | Stored outside the text |
| A header or footer with words or a logo | The template's header and footer are used. The client must say which one counts |
| Landscape pages, text in columns | The template's page setup is used |
| Form fields and other blocks around the text | Not read yet |
| Macros, passwords, damaged files | Refused for safety |

Detection is in `app/features.py`. As a second net, the finished file is refused if it refers to something that is not
in it, or if its text is missing, added or out of order (`app/validate_out.py`).
