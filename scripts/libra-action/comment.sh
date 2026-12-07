#!/usr/bin/env bash
# Posts the libra report on the PR, or edits the comment an earlier run left for the same
# SQL file (found by its hidden marker), so a PR keeps one comment per file.
set -euo pipefail

LIMIT=60000 # GitHub refuses comment bodies over 65,536 characters
report=$(cat "$REPORT")
if [ "${#report}" -gt "$LIMIT" ]; then
  report="${report:0:$LIMIT}"$'\n\n'"_Cut short; the whole report is in the job summary._"
fi
body="$MARKER"$'\n'"$report"
existing=$(gh api --paginate "repos/$GITHUB_REPOSITORY/issues/$PR_NUMBER/comments" |
  jq -rn --arg marker "$MARKER" 'first(inputs[] | select(.body | startswith($marker)) | .id) // empty')

# Editing can fail when someone else wrote a comment with the same marker: then post anew.
if [ -n "$existing" ] &&
  gh api --method PATCH "repos/$GITHUB_REPOSITORY/issues/comments/$existing" \
    -f body="$body" --silent; then
  echo "Updated the libra comment on PR #$PR_NUMBER."
else
  gh api --method POST "repos/$GITHUB_REPOSITORY/issues/$PR_NUMBER/comments" \
    -f body="$body" --silent
  echo "Commented on PR #$PR_NUMBER."
fi
