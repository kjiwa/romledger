# shellcheck shell=sh
# Sourced by gh-cut from the repository root.

release_version() {
  _release_version_pyproject=$(sed -n '/^version = "\(.*\)"$/{
    s//\1/p
    q
  }' pyproject.toml)
  _release_version_manifest=$(sed -n 's/^  "version": "\(.*\)",$/\1/p' extension/manifest.json)
  _release_version_lock=$(awk -f scripts/release-lock-version.awk uv.lock)
  if [ "$_release_version_pyproject" != "$_release_version_manifest" ] ||
    [ "$_release_version_pyproject" != "$_release_version_lock" ]; then
    printf 'pyproject.toml (%s), extension/manifest.json (%s) and uv.lock (%s) disagree\n' \
      "$_release_version_pyproject" "$_release_version_manifest" "$_release_version_lock" >&2
    return 1
  fi
  printf '%s\n' "$_release_version_pyproject"
}

# A subshell: gh-cut holds its own EXIT trap while this runs.
release_bump() (
  _release_bump_version="$1"
  trap 'rm -f pyproject.toml.new extension/manifest.json.new' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  sed 's/^version = ".*"$/version = "'"$_release_bump_version"'"/' pyproject.toml >pyproject.toml.new
  mv pyproject.toml.new pyproject.toml
  sed 's/^  "version": ".*",$/  "version": "'"$_release_bump_version"'",/' extension/manifest.json >extension/manifest.json.new
  mv extension/manifest.json.new extension/manifest.json
  uv lock
  release_version >/dev/null
)

release_checks() {
  uv run ruff check
  uv run ruff format --check
  uv run mypy
  uv run pytest -q
}
