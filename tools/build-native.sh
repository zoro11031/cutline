#!/bin/sh
# Build the Rust native core offline and stage the shared library into cutline/.
set -eu

cd "$(dirname "$0")/.."

cargo build --release --manifest-path rust/cutline_core/Cargo.toml

target_dir="rust/cutline_core/target/release"
dest_dir="cutline"

case "$(uname -s)" in
    Linux*)
        lib_name="libcutline_core.so"
        ;;
    Darwin*)
        lib_name="libcutline_core.dylib"
        ;;
    MINGW*|MSYS*|CYGWIN*|Windows_NT*)
        lib_name="cutline_core.dll"
        ;;
    *)
        echo "Unsupported platform: $(uname -s)" >&2
        exit 1
        ;;
esac

# Replace the library by rename. Copying over it in place crashes any running
# Cutline that has it loaded; after a rename, that process keeps the old file.
staged="${dest_dir}/${lib_name}.$$"
trap 'rm -f "${staged}"' EXIT
cp "${target_dir}/${lib_name}" "${staged}"
mv -f "${staged}" "${dest_dir}/${lib_name}"
