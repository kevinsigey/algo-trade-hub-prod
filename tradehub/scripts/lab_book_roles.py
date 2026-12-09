"""Book roles: list (default) or apply the switch-offs that put each idea on its kind's book.

    python -m tradehub.scripts.lab_book_roles            # dry run, writes nothing
    python -m tradehub.scripts.lab_book_roles --apply    # only after Kevin has read the dry run
"""
from __future__ import annotations

import sys

from tradehub import snapshots
from tradehub.stock_lab import books


def _kinds() -> dict[int, str]:
    snap = snapshots.read_snapshot("stock_lab", max_age_seconds=7 * 86400)
    if snap is None:
        raise SystemExit("no stock_lab snapshot in the last 7 days: run tradehub.scripts.stock_lab_run first")
    return {r["idea_id"]: r["kind"] for r in snap["payload"].get("board", []) if r.get("idea_id") is not None}


def main(argv: list[str], *, supa=None, kinds: dict[int, str] | None = None) -> list[tuple[str, int]]:
    if supa is None:
        from tradehub.core.env import load_local_env
        from tradehub.core.supabase_client import get_client
        load_local_env()
        supa = get_client()
    kinds = _kinds() if kinds is None else kinds
    moves = books.role_moves(books.activations_by_book(supa), kinds)
    apply = "--apply" in argv
    for book, idea_id in moves:
        print(f"{'OFF' if apply else 'would switch off'}: {book} {idea_id} ({kinds[idea_id]} belongs on "
              f"{books.ROLE[kinds[idea_id]]})", flush=True)
        if apply:
            from tradehub.workshop import store
            store.set_auto_book(supa, book, idea_id, False, by=books.ROLES_BY)
    print(f"{len(moves)} move(s){'' if apply else ' (dry run: nothing written)'}")
    return moves


if __name__ == "__main__":
    main(sys.argv[1:])
