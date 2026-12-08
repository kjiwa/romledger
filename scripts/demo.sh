#!/bin/sh
# Regenerates docs/images/demo.gif from a fictional library. Needs vhs (with ttyd and ffmpeg).
set -eu

main() {
  if ! command -v vhs >/dev/null 2>&1; then
    echo "vhs is required but not installed: https://github.com/charmbracelet/vhs" >&2
    exit 1
  fi
  _main_dir=$(dirname "$0")
  _main_root=$(cd "$_main_dir/.." && pwd)
  cd "$_main_root"
  _main_work=$(mktemp -d "${TMPDIR:-/tmp}/romledger-demo.XXXXXX")
  trap 'rm -rf "$_main_work"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  uv run --no-project --with-editable . python scripts/demo_library.py --library "$_main_work/library"
  readonly ROMLEDGER_CONFIG="$_main_work/library/config.toml"
  readonly ROMLEDGER_DATA="$_main_work/library/data"
  export ROMLEDGER_CONFIG ROMLEDGER_DATA
  uv run --no-project --with-editable . vhs docs/demo.tape
}

main "$@"
