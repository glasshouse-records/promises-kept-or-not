#!/bin/sh
# Turn a finished search page into the single commit of the local branch gh-pages. Sends nothing.
#   sh scripts/commit_page.sh [folder]        (default: data/_site/explore)
# Never make a repository inside that folder: it would have no push guard and would take the name and
# the time zone of this computer. Here the commit is made in the guarded clone, without either.
set -eu
page=$(cd "${1:-data/_site/explore}" && pwd)
cd "$(dirname "$0")/.."
[ -f "$page/index.html" ] || { echo "no index.html in $page"; exit 1; }
if grep -q '<meta name="robots" content="noindex">' "$page/index.html"; then
  echo "this page is a draft: publish the release first, then build the page without --draft"; exit 1
fi
if [ -e "$page/.git" ]; then echo "$page is a repository of its own: remove its .git first"; exit 1; fi
GIT_INDEX_FILE=$(mktemp -u); export GIT_INDEX_FILE
trap 'rm -f "$GIT_INDEX_FILE"' EXIT
git --work-tree="$page" add --all --force -- "$page"
TZ=UTC GIT_AUTHOR_NAME=Glasshouse GIT_COMMITTER_NAME=Glasshouse
GIT_AUTHOR_EMAIL=records@glasshouse.invalid GIT_COMMITTER_EMAIL=records@glasshouse.invalid
export TZ GIT_AUTHOR_NAME GIT_COMMITTER_NAME GIT_AUTHOR_EMAIL GIT_COMMITTER_EMAIL
commit=$(git commit-tree "$(git write-tree)" -m "Search page")
git update-ref refs/heads/gh-pages "$commit"
git ls-tree -r --name-only "$commit"
echo "ready as the local branch gh-pages. The owner publishes it with: git push --force origin gh-pages"
