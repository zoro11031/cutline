"""Letters of one text object that differ from the rest in font, size, bold, italic or underline.

A TextSpec's own style is the style of its first letter. Its runs give the letters that differ, as
(start, end, family, size_mm, bold, italic, underline), in order and without overlaps."""

from dataclasses import replace

STYLE = ("family", "size_mm", "bold", "italic", "underline")
SIZE_TOLERANCE_MM = 0.02  # a size field shows 0.1 pt (0.035 mm) steps, so it can be this far from the size it shows


def style(spec):
    return tuple(getattr(spec, name) for name in STYLE)


def letters(spec):
    """The style of each letter."""
    out = [style(spec)] * len(spec.value)
    for start, end, *run in spec.runs:
        out[start:end] = [tuple(run)] * (end - start)
    return out


def sections(spec):
    """The text as (start, end, style) stretches of one style."""
    out = []
    for i, one in enumerate(letters(spec)):
        if out and out[-1][2] == one:
            out[-1][1] = i + 1
        else:
            out.append([i, i + 1, one])
    return tuple(tuple(section) for section in out)


def _with(spec, value, styles):
    if not styles:
        return replace(spec, value=value, runs=())
    base = replace(spec, value=value, runs=(), **dict(zip(STYLE, styles[0])))
    runs = tuple((start, end, *one) for start, end, one in sections(
        replace(base, runs=tuple((i, i + 1, *one) for i, one in enumerate(styles)))) if one != styles[0])
    return replace(base, runs=runs)


def without_underline(spec):
    return replace(spec, underline=False, runs=tuple((*run[:-1], False) for run in spec.runs))


def underlined(spec):
    return spec.underline or any(run[-1] for run in spec.runs)


def families(spec):
    return {spec.family, *(run[2] for run in spec.runs)}


def retyped(spec, value, caret=None):
    """The text edited to `value`: letters that stay keep their style, and new ones take the style of the
    letter before them. `caret` is where the cursor stands after the edit, which settles which of several
    equal letters was typed."""
    old = spec.value
    if value == old:
        return spec
    tail = 0
    if caret is not None and old.endswith(value[caret:]):
        tail = len(value) - caret
    else:
        while tail < min(len(old), len(value)) and old[-1 - tail] == value[-1 - tail]:
            tail += 1
    head, limit = 0, min(len(old), len(value)) - tail
    while head < limit and old[head] == value[head]:
        head += 1
    styles = letters(spec)
    beside = styles[head - 1] if head else styles[0] if styles else style(spec)
    kept = styles[len(old) - tail:]
    return _with(spec, value, styles[:head] + [beside] * (len(value) - head - tail) + kept)


def shown(spec, span=None):
    """What a style panel shows for the letters in `span` (start, end), or for all of them: the first one's
    font and size, and bold, italic or underline when every letter has it."""
    chosen = letters(spec)[slice(*span)] if span else letters(spec)
    if not chosen:
        chosen = [style(spec)]
    family, size, *_ = chosen[0]
    return replace(spec, runs=(), family=family, size_mm=size,
                   **{name: all(one[i] for one in chosen) for i, name in enumerate(STYLE) if i >= 2})


def restyled(spec, wanted, span=None):
    """`spec` with the changes a panel made to what `shown` gave it. A change of font, size, bold, italic or
    underline reaches the letters in `span`, or all of them; every other option belongs to the whole text."""
    before = shown(spec, span)
    changes = {i: getattr(wanted, name) for i, name in enumerate(STYLE)
               if getattr(wanted, name) != getattr(before, name)
               and not (name == "size_mm" and abs(wanted.size_mm - before.size_mm) < SIZE_TOLERANCE_MM)}
    start, end = span or (0, len(spec.value))
    styles = [tuple(changes.get(i, old) for i, old in enumerate(one)) if start <= at < end else one
              for at, one in enumerate(letters(spec))]
    whole = replace(wanted, value=spec.value, runs=())
    if not styles:
        return replace(whole, **{name: changes.get(i, getattr(spec, name)) for i, name in enumerate(STYLE)})
    return _with(whole, spec.value, styles)
