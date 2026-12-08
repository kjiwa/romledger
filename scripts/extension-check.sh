#!/bin/sh
# Runs the unpacked extension in Chromium against a fictional library. With a directory argument
# it also writes the popup screenshots there.
set -eu

main() {
  _main_dir=$(dirname "$0")
  _main_root=$(cd "$_main_dir/.." && pwd)
  cd "$_main_root"
  uv run --locked playwright install chromium
  uv run --locked python scripts/extension_check.py "$@"
}

main "$@"
