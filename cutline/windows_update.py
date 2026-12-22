"""Fetch and verify Cutline's Windows release installer."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

RELEASES = "https://github.com/zoro11031/cutline/releases"
LISTING = "https://api.github.com/repos/zoro11031/cutline/releases?per_page=100"
# This fork's builds are alpha prereleases among upstream's own releases. Their tags must not start with "v":
# upstream's release workflow runs on every v* tag.
TAG = "fork-v"
OURS = f"{RELEASES}?q={TAG}&expanded=true"   # the same page, without upstream's installers
ASSET_HOSTS = {"github.com", "release-assets.githubusercontent.com"}


@dataclass(frozen=True)
class Update:
    version: str
    filename: str
    size: int
    digest: str

    @property
    def notes(self):
        return f"{RELEASES}/tag/{TAG}{self.version}"

    @property
    def url(self):
        return f"{RELEASES}/download/{TAG}{self.version}/{self.filename}"


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (target.scheme != "https" or target.hostname not in ASSET_HOSTS
                or urlsplit(req.full_url).hostname == "api.github.com"):
            raise ValueError("GitHub returned an unexpected download location.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(url):
    return build_opener(ReleaseRedirect()).open(
        Request(url, headers={"User-Agent": "Cutline Windows updater"}), timeout=15)


VERSION = r"(0|[1-9][0-9]{0,8})(\.(0|[1-9][0-9]{0,8})){2}"


def version(text):
    if not isinstance(text, str) or not re.fullmatch(VERSION, text):
        raise ValueError("GitHub returned an invalid release version.")
    return tuple(map(int, text.split(".")))


def check(current):
    with request(LISTING) as response:
        releases = json.loads(response.read(8 * 1024 * 1024))
    if not isinstance(releases, list) or not all(isinstance(release, dict) for release in releases):
        raise ValueError("GitHub returned invalid release details.")
    ours = [(version(release["tag_name"].removeprefix(TAG)), release) for release in releases
            if re.fullmatch(TAG + VERSION, str(release.get("tag_name"))) and not release.get("draft")]
    newest, release = max(ours, key=lambda pair: pair[0], default=(None, None))
    if newest is None or newest <= version(current):
        return None
    number = ".".join(map(str, newest))
    name = f"Cutline-{number}-Windows-x86_64-Setup.exe"
    assets = release.get("assets", [])
    if not isinstance(assets, list):
        raise ValueError("GitHub returned invalid release assets.")
    for asset in assets:
        if not isinstance(asset, dict) or asset.get("name") != name:
            continue
        size, digest = asset.get("size"), asset.get("digest")
        if (type(size) is int and size > 0 and isinstance(digest, str)
                and re.fullmatch(r"sha256:[a-fA-F0-9]{64}", digest)):
            return Update(number, name, size, digest[7:].lower())
    raise ValueError("This release has no verifiable Windows installer.")


def verified(path, update):
    try:
        with path.open("rb") as source:
            return (os.fstat(source.fileno()).st_size == update.size
                    and hashlib.file_digest(source, "sha256").hexdigest() == update.digest)
    except FileNotFoundError:
        return False


def download(update, cache, canceled, progress):
    from tempfile import NamedTemporaryFile

    cache.mkdir(parents=True, exist_ok=True)
    target = cache / update.filename
    if verified(target, update):
        return None if canceled.is_set() else target
    with NamedTemporaryFile(dir=cache, suffix=".part", delete=False) as output:
        partial = Path(output.name)
        try:
            with request(update.url) as response:
                count = 0
                while not canceled.is_set():
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    count += len(chunk)
                    if count > update.size:
                        raise ValueError("The installer is larger than expected.")
                    output.write(chunk)
                    progress(count)
            output.close()
            if canceled.is_set():
                return None
            if not verified(partial, update):
                raise ValueError("The installer download could not be verified. Download it again.")
            if os.name == "nt":
                Path(f"{partial}:Zone.Identifier").write_text(
                    f"[ZoneTransfer]\r\nZoneId=3\r\nHostUrl={update.url}\r\n", newline="")
            if canceled.is_set():
                return None
            partial.replace(target)
            return target
        finally:
            output.close()
            partial.unlink(missing_ok=True)


def installed():
    if os.name != "nt":
        return False
    import winreg

    root = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for name in ("Cutline.Inno_is1", "Cutline"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root + "\\" + name,
                                access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                location, _ = winreg.QueryValueEx(key, "InstallLocation")
            if (Path(location) / "app").resolve() == Path(__file__).resolve().parents[1]:
                return True
        except (OSError, TypeError, ValueError):
            continue
    return False
