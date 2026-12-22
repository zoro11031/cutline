#!/bin/sh
# Fast and offline. Cutter connections are simulated by the tests.
# Runs from any folder: it changes to the checkout first.
set -e
cd "$(dirname "$0")/.."
# Keep the run away from the real settings and templates folders: importing
# the config moves an old-named folder forward, and nothing here should.
if [ -z "${CUTLINE_CONFIG}" ]; then
    scratch=$(mktemp -d)
    trap 'rm -rf "${scratch}"' EXIT
    export CUTLINE_CONFIG="${scratch}/config" CUTLINE_TEMPLATES="${scratch}/templates"
fi
# Cutline needs the native core; cargo rebuilds it only when the Rust source changed.
./tools/build-native.sh >/dev/null
# One pass: the suite runs under the assertion audit, which also reports any
# test that passes without asserting anything (usually a loop that iterated
# zero times). Arguments: -k PATTERN, -j N, --fast (skip GUI & discrimination).
./tools/audit_tests.py "$@"
