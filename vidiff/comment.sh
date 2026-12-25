#!/usr/bin/env bash
# Keeps one comment on the pull request with the summary and the links of the latest report.
set -euo pipefail
marker='<!-- astemes-vidiff -->'
comment=$(gh api --paginate "repos/$GITHUB_REPOSITORY/issues/$PULL_REQUEST/comments?per_page=100" \
  --jq ".[] | select(.user.type == \"Bot\" and (.body | startswith(\"$marker\"))) | .id" | head -n 1)

if [ -s "$SUMMARY" ]; then
  link="[Open the report]($ARTIFACT_URL)"
  [ -z "$PAGE_URL" ] || link="[Open the report]($PAGE_URL) or the [copy stored with the run]($ARTIFACT_URL)"
  body=$(printf '%s\n### VI changes\n\n%s\n\n%s\n' "$marker" "$link" "$(cat "$SUMMARY")")
elif [ -n "$comment" ]; then
  body=$(printf '%s\n### VI changes\n\nThe pull request no longer changes any VI.\n' "$marker")
else
  exit 0
fi

if [ -n "$comment" ]; then
  gh api -X PATCH "repos/$GITHUB_REPOSITORY/issues/comments/$comment" -f body="$body" --silent
else
  gh api "repos/$GITHUB_REPOSITORY/issues/$PULL_REQUEST/comments" -f body="$body" --silent
fi
