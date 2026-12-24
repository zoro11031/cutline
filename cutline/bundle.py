"""Read matched print PDFs, physical cut SVGs and registration settings."""
from __future__ import annotations

import dataclasses
import io
import math
import pathlib
import tempfile
import zipfile

from . import files, geometry, graphtec, importer, regmarks, sheet

STICKER_FORMAT = 'scc-sticker-print'
# The format id card print bundles carry in registration.json. It is part of
# the file format, so it stays as written.
CARD_FORMAT = 'proxypress-cameo'

MAX_MANIFEST_BYTES = 1_048_576
MAX_SVG_BYTES = 50 * 1024 * 1024
MAX_CUT_FILE_BYTES = 50 * 1024 * 1024
MAX_PDF_BYTES = 250 * 1024 * 1024
_CHUNK_BYTES = 65536


class BundleError(ValueError):
    pass


def _copy_limited(src, dst, max_bytes: int, label: str) -> None:
    total = 0
    while True:
        chunk = src.read(_CHUNK_BYTES)
        if not chunk:
            return
        total += len(chunk)
        if total > max_bytes:
            raise BundleError(f'{label} exceeds the {max_bytes // (1024 * 1024)} MiB size limit.')
        dst.write(chunk)


def _read_limited(src, max_bytes: int, label: str) -> bytes:
    buf = io.BytesIO()
    _copy_limited(src, buf, max_bytes, label)
    return buf.getvalue()


@dataclasses.dataclass(frozen=True)
class Bundle:
    path: pathlib.Path
    signature: tuple
    pdf: str
    rows: tuple[dict, ...]
    layout: dict
    turned: bool
    mat_size: tuple[float, float]

    def row(self, number=None):
        if number is None and len(self.rows) == 1:
            return self.rows[0]
        for row in self.rows:
            if row['sheet'] == number:
                return row
        raise BundleError('Choose --bundle-sheet from ' +
                          ', '.join(str(row['sheet']) for row in self.rows) + '.')

    @property
    def first_cut(self):
        """The position of the first sheet with something to cut."""
        return next(number for number, row in enumerate(self.rows) if row['cards'])

    def describe(self, row):
        """'Sheet 2 (row 1, column 2) · PDF front page 2'; the place is only for a tiled design."""
        place = f' (row {row["tile"][0]}, column {row["tile"][1]})' if 'tile' in row else ''
        return f'Sheet {row["sheet"]}{place} · PDF front page {row["frontPage"]}'

    def artwork(self, row):
        self.check_current()
        if 'svg' not in row:
            raise BundleError('This Print & Cut file has a legacy cut file. Export a current Print & Cut file with a cut SVG for direct cutting.')
        if not row['cards']:
            raise BundleError(f'Sheet {row["sheet"]} has nothing to cut. Print it, then choose another sheet.')
        try:
            with zipfile.ZipFile(self.path) as archive:
                info = archive.getinfo(row['svg'])
                if info.file_size > MAX_SVG_BYTES:
                    raise BundleError(f'Sheet {row["sheet"]} SVG exceeds the {MAX_SVG_BYTES // (1024 * 1024)} MiB size limit.')
                with archive.open(info) as stream:
                    raw = _read_limited(stream, MAX_SVG_BYTES, f'Sheet {row["sheet"]} SVG')
        except BundleError:
            raise
        except (OSError, ValueError, KeyError, *files.ARCHIVE_ERRORS) as exc:
            raise BundleError(f'Could not read sheet {row["sheet"]} SVG: {exc}') from exc
        try:
            imported = importer.load_svg(io.BytesIO(raw))
        except importer.ImportError_ as exc:
            raise BundleError(f'Could not read sheet {row["sheet"]} SVG: {exc}') from exc
        if (len(imported.paths) != row['cards'] or not imported.page_size_mm
                or any(abs(actual - expected) > 0.01
                       for actual, expected in zip(imported.page_size_mm, self.mat_size))):
            raise BundleError(f'Sheet {row["sheet"]} SVG does not match the export.')
        return imported

    def marks(self):
        opts = self.layout
        return regmarks.marks(*self.mat_size, opts['mark_inset_mm'], opts['mark_length_mm'],
                              opts['mark_thickness_mm'], opts['pattern'], insets_mm=opts['mark_insets_mm'],
                              square_mm=opts.get('mark_square_mm', regmarks.SQUARE_MM),
                              anchor=opts.get('mark_anchor', regmarks.CENTER))

    def mat_placement(self):
        orientation = 'portrait' if self.layout['portrait'] else 'landscape'
        square = ' The black square goes at the top-left.' if self.layout['pattern'] == regmarks.THREE else ''
        mat = self.layout.get('mat', 'auto')
        if mat == 'none':
            return f'Load the printed front face-up in {orientation}, aligned with the cutter’s loading guide.{square}'
        mat_note = f' Mat: {graphtec.MAT_OPTIONS[mat]}.' if mat not in ('auto', 'none') else ''
        return (f"Load the printed front face-up in {orientation}, aligned with "
                f"the top-left of the mat grid.{square}{mat_note}")

    def near_marks(self, row):
        hints = row.get('nearMarks')
        if not isinstance(hints, list):
            return None
        names = (('top-left square', 'top-right L', 'bottom-left L')
                 if self.layout['pattern'] == regmarks.THREE else
                 ('top-left L', 'top-right L', 'bottom-left L', 'bottom-right L'))
        return tuple(name for name in names if name in hints)

    @staticmethod
    def cut_file_name(row):
        number = row['sheet']
        name = row.get('cutFile') or row.get('svg')
        if name not in (f'sheet-{number}.studio3', f'sheet-{number}.dxf', f'sheet-{number}.svg'):
            raise BundleError(f'Sheet {number} has no matching cut file.')
        return name

    def save_cut_file(self, row, path):
        """Export the paired cut file unchanged to a user-selected path."""
        return self._save_member(self.cut_file_name(row), path)

    def save_print_pdf(self, path):
        return self._save_member(self.pdf, path)

    def _save_member(self, name, path):
        self.check_current()
        target = pathlib.Path(path)
        if target.resolve() == self.path.resolve():
            raise BundleError("Choose a destination separate from the source file.")
        limit = MAX_PDF_BYTES if name.lower().endswith('.pdf') else MAX_CUT_FILE_BYTES
        try:
            with zipfile.ZipFile(self.path) as archive:
                info = archive.getinfo(name)
                if info.file_size > limit:
                    raise BundleError(f'{name} exceeds the {limit // (1024 * 1024)} MiB size limit.')
                with archive.open(info) as source, files.replacing(target) as temporary, \
                        open(temporary, 'wb') as destination:
                    _copy_limited(source, destination, limit, name)
        except BundleError:
            raise
        except (OSError, KeyError, *files.ARCHIVE_ERRORS) as exc:
            raise BundleError(f'Could not save {name}: {exc}') from exc
        return target

    def check_current(self):
        try:
            if _signature(self.path) == self.signature:
                return
        except OSError:
            pass
        raise BundleError('The Print & Cut file changed on disk. Open the current export again.')

    def measure(self, row, marks, dpi):
        self.check_current()
        last = self.rows[-1]
        expected_pages = last['backPage'] or last['frontPage']
        try:
            with zipfile.ZipFile(self.path) as archive:
                info = archive.getinfo(self.pdf)
                if info.file_size > MAX_PDF_BYTES:
                    raise BundleError(f'{self.pdf} exceeds the {MAX_PDF_BYTES // (1024 * 1024)} MiB size limit.')
                with archive.open(info) as src, tempfile.TemporaryDirectory() as tmp:
                    pdf = pathlib.Path(tmp) / 'sheet.pdf'
                    with pdf.open('wb') as dst:
                        _copy_limited(src, dst, MAX_PDF_BYTES, self.pdf)
                    image = sheet.render(pdf, row['frontPage'], dpi, color=True)
                    turn = (270 if self.layout['portrait'] else 90) if self.turned else 0
                    if turn:
                        image = image.rotate(turn, expand=True)
                    size = (marks.sheet_w_mm, marks.sheet_h_mm)
                    if any(abs(px - mm * dpi / geometry.MM_PER_INCH) > 1.5 for px, mm in zip(image.size, size)):
                        raise BundleError('The PDF front page size does not match the cutter sheet.')
                    report = sheet.measure(pdf, marks, page=row['frontPage'], dpi=dpi,
                                           image=image, swap_page_axes=self.turned,
                                           expected_pages=expected_pages)
        except BundleError:
            raise
        except (OSError, ValueError, KeyError, *files.ARCHIVE_ERRORS) as exc:
            raise BundleError(f'Could not measure {self.pdf}: {exc}') from exc
        return dataclasses.replace(report, pdf=self.pdf), image


def _signature(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def load(path):
    path = pathlib.Path(path).expanduser()
    try:
        signature = _signature(path)
        with zipfile.ZipFile(path) as archive:
            entries = set(archive.namelist())
            if 'registration.json' not in entries:
                raise BundleError('This file is missing registration data. Open a Print & Cut file.')
            with archive.open('registration.json') as manifest:
                raw_manifest = manifest.read(MAX_MANIFEST_BYTES + 1)
                if len(raw_manifest) > MAX_MANIFEST_BYTES:
                    raise BundleError('The Print & Cut registration manifest is too large.')
                data = files.parse_json(raw_manifest)
        legacy = 'format' not in data and 'version' not in data
        format_id = data.get('format')
        # 2: separate insets; 3: the square's size and the L placement (StencilCraft's marks).
        sticker = format_id == STICKER_FORMAT and data.get('version') in (1, 2, 3)
        if (data['units'], data['origin']) != ('mm', 'top left') or (
                not legacy and not sticker and (format_id, data.get('version')) != (CARD_FORMAT, 1)):
            raise BundleError('This Print & Cut export version is unsupported.')
        pdf, page, mat, reg, rows = (data[key] for key in
                                   ('pdf', 'pdfPage', 'mat', 'registration', 'sheets'))
        if not pdf.lower().endswith('.pdf') or pdf not in entries or not rows:
            raise BundleError('The Print & Cut file must contain a PDF and at least one sheet.')
        portrait = mat['orientation'] == 'portrait'
        width, height = float(mat['width']), float(mat['height'])
        turned = mat['orientation'] != page['orientation']
        expected = (height, width) if turned else (width, height)
        if (any(o['orientation'] not in ('portrait', 'landscape') for o in (mat, page)) or
                portrait != ((width <= height) if sticker else (width < height)) or
                any(not math.isclose(float(page[k]), value, abs_tol=0.01)
                    for k, value in zip(('width', 'height'), expected))):
            raise BundleError('The PDF and cutter orientations do not match the sheet dimensions.')
        # SCM's raster page can be one layout pixel smaller than nominal paper.
        # Recognize the paper name while retaining the PDF and SVG's frame.
        matched_sheet = geometry.match_sheet((width, height))
        if not sticker and matched_sheet is None:
            raise BundleError('This paper size is unavailable in Cutline.')
        # A design split across sheets has a row for each, and some may only print.
        tiled = sticker and isinstance(data.get('tiles'), dict)
        paper = matched_sheet[0] if matched_sheet else 'Document Size'
        cutting_mat = data.get('cuttingMat', 'auto')
        if sticker and (not all(1 <= edge <= 1000 for edge in (width, height)) or turned
                        or cutting_mat not in graphtec.MAT_OPTIONS or (len(rows) != 1 and not tiled)):
            raise BundleError('Invalid paper size, mat or page count for a sticker sheet.')
        pattern = {3: regmarks.THREE, 4: regmarks.FOUR}[reg['pattern']]
        inset, arm, weight = (float(reg[k]) for k in ('inset', 'armLength', 'thickness'))
        shaped = sticker and data['version'] == 3
        # Only a version 3 file can say where its marks sit at the paper edge (inset 0).
        lowest = 0 if shaped else 1e-9
        if (not (lowest <= inset < min(width, height)/2) or
                regmarks.clamp(inset, arm, weight) != (inset, arm, weight)):
            raise BundleError('The registration settings are outside the cutter range.')
        insets = None
        if 'insets' in reg:
            insets = tuple(float(reg['insets'][side]) for side in regmarks.INSET_SIDES)
            if (not sticker or data['version'] < 2 or max(insets) != inset or
                    not all(lowest <= side < min(width, height)/2 for side in insets)):
                raise BundleError('The registration settings are outside the cutter range.')
        shape = {}
        if shaped:
            square, anchor = float(reg.get('square', regmarks.SQUARE_MM)), regmarks.ANCHOR_ALIASES.get(reg.get('anchor'), reg.get('anchor', regmarks.CENTER))
            if not regmarks.SQUARE.allows(square) or anchor not in regmarks.ANCHORS:
                raise BundleError('The registration settings are outside the cutter range.')
            shape = dict(mark_square_mm=square, mark_anchor=anchor)
        seen = set()
        page_number = 1
        for row in rows:
            n = row['sheet']
            svg = row.get('svg')
            cut_file = row.get('cutFile')
            valid_source = (svg == f'sheet-{n}.svg' and svg in entries) or (
                legacy and svg is None and cut_file in (f'sheet-{n}.studio3', f'sheet-{n}.dxf') and cut_file in entries)
            if (any(type(row[key]) is not int or row[key] < (0 if tiled and key == 'cards' else 1)
                    for key in ('sheet', 'frontPage', 'cards')) or n in seen or
                    row['frontPage'] != page_number or
                    (row['backPage'] is not None and
                     (type(row['backPage']) is not int or row['backPage'] != page_number+1)) or
                    not valid_source):
                raise BundleError(f'Sheet {n} has an invalid PDF page mapping or is missing its matching cut file.')
            seen.add(n)
            page_number += 2 if row['backPage'] is not None else 1
            if tiled and (not isinstance(row.get('tile'), list) or len(row['tile']) != 2
                          or any(type(place) is not int or place < 1 for place in row['tile'])):
                raise BundleError(f'Sheet {n} is missing its place in the tiled design.')
        if not any(row['cards'] for row in rows):
            raise BundleError('The Print & Cut file has no cut paths.')
    except BundleError:
        raise
    except files.ARCHIVE_ERRORS as exc:
        raise BundleError('This file could not be opened as a Print & Cut file.') from exc
    except KeyError as exc:
        raise BundleError(f'The Print & Cut file is missing a required registration field ({exc.args[0]}).') from exc
    except (AttributeError, OSError, OverflowError, TypeError, ValueError) as exc:
        raise BundleError(f'Could not read the Print & Cut file: {exc}') from exc
    layout = dict(sheet=paper, portrait=portrait, use_document_page=not legacy, mark_inset_mm=inset,
                  mark_insets_mm=insets, mark_length_mm=arm, mark_thickness_mm=weight, pattern=pattern, **shape)
    if sticker:
        layout['mat'] = cutting_mat
    return Bundle(path, signature, pdf, tuple(rows), layout, turned, (width, height))
