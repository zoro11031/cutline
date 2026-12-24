"""Offline design library for saving, searching, and reusing user-owned designs."""

from __future__ import annotations

from dataclasses import dataclass
import datetime
from functools import lru_cache
import json
from pathlib import Path
import re
import shutil
from typing import Sequence
import zipfile

from . import config, editor_model, files

MAX_IMPORT_ENTRIES = 1_000
MAX_ENTRY_BYTES = 25 * 1024 * 1024


@dataclass(frozen=True)
class LibraryEntry:
    id: str
    name: str
    category: str
    tags: tuple[str, ...]
    created: str
    modified: str
    shapes_count: int
    width: float
    height: float
    file_path: Path


def library_dir(directory: Path | None = None) -> Path:
    """Return the base directory for offline design storage, creating it if needed."""
    folder = directory if directory is not None else (config.CONFIG_DIR / "library")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _sanitize_name(name: str) -> str:
    cleaned = re.sub(r'[\x00-\x1f\\/:"*?<>|]', '_', name.strip())
    if (not cleaned or len(cleaned) > 100 or ".." in name
            or name.strip().startswith(".") or "/" in name or "\\" in name):
        raise ValueError("Design name must be between 1 and 100 characters and cannot contain path traversal.")
    return cleaned


def _slug(name: str) -> str:
    slug = re.sub(r'[^a-zA-Z0-9_\-]+', '-', name.lower().strip()).strip('-')
    return slug[:40] or "design"


def parse_tags(text: str) -> list[str]:
    """Tags typed as a comma-separated list."""
    return [tag.strip() for tag in text.split(",") if tag.strip()]


def save_to_library(
    name: str,
    project_or_shapes: editor_model.Project | Sequence[editor_model.Shape],
    category: str = "User Designs",
    tags: Sequence[str] = (),
    directory: Path | None = None,
    width: float = 279.4,
    height: float = 215.9,
) -> Path:
    """Save a project or collection of shapes into the offline library."""
    clean_name = _sanitize_name(name)
    clean_category = category.strip() or "User Designs"
    clean_tags = tuple(str(t).strip() for t in tags if str(t).strip())

    if isinstance(project_or_shapes, editor_model.Project):
        project = project_or_shapes
    else:
        project = editor_model.Project(width, height, tuple(project_or_shapes))

    folder = library_dir(directory)
    slug = _slug(clean_name)
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"{slug}_{timestamp}.json"
    target = folder / filename
    counter = 1
    while target.exists():
        target = folder / f"{slug}_{timestamp}_{counter}.json"
        counter += 1

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    data = {
        "id": slug,
        "name": clean_name,
        "category": clean_category,
        "tags": list(clean_tags),
        "created": now_iso,
        "modified": now_iso,
        **editor_model.project_document(project),
    }

    return files.write(target, json.dumps(data, indent=2, allow_nan=False) + "\n")


def list_entries(
    directory: Path | None = None,
    query: str = "",
    category: str = "",
) -> list[LibraryEntry]:
    """List and filter designs saved in the offline library."""
    folder = library_dir(directory)
    query_lower = query.lower().strip()
    category_lower = category.lower().strip()
    results = []

    for path in folder.glob("*.json"):
        try:
            doc = files.parse_json(path.read_text(encoding="utf-8"))
            if not isinstance(doc, dict) or "objects" not in doc:
                continue
            name = str(doc.get("name", path.stem))
            cat = str(doc.get("category", "User Designs"))
            tags = tuple(str(t) for t in doc.get("tags", ()))
            if category_lower and cat.lower() != category_lower:
                continue
            if query_lower:
                matches_name = query_lower in name.lower()
                matches_cat = query_lower in cat.lower()
                matches_tags = any(query_lower in t.lower() for t in tags)
                if not (matches_name or matches_cat or matches_tags):
                    continue
            page = doc.get("page_mm", [279.4, 215.9])
            results.append(LibraryEntry(
                id=str(doc.get("id", path.stem)),
                name=name,
                category=cat,
                tags=tags,
                created=str(doc.get("created", "")),
                modified=str(doc.get("modified", "")),
                shapes_count=len(doc.get("objects", [])),
                width=float(page[0]),
                height=float(page[1]),
                file_path=path,
            ))
        except (OSError, ValueError, TypeError, LookupError, OverflowError):
            continue

    return sorted(results, key=lambda e: (e.modified, e.name), reverse=True)


def _resolve_entry_path(
    identifier_or_path: str | Path,
    directory: Path | None = None,
) -> Path:
    folder = library_dir(directory)
    folder_resolved = folder.resolve()
    if isinstance(identifier_or_path, Path) and identifier_or_path.is_file():
        path = identifier_or_path.resolve()
    else:
        str_id = str(identifier_or_path)
        candidate = folder / str_id
        if not candidate.is_file():
            candidate = folder / f"{str_id}.json"
        if not candidate.is_file():
            # A saved design's file name: its id and when it was saved. The whole id
            # must match, or "card" would find (and delete) "card_box".
            saved = re.compile(re.escape(str_id) + r"_\d{8}_\d{6}(_\d+)?")
            matches = sorted(path for path in folder.glob("*.json") if saved.fullmatch(path.stem))
            if matches:
                candidate = matches[0]
        if not candidate.is_file():
            for entry in list_entries(directory):
                if entry.id == str_id or entry.name == str_id:
                    candidate = entry.file_path
                    break
        path = candidate.resolve()

    if not path.is_file():
        raise FileNotFoundError(f"Library design not found: {identifier_or_path}")

    try:
        path.relative_to(folder_resolved)
    except ValueError:
        raise ValueError("Invalid library path outside designated library directory.") from None
    return path


def load_entry(
    identifier_or_path: str | Path,
    directory: Path | None = None,
) -> editor_model.Project:
    """Load a design from the library as an editable Project."""
    return editor_model.load_project(_resolve_entry_path(identifier_or_path, directory))


def delete_entry(
    identifier_or_path: str | Path,
    directory: Path | None = None,
) -> bool:
    """Delete a design entry from the offline library."""
    try:
        path = _resolve_entry_path(identifier_or_path, directory)
    except FileNotFoundError:
        return False
    if path.is_file():
        path.unlink()
        return True
    return False


def export_library(
    archive_path: Path,
    directory: Path | None = None,
) -> Path:
    """Export all library designs into a zip archive."""
    folder = library_dir(directory)
    archive_path = Path(archive_path).resolve()
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with files.replacing(archive_path) as temporary, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(folder.glob("*.json")):
            zf.write(path, arcname=path.name)
    return archive_path


def import_library(
    archive_path: Path,
    directory: Path | None = None,
) -> int:
    """Import design JSON files from a zip archive, validating each before writing."""
    folder = library_dir(directory)
    archive_path = Path(archive_path).resolve()
    if not archive_path.is_file():
        raise FileNotFoundError(f"Archive file not found: {archive_path}")

    imported_count = 0
    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_IMPORT_ENTRIES:
                raise ValueError(f"Library archive contains too many entries (limit {MAX_IMPORT_ENTRIES}).")
            for info in infos:
                name = info.filename
                if name.endswith("/") or not name.endswith(".json"):
                    continue
                # Defend against POSIX and Windows zip slip.
                if "/" in name or "\\" in name or ".." in name:
                    continue
                safe_name = Path(name).name
                if not safe_name or safe_name != name:
                    continue
                if info.file_size > MAX_ENTRY_BYTES:
                    raise ValueError(f"Library entry {safe_name} exceeds the {MAX_ENTRY_BYTES // (1024 * 1024)} MiB size limit.")
                with zf.open(info) as stream:
                    content = stream.read(MAX_ENTRY_BYTES + 1)
                if len(content) > MAX_ENTRY_BYTES:
                    raise ValueError(f"Library entry {safe_name} exceeds the {MAX_ENTRY_BYTES // (1024 * 1024)} MiB size limit.")
                try:
                    doc = files.parse_json(content)
                    if not isinstance(doc, dict) or "objects" not in doc:
                        continue
                except ValueError:
                    continue
                target = _free_import_name(folder / safe_name, content)
                if target is None:
                    continue
                try:
                    with files.replacing(target) as temporary:
                        temporary.write_bytes(content)
                        editor_model.load_project(temporary)
                except (OSError, ValueError):
                    continue
                imported_count += 1
    except files.ARCHIVE_ERRORS as exc:
        raise ValueError("Not a valid library zip archive.") from exc

    return imported_count


def _free_import_name(target: Path, content: bytes) -> Path | None:
    """Where an imported design goes without replacing a local one: its own
    name, or the name with a counter. None when an identical copy is there."""
    candidate, counter = target, 1
    while candidate.exists():
        if candidate.read_bytes() == content:
            return None
        candidate = target.with_name(f"{target.stem}_{counter}{target.suffix}")
        counter += 1
    return candidate


RECYCLE_BIN = "Recycle Bin"


def _bin(directory: Path | None = None) -> Path:
    folder = library_dir(directory) / RECYCLE_BIN
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _inside(path: Path, folder: Path) -> Path:
    path = Path(path).resolve()
    try:
        path.relative_to(folder.resolve())
    except ValueError:
        raise ValueError("Choose a design in the library.") from None
    return path


def recycle_entry(path: Path, directory: Path | None = None) -> Path:
    """Studio's library delete: the design moves to the Recycle Bin, from
    where it can be restored until the bin is emptied."""
    folder = library_dir(directory)
    path = _inside(path, folder)
    if path.parent != folder.resolve() or not path.is_file():
        raise ValueError("Choose a design in the library.")
    target = _bin(directory) / path.name
    if target.exists():
        target = target.with_name(f"{path.stem}_{datetime.datetime.now():%Y%m%d%H%M%S%f}{path.suffix}")
    return Path(shutil.move(str(path), target))


def recycled_entries(directory: Path | None = None) -> list[LibraryEntry]:
    return list_entries(_bin(directory))


def restore_entry(path: Path, directory: Path | None = None) -> Path:
    """Move a design back from the Recycle Bin into the library."""
    path = _inside(path, _bin(directory))
    folder = library_dir(directory)
    target = folder / path.name
    if target.exists():
        target = folder / f"{path.stem}_restored{path.suffix}"
        counter = 1
        while target.exists():
            target = folder / f"{path.stem}_restored_{counter}{path.suffix}"
            counter += 1
    return Path(shutil.move(str(path), target))


def empty_recycle_bin(directory: Path | None = None) -> int:
    """Delete everything in the Recycle Bin for good."""
    removed, failed = 0, []
    for path in _bin(directory).glob("*.json"):
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as error:
            failed.append(f"{path.stem} ({error.strerror or error})")
            continue
        removed += 1
    if failed:
        raise OSError(f"Could not delete {len(failed)} design{'s' if len(failed) != 1 else ''}: "
                      + ", ".join(failed))
    return removed


ALL_CATEGORIES = "All categories"


def describe(entry: LibraryEntry) -> str:
    """One line a person can scan in the Library window: name, where it
    lives, size, contents."""
    tags = f" · {', '.join(entry.tags)}" if entry.tags else ""
    count = f"{entry.shapes_count} object{'s' if entry.shapes_count != 1 else ''}"
    return f"{entry.name} — {entry.category}{tags} · {entry.width:g} × {entry.height:g} mm · {count}"


THUMBNAIL_SIZE = 48
DEFAULT_THUMBNAIL_STROKE = "#334155"


@dataclass(frozen=True)
class ThumbnailPath:
    """One vector path normalized into the unit square [0, 1] x [0, 1]."""

    points: tuple[tuple[float, float], ...]
    closed: bool
    stroke: str = ""
    fill: str = ""


@dataclass(frozen=True)
class ThumbnailSticker:
    """One raster sticker frame normalized into the unit square [0, 1] x [0, 1]."""

    x: float
    y: float
    width: float
    height: float
    png_bytes: bytes
    rotation: float = 0.0
    flip_x: bool = False
    flip_y: bool = False


@dataclass(frozen=True)
class ThumbnailData:
    """Normalized geometry and sticker artwork for rendering a library thumbnail."""

    paths: tuple[ThumbnailPath, ...]
    stickers: tuple[ThumbnailSticker, ...] = ()
    bounds: tuple[float, float, float, float] | None = None

    @property
    def is_empty(self) -> bool:
        return not self.paths and not self.stickers


EMPTY_THUMBNAIL = ThumbnailData(paths=(), stickers=(), bounds=None)


def extract_thumbnail(project: editor_model.Project) -> ThumbnailData:
    """Extract normalized vector paths, stickers, and raw bounds from a project."""
    shapes = [shape for shape in project.shapes if shape.visible]
    if not shapes:
        shapes = list(project.shapes)
    if not shapes:
        return EMPTY_THUMBNAIL

    raw_paths: list[tuple[tuple[tuple[float, float], ...], bool, str, str]] = []
    raw_stickers: list[tuple[editor_model.Shape, bytes]] = []
    xs: list[float] = []
    ys: list[float] = []

    for shape in shapes:
        if shape.sticker is not None:
            for px, py in shape.frame().points:
                xs.append(px)
                ys.append(py)
            try:
                png = shape.sticker.png_bytes()
            except (OSError, ValueError):
                png = b""
            if png:
                raw_stickers.append((shape, png))
        for cut_path in shape.paths():
            if not cut_path.points:
                continue
            raw_paths.append((cut_path.points, cut_path.closed, shape.stroke, shape.fill))
            for px, py in cut_path.points:
                xs.append(px)
                ys.append(py)

    if not xs or not ys or (not raw_paths and not raw_stickers):
        return EMPTY_THUMBNAIL

    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    width = max_x - min_x
    height = max_y - min_y
    span = max(width, height)
    if span <= 1e-9:
        scale = 0.0
        ox = 0.5
        oy = 0.5
    else:
        scale = 1.0 / span
        ox = (1.0 - width * scale) * 0.5
        oy = (1.0 - height * scale) * 0.5

    paths = tuple(
        ThumbnailPath(
            points=tuple((ox + (px - min_x) * scale, oy + (py - min_y) * scale) for px, py in pts),
            closed=closed,
            stroke=stroke,
            fill=fill,
        )
        for pts, closed, stroke, fill in raw_paths
    )
    stickers = tuple(
        ThumbnailSticker(
            x=ox + (shape.x - min_x) * scale,
            y=oy + (shape.y - min_y) * scale,
            width=shape.width * scale,
            height=shape.height * scale,
            png_bytes=png,
            rotation=shape.rotation,
            flip_x=shape.flip_x,
            flip_y=shape.flip_y,
        )
        for shape, png in raw_stickers
    )
    return ThumbnailData(paths=paths, stickers=stickers, bounds=(min_x, min_y, width, height))


@lru_cache(maxsize=256)
def _load_thumbnail_cached(file_path: str, mtime_ns: int) -> ThumbnailData:
    del mtime_ns
    try:
        project = editor_model.load_project(Path(file_path))
    except (OSError, ValueError, TypeError, KeyError):
        return EMPTY_THUMBNAIL
    return extract_thumbnail(project)


def thumbnail_data(entry_or_path: LibraryEntry | Path) -> ThumbnailData:
    """Load and cache normalized thumbnail geometry for a library entry."""
    path = entry_or_path.file_path if isinstance(entry_or_path, LibraryEntry) else Path(entry_or_path)
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return EMPTY_THUMBNAIL
    return _load_thumbnail_cached(str(path), mtime_ns)


def clear_thumbnail_cache() -> None:
    """Clear the in-memory library thumbnail geometry cache."""
    _load_thumbnail_cached.cache_clear()
