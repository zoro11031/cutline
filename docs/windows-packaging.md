# Windows packaging

Cutline Setup installs for the current user. It bundles Python, Qt Widgets,
and cutter support so setup works offline. The release workflow tests fresh
installs and upgrades from v0.3.0 and v0.3.1 in Windows. Python, wheel, and
MSYS2 artifact names and SHA-256 digests are pinned in
`packaging/windows-dependencies.json`. Update the lock when changing runtime
dependencies and rerun the Windows install checks.

On November 26, 2026, an NSIS rebuild of the v0.3.2 payload with the Qt pruning
rules reduced setup from 90,127,519 to 80,967,189 bytes. The comparison used
the released installer and its extracted payload. Both builds opened a Qt
application in Wine; since PySide6 6.12, Qt needs Windows' own ICU, and no
longer opens in Wine (see the release steps below).

A WiX MSI would support standard Windows Installer deployment and upgrades
between MSI versions. Switching Cutline would also require migrating the
registered NSIS install, preserving its custom directory and settings, and
updating the existing EXE-based in-app updater. Benchmark MSI and EXE with
the same payload before attributing size or speed differences to the
installer format. [WiX Toolset](https://www.firegiant.com/wixtoolset/) ·
[WiX MajorUpgrade](https://docs.firegiant.com/wix/schema/wxs/majorupgrade/)

The Inno Setup preview workflow compiles the same offline payload with
LZMA2 and tests fresh setup and migration from the released default and
custom NSIS installs. Download the preview from its workflow artifacts.
The release workflow still publishes the NSIS installer.

## Releasing this fork

This fork publishes its own Windows installers as alpha prereleases on
[upstream's releases page](https://github.com/zoro11031/cutline/releases),
tagged `fork-v<version>`. Its updater reads only those tags, so an
installation never updates itself to an upstream build without this fork's
changes. Each release is built and checked by hand:

1. Set the version in `cutline/__init__.py`, `packaging/cutline.spec` and
   `packaging/aur/PKGBUILD`, then merge it.
2. On Windows, build the native core from the same commit with
   `cargo build --release --manifest-path rust/cutline_core/Cargo.toml`, and
   copy `rust/cutline_core/target/release/cutline_core.dll` into `cutline/` in
   the Linux checkout. Build it again for every release: the packaging script
   checks only that the file is there, not that it matches.
3. Build with `python3 packaging/build-windows.py` on Linux. It needs pip,
   `makensis` (nsis), `rsvg-convert`, Pillow, `glib-compile-schemas` and
   `zstd`, and it downloads only files pinned in
   `packaging/windows-dependencies.json`.
4. Under Wine, check a silent install, a `cut --dry-run` and an uninstall
   (`packaging/check-windows-wine.sh`). Qt startup cannot be checked there:
   Qt 6 needs Windows' own ICU (`icuuc.dll`, in System32 since Windows 10
   1903), which Wine lacks. That is also why Cutline needs Windows 10 1903 or
   later.
5. On a real Windows PC, run the installer over an existing installation and
   open Cutline. Wine is not Windows, so this step decides the release.
6. Once the mirror has pushed the commit to `circuitboardgames/fork`, publish
   a GitHub prerelease there with
   `Cutline-<version>-Windows-x86_64-Setup.exe` attached:
   `gh release create fork-v<version> --repo zoro11031/cutline --prerelease
   --latest=false --target <commit on that branch> --title "Cutline <version>
   alpha (CircuitBoardGames fork)" --notes-file <notes> <installer>`. Never
   use a `v<version>` tag: it starts upstream's own release workflow. The
   updater skips drafts and any tag that is not exactly `fork-v` and three
   numbers. It reads the newest 100 releases on the page, upstream's included.

The installer is not code-signed, so SmartScreen warns about an unknown
publisher until signing is set up.
