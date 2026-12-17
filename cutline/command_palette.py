"""Shared command palette model and fuzzy matching for Qt and GTK workspaces."""

from dataclasses import dataclass
from typing import Callable, Sequence


@dataclass(frozen=True)
class PaletteCommand:
    """One executable entry in the Command Palette."""
    label: str
    category: str
    callback: Callable[[], None]
    shortcut: str = ""
    keywords: str = ""


def _subsequence_score(needle: str, haystack: str) -> int | None:
    """Return a positive score if `needle` is a subsequence of `haystack`, else None."""
    if not needle:
        return 0
    pos = 0
    consecutive = 0
    best_run = 0
    first = -1
    for ch in needle:
        idx = haystack.find(ch, pos)
        if idx < 0:
            return None
        if first < 0:
            first = idx
        if idx == pos:
            consecutive += 1
        else:
            consecutive = 1
        if consecutive > best_run:
            best_run = consecutive
        pos = idx + 1
    return 10 + best_run * 4 - min(first, 10)


def score_command(query: str, command: PaletteCommand) -> int | None:
    """Score `command` against `query`. Higher is better; None means no match."""
    tokens = [tok for tok in query.strip().lower().split() if tok]
    if not tokens:
        return 0
    label = command.label.lower()
    category = command.category.lower()
    extra = f"{label} {category} {command.keywords.lower()}"
    words = label.split()
    total = 0
    for token in tokens:
        if label == token:
            total += 200
        elif label.startswith(token):
            total += 140
        elif any(word.startswith(token) for word in words):
            total += 110
        elif token in label:
            total += 80
        elif token in category:
            total += 55
        elif token in extra:
            total += 45
        else:
            sub = _subsequence_score(token, label)
            if sub is None:
                return None
            total += sub
    return total


def filter_commands(query: str, commands: Sequence[PaletteCommand], *, limit: int = 40) -> list[PaletteCommand]:
    """Return matching commands ordered by relevance, preserving original order on ties."""
    if not query or not query.strip():
        return list(commands[:limit])
    scored = []
    for index, cmd in enumerate(commands):
        score = score_command(query, cmd)
        if score is not None:
            scored.append((-score, index, cmd))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in scored[:limit]]
