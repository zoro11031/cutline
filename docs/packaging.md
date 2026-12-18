# Packaging

How each Cutline package is built and checked. Release packages are built in
CI; the commands below build the same packages locally. Every builder writes
to `out/packages/`. Settings and presets are kept outside the package, in
`~/.config/cutline/` on Linux and `%LOCALAPPDATA%\Cutline` on Windows, so
reinstalling or switching package type keeps them.

## Installing from a checkout

`packaging/install.sh` builds the native core with `tools/build-native.sh`
(this needs Rust's `cargo`), then installs the `cutline` command, the launcher
entry and the icons for the current user, and `packaging/install.sh --uninstall`
removes them. The launcher file, the icon and the GTK application id must all
be named `io.github.zoro11031.Cutline`, or the desktop shows a generic icon
for the window.

## RPM and Arch

```sh
python3 packaging/build-native.py
```

This needs Python 3, Rust (`cargo`), `makepkg` with fakeroot and zstd, and `rpmbuild`. It
builds the RPM and Arch packages, a source tarball, and an AUR recipe in
`out/packages/aur/`, then runs a dry cut with no hardware. The recipes are
`packaging/cutline.spec` and `packaging/aur/PKGBUILD`. Install the output with
the system package manager:

```sh
sudo dnf install ./out/packages/cutline-<version>-1.x86_64.rpm
sudo pacman -U ./out/packages/cutline-<version>-1-x86_64.pkg.tar.zst
```

For AUR publishing, use the generated `PKGBUILD` and `.SRCINFO`, and check
that the source URL, checksum and license match the release. The builder does
not publish anything.

The RPM and Arch packages depend on PySide6 and open the Qt window. With
GTK 4, libadwaita, PyGObject and Python Cairo installed,
`cutline gui --frontend gtk` opens the GTK window. The AppImage
bundles both toolkits and the Flatpak bundles GTK.

## AppImage (x86-64)

The builder packages the build host's Python, PySide6, GTK 4, libadwaita, GI
typelibs, Pillow, the shared libraries (with a matching libc and loader),
icons, schemas, PDF helpers and license files. Build on x86-64 Debian or Arch
with `mksquashfs`, `ldd`, `glib-compile-schemas` and `desktop-file-validate`,
and with Python GI, Cairo, Pillow, GTK 4, libadwaita, GEOS, libusb, Poppler and
`rsvg-convert` installed.

Download the official x86-64
[AppImage type2 runtime](https://github.com/AppImage/type2-runtime/releases)
and, optionally, the PyUSB 1.3.1 wheel from PyPI. The wheel's SHA-256 is
pinned in the builder.

```sh
python3 packaging/build-appimage.py --runtime /path/to/runtime-x86_64 \
  --pyusb-wheel /path/to/pyusb-1.3.1-py3-none-any.whl
./out/packages/Cutline-<version>-x86_64.AppImage cut --dry-run
```

`--debug` builds a package that writes verbose logs. On a machine without
usable FUSE, add `--appimage-extract-and-run` before the application
arguments. The default renderer is Cairo, so no GPU drivers are bundled.
Bundled versions, the runtime hash and package provenance are in
`usr/share/doc/cutline/bundle.json` inside the image. Only the build host's
own distribution has been tested.

To smoke-test the extracted payload:

```sh
mkdir -p out/appimage-smoke && cd out/appimage-smoke
../packages/Cutline-<version>-x86_64.AppImage --appimage-extract
cd ../..
python3 packaging/smoke-appdir.py out/appimage-smoke/squashfs-root --gui
```

The smoke test checks where bundled modules load from, the libusb backend, a
verified job and its liveness probes, PDF page sizes, and rasterization. Use
`--skip-usb-init` in a sandbox without USB discovery. `--gui` opens a window
for a moment, checks its verified preview and closes it. It never sends a
cut.

For Bluetooth LE, install Bleak and dbus-fast on the build host. The manifest
records whether they were bundled, and the AppImage uses the target system's
BlueZ service.

## Flatpak

Install `org.gnome.Sdk//50` and `org.gnome.Platform//50` from Flathub, and
Python with pip on the build host, then run
`./packaging/build-flatpak.sh`. The builder uses the GNOME SDK's Python,
downloads the wheels for that interpreter, and compiles the PDF utilities from
the pinned [Poppler source](https://poppler.freedesktop.org/).

The Flatpak installs per user. It can reach USB devices, BlueZ, Documents,
Downloads, and files chosen in the file picker. It cannot install the USB
permission rule itself, so Help → USB Access… shows the command to run in a
terminal.

## Windows installer (x86-64)

Build on Linux with Python 3.12 or newer, pip, NSIS (`makensis`) and `zstd`:

```sh
python3 packaging/build-windows.py
```

The result is `Cutline-<version>-Windows-x86_64-Setup.exe`. Setup installs for
the current user into `%LOCALAPPDATA%\Programs\Cutline` and works offline: it
includes Python, Qt, Poppler, Cairo, Pango, GEOS, PyUSB and the Bluetooth
dependencies. The app folder holds `Start Here.txt` and a manifest with
dependency checksums. Setup does not install or replace USB drivers. USB tries
libusb first and falls back to Windows' own USB Printing Support driver, the
one Silhouette Studio uses.

Python, wheel and MSYS2 artifact names and SHA-256 digests are pinned in
`packaging/windows-dependencies.json`. Update the lock when runtime
dependencies change, and rerun the Windows install checks. The release
workflow tests fresh installs and upgrades from v0.3.0 and v0.3.1 on Windows.

On 2026-11-26, an NSIS rebuild of the v0.3.2 payload with the Qt pruning rules
reduced setup from 90,127,519 to 80,967,189 bytes, compared against the
released installer and its extracted payload.

The Inno Setup preview workflow compiles the same payload with LZMA2 and tests
a fresh setup and migration from the released default and custom NSIS
installs. Its installer is in the workflow artifacts. Releases still publish
the NSIS installer.

A WiX MSI would allow standard Windows Installer deployment and upgrades
between MSI versions. Switching would also mean migrating the registered NSIS
install with its custom folder and settings, and changing the in-app updater,
which runs an EXE. Benchmark MSI and EXE with the same payload before
crediting either format with a size or speed difference.
[WiX Toolset](https://www.firegiant.com/wixtoolset/) ·
[WiX MajorUpgrade](https://docs.firegiant.com/wix/schema/wxs/majorupgrade/)

### Checking an installer under Wine

`packaging/check-windows-wine.sh Cutline-<version>-Windows-x86_64-Setup.exe`
runs a silent install, a `cut --dry-run`, the updater's install check and a
silent uninstall in a fresh Wine prefix. It cannot check that Qt starts: Qt 6
(PySide6 6.12) needs Windows' own ICU (`icuuc.dll`, in System32 since Windows
10 1903), which Wine lacks ("icuuc.dll ... not found", 2026-12-04, Wine 10.0).
This is also why Cutline needs Windows 10 1903 or later; both the NSIS and the
Inno Setup installers refuse older Windows. Opening the installed app on a real
Windows PC is the check that decides a release.
