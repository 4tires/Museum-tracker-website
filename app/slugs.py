"""Readable museum addresses: /museums/louvre-paris instead of /museums/7.

The slug is made once, when the museum is created, and never changes after
that (renaming a museum must not break links people saved). It is never all
digits, so a slug can't be mistaken for an old numeric id.
"""

import re
import unicodedata

MAX_SLUG = 80


def slugify(text: str) -> str:
    """"Museu Nacional de Arte Antiga" -> "museu-nacional-de-arte-antiga"."""
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    words = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return words[:MAX_SLUG].strip("-")


def make_slug(name: str, city: str, taken) -> str:
    """A slug for this museum that is not in `taken`: name, then name-city, then name-city-2 ..."""
    base = slugify(name) or "museum"
    if base.isdigit():
        base = f"museum-{base}"
    candidates = [base]
    if slugify(city):
        candidates.append(f"{base}-{slugify(city)}"[:MAX_SLUG].strip("-"))
    for candidate in candidates:
        if candidate not in taken:
            return candidate
    n = 2
    while f"{candidates[-1]}-{n}" in taken:
        n += 1
    return f"{candidates[-1]}-{n}"
