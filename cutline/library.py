"""Offline design library for saving, searching, and reusing user-owned designs."""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import json
from pathlib import Path
import re
import shutil
import tempfile
from typing import Sequence
import zipfile

from . import config, editor_model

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

    content = json.dumps(data, indent=2, allow_nan=False) + "\n"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w", encoding="utf-8") as f:
            tmp_path = Path(f.name)
            f.write(content)
        tmp_path.replace(target)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return target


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
            doc = json.loads(path.read_text(encoding="utf-8"))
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
        except (OSError, ValueError, TypeError, LookupError):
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
            matches = sorted(folder.glob(f"{str_id}_*.json"))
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
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=archive_path.parent, suffix=".tmp", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(folder.glob("*.json")):
                zf.write(path, arcname=path.name)
        tmp_path.replace(archive_path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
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
                    doc = json.loads(content)
                    if not isinstance(doc, dict) or "objects" not in doc:
                        continue
                except (json.JSONDecodeError, ValueError):
                    continue
                tmp_p = None
                try:
                    with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="wb") as tmp:
                        tmp_p = Path(tmp.name)
                        tmp.write(content)
                    editor_model.load_project(tmp_p)
                    target = _free_import_name(folder / safe_name, content)
                    if target is None:
                        continue
                    tmp_p.replace(target)
                    imported_count += 1
                except (OSError, ValueError):
                    continue
                finally:
                    if tmp_p is not None:
                        tmp_p.unlink(missing_ok=True)
    except zipfile.BadZipFile as exc:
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
