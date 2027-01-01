#!/bin/sh
# Only a clear "404" means "not published yet": an outage of the API must not open the way (release.yml).
if gh api "repos/$GITHUB_REPOSITORY/releases/tags/$GITHUB_REF_NAME" --silent 2>answer.txt; then
  echo "$GITHUB_REF_NAME is already published and stays as it is: raise the version"; exit 1
fi
grep -q "HTTP 404" answer.txt || { cat answer.txt; exit 1; }
