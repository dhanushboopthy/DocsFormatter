"""The names an admin gave to saved layouts. One without a name is shown as "Layout 2"."""

from __future__ import annotations

from app.db import connect


def all_names() -> dict[str, str]:
    with connect() as db:
        return dict(tuple(row) for row in db.execute("SELECT layout, name FROM layout_names"))


def give(layout: str, name: str) -> None:
    """An empty name takes the given one away."""
    with connect() as db:
        if name:
            db.execute("INSERT INTO layout_names VALUES (?, ?) ON CONFLICT (layout) DO UPDATE SET name = excluded.name",
                       (layout, name))
        else:
            db.execute("DELETE FROM layout_names WHERE layout = ?", (layout,))
