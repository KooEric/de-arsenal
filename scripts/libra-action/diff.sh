#!/usr/bin/env bash
# Runs `libra diff --format markdown` for action.yml and writes the report, its comment
# marker and libra's exit code as step outputs. Every input arrives as an env var, never
# spliced into the script, so a branch or file name cannot inject shell.
set -uo pipefail

fail() { echo "::error::$1"; echo "exit-code=2" >>"$GITHUB_OUTPUT"; exit 0; }

args=(diff --format markdown --engine "$LIBRA_ENGINE")
if [ -n "$LIBRA_SQL" ]; then
  [ -z "$LIBRA_BEFORE$LIBRA_AFTER" ] || fail "give sql, or before and after, not both"
  ref="${LIBRA_GIT_REF:-}"
  if [ -z "$ref" ]; then
    [ -n "$BASE_REF" ] || fail "sql needs git-ref outside a pull_request event"
    ref="origin/$BASE_REF"
  fi
  args+=("$LIBRA_SQL" --git "$ref")
  target="$LIBRA_SQL"
  if ! git cat-file -e "$ref:./$LIBRA_SQL" 2>/dev/null; then
    # A file the PR adds has no old version: nothing to compare, and not an error.
    report="$RUNNER_TEMP/libra-$(printf '%s' "$target" | cksum | cut -d' ' -f1).md"
    printf '### libra diff\n\n`%s` is new in this change (not at `%s`), so there is nothing to compare.\n' \
      "$target" "$ref" >"$report"
    cat "$report" >>"$GITHUB_STEP_SUMMARY"
    printf 'report=%s\nmarker=<!-- libra-diff:%s -->\nexit-code=0\n' "$report" "$target" >>"$GITHUB_OUTPUT"
    exit 0
  fi
else
  [ -n "$LIBRA_BEFORE" ] && [ -n "$LIBRA_AFTER" ] || fail "give sql, or both before and after"
  args+=(--before "$LIBRA_BEFORE" --after "$LIBRA_AFTER")
  target="$LIBRA_AFTER"
fi

IFS=',' read -ra keys <<<"$LIBRA_KEY"
for k in ${keys[@]+"${keys[@]}"}; do
  k="${k// /}"
  [ -z "$k" ] || args+=(--key "$k")
done
[ -z "$LIBRA_DATABASE" ] || args+=(--database "$LIBRA_DATABASE")
[ -z "$LIBRA_WHERE" ] || args+=(--where "$LIBRA_WHERE")
[ -z "$LIBRA_CONTRACT" ] || args+=(--contract "$LIBRA_CONTRACT")
[ -z "$LIBRA_FAIL_ON" ] || args+=(--fail-on "$LIBRA_FAIL_ON")

extra=""
[ "$LIBRA_ENGINE" = "duckdb" ] || extra="[$LIBRA_ENGINE]"
case "$LIBRA_PACKAGE" in
  .* | /*) package="$LIBRA_PACKAGE$extra" ;; # a checkout, for testing this action
  *) package="$LIBRA_PACKAGE$extra$LIBRA_VERSION" ;;
esac

report="$RUNNER_TEMP/libra-$(printf '%s' "$target" | cksum | cut -d' ' -f1).md"
errors="$report.err"
uvx --quiet --from "$package" libra "${args[@]}" >"$report" 2>"$errors"
code=$?

if [ "$code" -eq 2 ] || [ ! -s "$report" ]; then
  code=2
  {
    echo "### libra diff: could not run for \`$target\`"
    echo
    # The error stays in the job log: warehouse errors can name hosts and paths.
    echo "The error is in the workflow run's log, under the libra step."
  } >"$report"
fi
cat "$errors" >&2

cat "$report" >>"$GITHUB_STEP_SUMMARY"
{
  echo "report=$report"
  echo "marker=<!-- libra-diff:$target -->"
  echo "exit-code=$code"
} >>"$GITHUB_OUTPUT"
