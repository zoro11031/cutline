#!/bin/sh
# Build a local x86-64 bundle using the matching GNOME SDK.
set -eu
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
output=${1:-"$root/out/packages"}
id=io.github.zoro11031.Cutline
branch=50
if [ ! -f "$root/cutline/libcutline_core.so" ]; then
    echo "cutline/libcutline_core.so is missing. Run tools/build-native.sh first." >&2
    exit 1
fi
version=$(sed -n 's/^__version__ = "\([^"]*\)"/\1/p' "$root/cutline/__init__.py")
mkdir -p "$output"
output=$(cd "$output" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/src"
cd "$work/src"

# Poppler and GEOS take most of the build. With SCC_FLATPAK_DEPS_CACHE set, what they install is kept as a
# tarball named after this script's hash (it pins their versions, checksums and flags) and the SDK branch,
# and reused when it is there.
deps_cache=${SCC_FLATPAK_DEPS_CACHE:-}
deps_tar=
if [ -n "$deps_cache" ]; then
    mkdir -p "$deps_cache"
    deps_cache=$(cd "$deps_cache" && pwd)
    deps_tar="$deps_cache/deps-$branch-$(sha256sum "$root/packaging/build-flatpak.sh" | cut -c1-16).tar"
fi

sources=${SCC_FLATPAK_SOURCES:-}
if [ -z "$deps_tar" ] || [ ! -f "$deps_tar" ]; then
for tarball in poppler-26.11.0.tar.xz poppler-data-0.4.12.tar.gz geos-3.13.1.tar.bz2; do
    if [ -n "$sources" ] && [ -f "$sources/$tarball" ]; then
        cp "$sources/$tarball" .
    fi
done
[ -f poppler-26.11.0.tar.xz ] || curl --http1.1 --retry 3 --retry-delay 5 -fsSLO https://poppler.freedesktop.org/poppler-26.11.0.tar.xz
[ -f poppler-data-0.4.12.tar.gz ] || curl --http1.1 --retry 3 --retry-delay 5 -fsSLO https://poppler.freedesktop.org/poppler-data-0.4.12.tar.gz
[ -f geos-3.13.1.tar.bz2 ] || curl --http1.1 --retry 3 --retry-delay 5 -fsSLO https://download.osgeo.org/geos/geos-3.13.1.tar.bz2 \
    || curl --http1.1 --retry 3 --retry-delay 5 -fsSLO https://github.com/libgeos/geos/releases/download/3.13.1/geos-3.13.1.tar.bz2
sha256sum -c <<'HASHES'
41c32680160addf5a8dd7a830e4869c01e9f6bee1abb91e44fabd1ba9d7828fb  poppler-26.11.0.tar.xz
c835b640a40ce357e1b83666aabd95edffa24ddddd49b8daff63adb851cdab74  poppler-data-0.4.12.tar.gz
df2c50503295f325e7c8d7b783aca8ba4773919cde984193850cf9e361dfd28c  geos-3.13.1.tar.bz2
HASHES
tar -xf poppler-26.11.0.tar.xz
tar -xf poppler-data-0.4.12.tar.gz
tar -xf geos-3.13.1.tar.bz2
fi

flatpak build-init --arch=x86_64 "$work/build" "$id" org.gnome.Sdk org.gnome.Platform "$branch"
python3 "$root/packaging/install.py" --destdir "$work/stage" --prefix /app
cp -a "$work/stage/app/." "$work/build/files/"
# Download on the host using the SDK's interpreter version; install offline.
# CI hosts that cannot create a network namespace may share the build host network.
build_network=
if [ "${SCC_FLATPAK_BUILD_SHARE_NETWORK:-0}" = 1 ]; then
    build_network=--share=network
fi
# Download wheels with the SDK's own pip, so they match the SDK's interpreter
# and the build host needs no pip of its own.
mkdir -p "$work/src/wheels"
flatpak build --share=network --bind-mount=/run/build/scc="$work/src" "$work/build" \
    python3 -m pip download --dest /run/build/scc/wheels --only-binary=:all: --no-deps \
    Pillow==13.0.0 pyusb==1.3.1 bleak==3.1.0 dbus-fast==5.2.0
flatpak build $build_network --bind-mount=/run/build/scc="$work/src" "$work/build" \
    sh -ec 'python3 -m pip install --no-index --no-deps --no-compile --target=/app/lib/python \
        /run/build/scc/wheels/*.whl'
if [ -n "$deps_tar" ] && [ -f "$deps_tar" ]; then
    echo "Reusing poppler and GEOS from $deps_tar"
    tar -xf "$deps_tar" -C "$work/build/files"
else
(cd "$work/build/files" && find . -type f -o -type l | sort) > "$work/before.txt"
flatpak build $build_network --bind-mount=/run/build/scc="$work/src" "$work/build" sh -ec '
    cd /run/build/scc
    cmake -S geos-3.13.1 -B geos-build -G Ninja \
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/app -DCMAKE_INSTALL_LIBDIR=lib \
        -DBUILD_TESTING=OFF -DBUILD_GEOSOP=OFF -DBUILD_DOCUMENTATION=OFF
    cmake --build geos-build --parallel 8
    cmake --install geos-build
    install -Dm644 geos-3.13.1/COPYING /app/share/licenses/geos/COPYING
    cmake -S poppler-26.11.0 -B poppler-build -G Ninja \
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/app \
        -DBUILD_SHARED_LIBS=OFF -DBUILD_MANUAL_TESTS=OFF \
        -DENABLE_BOOST=OFF -DENABLE_CPP=OFF -DENABLE_GLIB=OFF \
        -DENABLE_QT5=OFF -DENABLE_QT6=OFF -DENABLE_NSS3=OFF -DENABLE_GPGME=OFF
    cmake --build poppler-build --parallel 8 --target pdfinfo pdftoppm
    install -m755 poppler-build/utils/pdfinfo poppler-build/utils/pdftoppm /app/bin/
    strip /app/bin/pdfinfo /app/bin/pdftoppm
    make -C poppler-data-0.4.12 prefix=/app install
    install -Dm644 poppler-26.11.0/COPYING /app/share/licenses/poppler/COPYING
'
if [ -n "$deps_tar" ]; then
    (cd "$work/build/files" && find . -type f -o -type l | sort) > "$work/after.txt"
    comm -13 "$work/before.txt" "$work/after.txt" > "$work/deps.txt"
    tar -cf "$deps_tar.part" -C "$work/build/files" -T "$work/deps.txt"
    mv "$deps_tar.part" "$deps_tar"
fi
fi
cat > "$work/build/files/bin/launch-silhouette" <<'LAUNCH'
#!/bin/sh
export PYTHONPATH=/app/lib/python
export CUTLINE_CONFIG="${XDG_CONFIG_HOME}/cutline"
if [ "$#" -eq 0 ]; then set -- gui; fi
exec /app/bin/cutline "$@"
LAUNCH
chmod +x "$work/build/files/bin/launch-silhouette"
sed -i 's/^Exec=.*/Exec=launch-silhouette gui/' "$work/build/files/share/applications/$id.desktop"
flatpak build $build_network "$work/build" /app/bin/launch-silhouette cut --dry-run
flatpak build-finish "$work/build" --command=launch-silhouette \
    --socket=wayland --socket=fallback-x11 --share=ipc \
    --device=usb --system-talk-name=org.bluez \
    --filesystem=xdg-documents --filesystem=xdg-download
flatpak build-export "$work/repo" "$work/build"
flatpak build-bundle --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    "$work/repo" "$output/Cutline-$version-x86_64.flatpak" "$id"
