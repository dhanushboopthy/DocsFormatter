"""Errors in the log say what kind they are and where they happened, but not their message.

Python puts the value that was wrong into many messages (invalid literal for int(): 'the text'), and here that
value can be text of a client's packet. So the messages are left out of every log, also of those that uvicorn
writes. What the computer says about itself, such as a full disk, is kept.

What is left to the rest of the app: log ids, never names or text, and keep both out of web addresses, as each
address is logged too. tests/test_logs.py checks all of it with a real server.
"""

from __future__ import annotations

import logging
import sqlite3
import traceback

_LEFT_OUT = "(message left out: it can hold text of a packet)"


def _message(error: BaseException) -> str:
    if isinstance(error, OSError) and error.strerror:  # not the name of the file
        return f"[Errno {error.errno}] {error.strerror}"
    return str(error) if isinstance(error, sqlite3.Error) else _LEFT_OUT  # these name tables, not values


def describe(error: BaseException, seen: set[int] | None = None) -> str:
    """Like a traceback: the error it came from first, then where this one happened, and its kind."""
    seen = set() if seen is None else seen
    seen.add(id(error))
    parts = []
    before = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    if before is not None and id(before) not in seen:
        parts.append(describe(before, seen) + "\n\nand after that:\n")
    parts.append("Traceback (most recent call last):\n" + "".join(traceback.format_tb(error.__traceback__)))
    module = type(error).__module__.removeprefix("builtins")
    parts.append(f"{module + '.' if module else ''}{type(error).__qualname__}: {_message(error)}")
    if isinstance(error, BaseExceptionGroup):
        parts += [f"\n\none of several:\n{describe(e, seen)}" for e in error.exceptions if id(e) not in seen]
    return "".join(parts)


def install() -> None:
    """Every log record gets its error text here, before any program that writes it can make its own."""
    make = logging.getLogRecordFactory()
    if getattr(make, "without_messages", False):
        return

    def record(*args, **kwargs) -> logging.LogRecord:
        made = make(*args, **kwargs)
        if made.exc_info and made.exc_info[1] is not None:
            made.exc_text = describe(made.exc_info[1])  # logging writes this when it is there
        return made

    record.without_messages = True
    logging.setLogRecordFactory(record)
