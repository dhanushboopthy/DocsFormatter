# The Windows program

The same app as the website, as a program for one person on one Windows computer. A trial until the client has chosen
between a website, a container and a program.

## What is different from the website

| | Website or container | Windows program |
|---|---|---|
| Who uses it | Several people, each with an account | The person at the computer, without signing in |
| Where documents are | On the server, deleted 24 hours after last use | On that computer, kept until the person deletes them |
| Saved layouts | Shared by everyone; an admin manages them | Only on that computer; the person manages them |
| PDFs are made by | LibreOffice | Microsoft Word if it is installed, else LibreOffice |
| Needs the internet | Yes, or the office network | No |
| Updates | Once, on the server | On every computer |

## Giving it to someone

1. Download **Document Formatter for Windows** from the newest run of the tests on GitHub (Actions, Tests,
   Artifacts), or make it: see below.
2. Unpack it, and put the client's `template.docx` in the folder `Document Formatter`, beside `Document Formatter.exe`.
   It is client data, so it is never in the download.
3. Hand over the whole folder. The person starts `Document Formatter.exe`; closing its window ends it.

The computer needs Microsoft Word or LibreOffice. To hand LibreOffice over too, copy its installed folder
(`C:\Program Files\LibreOffice`) into the program's folder and name it `libreoffice`.

The program is not signed yet, so Windows warns at the first start ("Windows protected your PC": **More info**,
**Run anyway**). Before a real delivery it needs a certificate, which costs money every year.

## Where things are

Everything is in `%LOCALAPPDATA%\Document Formatter`:

- `documents`: the documents, and the list of them
- `rulebooks`: the saved layouts. Copy them to another computer to use them there too
- `log.txt`: errors of the last run, without any text of a document
- `.env`: optional settings, as in `env.example`. `PAGE_MAKER=libreoffice` makes it use LibreOffice although Word is
  there

There is no backup, unless the computer has one.

Other people who are signed in to the same computer cannot see the documents: only the window that the program opens gets
in, with a key that is new at each start.

## Making it

On Windows with Python 3.12 (a program for Windows can only be made on Windows):

```
pip install -c constraints.txt -e ".[windows]"
pyinstaller deploy/windows/document-formatter.spec
```

The result is `dist\Document Formatter`. GitHub does the same for every pull request, and converts a made-up document in
the finished program with LibreOffice.

## Still to do if the client chooses this

- Try it on a computer with Microsoft Word: GitHub has none, so this part has only been tested with a stand-in. Also with
  a Word that is installed but not activated: if that fails, `PAGE_MAKER=libreoffice` is the way round it.
- An installer with an entry in the Start menu, an icon, a certificate, and a way to get new versions.
