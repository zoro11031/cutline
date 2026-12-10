"""New Document: the presets the dialog offers and the page each creates, shared
by both frontends. A preset only sets up what Page Setup already can: the page
size and orientation, the cutting mat and whether the page has registration
marks. A card layout's page has that layout's own marks. The sizes a person
creates are kept as Recent in the settings.
"""

from dataclasses import dataclass, replace
from functools import lru_cache

from . import config, editor_model, geometry, graphtec, job, layout_presets, regmarks

RECENT, MATS, PAPER, PRINT_AND_CUT = "Recent", "Cut Mats", "Paper and Card", "Print and Cut"
GROUPS = (RECENT, MATS, PAPER, PRINT_AND_CUT)

# The simple mark each card is drawn with, beside the page outline at its aspect.
PAGE, GRID, CARDS, MARKS = "page", "grid", "cards", "marks"

UNITS = {"mm": 1.0, "in": 25.4}
RECENT_LIMIT = 8
MIN_MM, MAX_MM = 1.0, 1000.0   # Page Setup's own range


@dataclass(frozen=True)
class Preset:
    key: str
    group: str
    name: str
    width: float          # mm, as the page is oriented
    height: float
    mat: str = "auto"     # a graphtec.MAT_OPTIONS key
    registration: bool = False
    mark: str = PAGE
    layout: str = ""      # a card layout's key (LAYOUTS): its page has that layout's marks

    @property
    def portrait(self):
        return self.width <= self.height

    def size_text(self, unit="mm"):
        return size_text(self.width, self.height, unit)


def size_text(width, height, unit="mm"):
    """'215.9 × 279.4 mm' or '8.50 × 11.00 in'."""
    if unit == "in":
        return f"{width / 25.4:.2f} × {height / 25.4:.2f} in"
    return f"{width:g} × {height:g} mm"


def _mat_presets():
    found = []
    for key, (_command, width, height) in graphtec.MATS.items():
        label = graphtec.MAT_OPTIONS[key]
        found.append(Preset(f"mat:{key}", MATS, label, width, height, mat=key, mark=GRID))
    return found


def _paper_presets():
    found = [Preset(f"sheet:{name}", PAPER, name, sheet.portrait_width_mm, sheet.portrait_height_mm)
             for name, sheet in geometry.SHEETS.items()]
    # Cutline's card layouts: the sheet each prints on, turned as it prints, with marks.
    for key, layout in layout_presets.CARD_LAYOUTS.items():
        options = layout.options()
        sheet = geometry.SHEETS[options["sheet"]]
        portrait = bool(options["portrait"])
        width, height = sheet.size(portrait)
        found.append(Preset(f"cards:{key}", PAPER, layout.name, width, height, registration=True, mark=CARDS,
                            layout=key))
    for key, layout in layout_presets.BUILTIN.items():
        sheet = geometry.SHEETS[layout.sheet]
        width, height = sheet.size(False)
        found.append(Preset(f"cards:{key}", PAPER, layout.name, width, height, registration=True, mark=CARDS,
                            layout=key))
    return found


# The card layouts a preset can name, by key.
LAYOUTS = {**layout_presets.CARD_LAYOUTS, **layout_presets.BUILTIN}


@lru_cache(maxsize=None)
def layout_registration(key):
    """The marks the card layout `key` prints, as Page Setup's settings: its own
    inset, arm and line, as Send builds them for that layout (job.build)."""
    return editor_model.Registration.from_marks(job.build(**LAYOUTS[key].options()).marks)


def _print_and_cut_presets():
    found = []
    for name, sheet in geometry.SHEETS.items():
        if not sheet.printable:
            continue
        for portrait in (True, False):
            width, height = sheet.size(portrait)
            orientation = "portrait" if portrait else "landscape"
            found.append(Preset(f"print:{name}:{orientation}", PRINT_AND_CUT, f"{name} {orientation}",
                                width, height, registration=True, mark=MARKS))
    return found


def recent_pages():
    """The pages created before, newest first, from the settings."""
    raw = config.load_settings().get("recent_pages")
    found = []
    if not isinstance(raw, list):
        return found
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        try:
            width, height = float(item["width"]), float(item["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (MIN_MM <= width <= MAX_MM and MIN_MM <= height <= MAX_MM):
            continue
        mat = item.get("mat") if item.get("mat") in graphtec.MAT_OPTIONS else "auto"
        name = str(item.get("name") or size_text(width, height))
        registration = bool(item.get("registration"))
        layout = item.get("layout") if registration and isinstance(item.get("layout"), str) else ""
        layout = layout if layout in LAYOUTS else ""
        found.append(Preset(f"recent:{index}", RECENT, name, width, height, mat=mat, registration=registration,
                            mark=MARKS if registration else PAGE, layout=layout))
    return found[:RECENT_LIMIT]


def remember_page(name, width, height, mat="auto", registration=False, layout=""):
    """Keep a created page in Recent (newest first, RECENT_LIMIT kept, no repeats).
    A card layout's page keeps the layout's key, so it is made with its marks again."""
    entry = {"name": str(name or size_text(width, height)), "width": round(float(width), 3),
             "height": round(float(height), 3), "mat": mat, "registration": bool(registration)}
    if registration and layout:
        entry["layout"] = layout
    with config._SETTINGS_LOCK:
        data = config.load_settings()
        previous = data.get("recent_pages")
        previous = [item for item in previous if isinstance(item, dict)] if isinstance(previous, list) else []
        same = [item for item in previous
                if (item.get("width"), item.get("height"), item.get("mat"), bool(item.get("registration")),
                    item.get("layout", "")) == (entry["width"], entry["height"], entry["mat"], entry["registration"],
                                                entry.get("layout", ""))]
        data["recent_pages"] = [entry, *(item for item in previous if item not in same)][:RECENT_LIMIT]
        return config.save_settings(data)


def presets():
    """Every preset by group, Recent first (empty until a page has been created)."""
    return {RECENT: recent_pages(), MATS: _mat_presets(), PAPER: _paper_presets(),
            PRINT_AND_CUT: _print_and_cut_presets()}


def first_preset(groups=None):
    """The card the dialog selects when it opens: the newest Recent, else Letter."""
    groups = groups or presets()
    if groups[RECENT]:
        return groups[RECENT][0]
    return next(preset for preset in groups[PAPER] if preset.key == "sheet:Letter")


@dataclass(frozen=True)
class Details:
    """What the dialog's details show for a preset: edited, they still make a page."""
    name: str
    width: float      # in the unit
    height: float
    unit: str = "mm"
    portrait: bool = True
    mat: str = "auto"
    registration: bool = False
    layout: str = ""  # the preset's card layout, whose marks the page gets while it has marks

    @classmethod
    def of(cls, preset, unit="mm"):
        scale = UNITS[unit]
        return cls(preset.name, preset.width / scale, preset.height / scale, unit, preset.portrait,
                   preset.mat, preset.registration, preset.layout)

    def in_unit(self, unit):
        if unit == self.unit:
            return self
        scale = UNITS[self.unit] / UNITS[unit]
        return replace(self, width=self.width * scale, height=self.height * scale, unit=unit)

    def turned(self, portrait):
        """The same page the other way up: width and height swap."""
        if portrait == (self.width <= self.height):
            return replace(self, portrait=portrait)
        return replace(self, width=self.height, height=self.width, portrait=portrait)

    def size_mm(self):
        scale = UNITS[self.unit]
        return round(self.width * scale, 3), round(self.height * scale, 3)

    def problem(self):
        """Why Create is off, or None."""
        width, height = self.size_mm()
        if not (MIN_MM <= width <= MAX_MM and MIN_MM <= height <= MAX_MM):
            return f"Width and height must be between {MIN_MM:g} and {MAX_MM:g} mm."
        if self.mat not in graphtec.MAT_OPTIONS:
            return "Choose a cutting mat."
        return None


def registration_for(details):
    """The marks the page gets: none, its card layout's own, or Page Setup's defaults."""
    if not details.registration:
        return None
    if details.layout:
        return layout_registration(details.layout)
    width, height = details.size_mm()
    return editor_model.Registration.from_marks(regmarks.marks(width, height))


def marks_text(details):
    """The details' summary of the marks: '' without them, the inset and arm with them."""
    registration = registration_for(details)
    if registration is None:
        return ""
    return f" · registration marks, {registration.inset_mm:g} mm inset, {registration.length_mm:g} mm arms"


def project_for(details):
    """The blank page a New Document makes: what Page Setup would set up."""
    width, height = details.size_mm()
    return editor_model.Project(width, height, (), registration_for(details), details.mat)


def mark_geometry(mark, width, height):
    """The simple mark on a card, as lines in page units (0..width, 0..height):
    a mat's grid, a card layout's cards, registration marks, or a page's fold."""
    lines = []
    if mark == GRID:
        step = max(width, height) / 6
        x = step
        while x < width:
            lines.append(((x, 0), (x, height)))
            x += step
        y = step
        while y < height:
            lines.append(((0, y), (width, y)))
            y += step
    elif mark == CARDS:
        across, down = (4, 2) if width >= height else (3, 3)
        margin = min(width, height) * 0.1
        cell_w = (width - 2 * margin) / across
        cell_h = (height - 2 * margin) / down
        for row in range(down):
            for column in range(across):
                x0, y0 = margin + column * cell_w, margin + row * cell_h
                x1, y1 = x0 + cell_w * 0.86, y0 + cell_h * 0.86
                lines.extend((((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))))
    elif mark == MARKS:
        inset, arm = min(width, height) * 0.08, min(width, height) * 0.16
        lines.append(((inset, inset), (inset + arm, inset)))
        lines.append(((inset, inset), (inset, inset + arm)))
        lines.append(((width - inset - arm, height - inset), (width - inset, height - inset)))
        lines.append(((width - inset, height - inset), (width - inset, height - inset - arm)))
        lines.append(((inset, height - inset - arm), (inset, height - inset)))
        lines.append(((inset, height - inset), (inset + arm, height - inset)))
    else:
        fold = min(width, height) * 0.22
        lines.append(((width - fold, 0), (width - fold, fold)))
        lines.append(((width - fold, fold), (width, fold)))
    return lines
