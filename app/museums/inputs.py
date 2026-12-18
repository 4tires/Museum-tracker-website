"""Reading numbers out of query strings and forms."""

from dataclasses import dataclass
from typing import Optional

MAX_DIGITS = 9     # far more than any id, minute or rating, and SQLite-safe


def whole(raw) -> Optional[int]:
    """A non-negative whole number written with 0-9 only, else None.

    str.isdigit() is not enough: it also accepts "²" and Arabic-Indic digits,
    which int() then rejects (a crash on a crafted address), and an absurdly
    long number would overflow SQLite's integers.
    """
    if isinstance(raw, str) and raw.isascii() and raw.isdigit() and len(raw) <= MAX_DIGITS:
        return int(raw)
    return None


@dataclass
class Page:
    """One page of a longer list."""
    items: list
    number: int          # 1-based, already corrected to the range that exists
    pages: int
    total: int
    first: int           # position of the first item shown (1-based), 0 when empty
    last: int

    @property
    def has_pages(self) -> bool:
        return self.pages > 1


def paginate(items, raw_page, per_page: int) -> Page:
    """Slice `items`; a missing, odd or out-of-range page number gives the nearest real page."""
    items = list(items)
    pages = max(1, -(-len(items) // per_page))
    number = min(max(whole(raw_page) or 1, 1), pages)
    start = (number - 1) * per_page
    shown = items[start:start + per_page]
    return Page(shown, number, pages, len(items), start + 1 if shown else 0, start + len(shown))
