"""Printed-sheet presets, separate from material/blade presets.

Source: the eight-up centered card sheet and STUDIO3_ARMS. These presets
describe printed geometry; they make no claim about a physical cut.
"""
import dataclasses
from functools import lru_cache
import json
from pathlib import Path

from . import config, importer, regmarks, template

_SCM_SOURCE = "Silhouette Card Maker template"


DEFAULT_KEY = 'default'
PORTRAIT_KEY = 'default-portrait'


class DefaultLayout:
    name = 'Letter · Standard (8 cards)'

    @staticmethod
    def options():
        return dict(sheet=config.DEFAULT_SHEET, card=config.DEFAULT_CARD, portrait=None,
                    engine='scm', mode=template.ROUNDED, radius_mm=3.2,
                    mark_inset_mm=10.0, mark_length_mm=None, mark_thickness_mm=1.0,
                    pattern=regmarks.THREE, bleed_mm=0.0)


class PortraitLayout:
    """Card Maker's borderless standard sheet: nine cards, 3x3, portrait,
    marks at the 3.5 mm inset. The arm comes from the bundled borderless
    template for the chosen sheet (see job.build), and the 3 mm corner is
    the template's own."""

    name = 'Letter · Standard portrait (9 cards)'

    @staticmethod
    def options():
        return dict(DefaultLayout.options(), portrait=True, radius_mm=3.0,
                    mark_inset_mm=regmarks.BORDERLESS_INSET_MM)


CARD_LAYOUTS = {DEFAULT_KEY: DefaultLayout(), PORTRAIT_KEY: PortraitLayout()}


def matching_card_layout(options):
    """The card-layout preset these options are, or None."""
    if (options["imported"] is not None or options["skip"]
            or not options["registration"] or not options["auto_search"]):
        return None
    for key, layout in CARD_LAYOUTS.items():
        if all(options[name] == value for name, value in layout.options().items()):
            return key
    return None


def uses_default(options):
    return matching_card_layout(options) == DEFAULT_KEY


def borderless_arm_mm(sheet):
    """The arm Card Maker prints on its borderless standard sheet, or None."""
    published = available().get(f"scm-{sheet.lower()}-standard-borderless")
    return published.arm_mm if published is not None else None


@dataclasses.dataclass(frozen=True)
class LayoutPreset:
    name: str
    sheet: str
    arm_mm: float

    def options(self):
        return dict(sheet=self.sheet, card='standard', portrait=False,
                    engine='centered', mode=template.ROUNDED,
                    radius_mm=3.2, mark_inset_mm=10.0, mark_length_mm=self.arm_mm,
                    mark_thickness_mm=1.0, pattern=regmarks.THREE,
                    bleed_mm=0.625)


BUILTIN = {
    'mtg-cameo-letter': LayoutPreset('Letter · MTG Cameo', 'Letter', 8.0264),
    'mtg-cameo-a4': LayoutPreset('A4 · MTG Cameo', 'A4', 9.398),
}


@dataclasses.dataclass(frozen=True)
class PublishedTemplate:
    name: str
    source: str
    sheet: str
    size: tuple[float, float]
    portrait: bool
    inset_mm: float
    arm_mm: float
    thickness_mm: float
    paths: tuple[template.CutPath, ...]

    def options(self):
        return dict(sheet=self.sheet, card='standard', portrait=self.portrait,
                    engine='scm', mode=template.ROUNDED, radius_mm=3.0,
                    mark_inset_mm=self.inset_mm, mark_length_mm=self.arm_mm,
                    mark_thickness_mm=self.thickness_mm, pattern=regmarks.THREE, bleed_mm=0)

    def artwork(self):
        xs, ys = zip(*(point for path in self.paths for point in path.points))
        return importer.Imported(self.paths, max(xs) - min(xs), max(ys) - min(ys),
                                 _SCM_SOURCE, Path(self.source).name, page_size_mm=self.size,
                                 use_document_page=True)


@lru_cache(maxsize=1)
def available():
    source = Path(__file__).with_name('assets') / 'scm' / 'cutting-templates.json'
    data = json.loads(source.read_text(encoding='utf-8'))
    result = dict(BUILTIN)
    for row in data['templates']:
        # A published card layout is cut where its sheet prints the cards: no kerf moves it,
        # as none moves the generated layout.
        paths = tuple(template.CutPath(tuple(map(tuple, ring)), True, label='Cut|#ff0000', kerf=False)
                      for ring in row['paths'])
        name = f"SCM {row['sheet']} · {row['card']} ({len(paths)})"
        if row['inset'] < 10:
            name += ' · Borderless'
        result[row['id']] = PublishedTemplate(name, row['source'], row['sheet'], tuple(row['size']),
                                               row['orientation'] == 'portrait', row['inset'], row['arm'],
                                               row['thickness'], paths)
    return result


def desktop_presets():
    return {**available(), **CARD_LAYOUTS}


def is_published(drawing):
    return drawing is not None and drawing.source == _SCM_SOURCE
