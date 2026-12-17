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

cp "${target_dir}/${lib_name}" "${dest_dir}/${lib_name}"
