#!/usr/bin/env bash
# Applies the finished merge of upstream Web3DConsortium/x3d_mcp into your compat/mcp-2, on a NEW local branch.
# Touches only your local clone. Pushes nothing unless you run:  apply-resolution.sh push
#
#   bash apply-resolution.sh           # build the merge on branch sync/upstream-main-2026-12-19 (not committed)
#   bash apply-resolution.sh commit    # commit it as a two-parent merge commit
#   bash apply-resolution.sh push      # push that branch to YOUR fork (origin) only
#
# Needs next to this script: resolved-files.tar.gz, resolved-deleted.txt, relayout_imports.py
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORK=${WORK:-$HOME/x3d_mcp-sync}
BR=sync/upstream-main-2026-12-19
cd "$WORK"
cmd=${1:-apply}

case "$cmd" in
apply)
  for f in resolved-files.tar.gz resolved-deleted.txt relayout_imports.py; do [ -f "$HERE/$f" ] || { echo "missing $HERE/$f"; exit 1; }; done
  git merge --abort 2>/dev/null || true
  git fetch -q origin; git fetch -q upstream
  # keep whatever is on the branch already (your abandoned start-merge attempt) under a backup name
  if git rev-parse -q --verify "refs/heads/$BR" >/dev/null; then git branch -f "$BR.bak" "$BR"; fi
  git checkout -q -f -B "$BR" origin/compat/mcp-2
  echo "== 1. merge upstream/main (git resolves everything it can; the conflicts are replaced in step 2) =="
  git merge --no-commit --no-ff upstream/main >/dev/null 2>&1 || true
  echo "== 2. overlay the resolved files =="
  T=$(mktemp -d); tar -xzf "$HERE/resolved-files.tar.gz" -C "$T"
  while IFS= read -r f; do [ -n "$f" ] && { git rm -rf -q --cached --ignore-unmatch -- "$f"; rm -f -- "$f"; }; done < "$HERE/resolved-deleted.txt"
  ( cd "$T/files" && find . -type f -print0 ) | while IFS= read -r -d '' f; do
      f=${f#./}; mkdir -p "$(dirname "$f")"; cp -f "$T/files/$f" "$f"; git add -f -- "$f"; done
  rm -rf "$T"
  if [ -n "$(git ls-files -u)" ]; then echo "!! unmerged paths remain:"; git ls-files -u | cut -f2 | sort -u; exit 2; fi
  if git grep -lE '^(<<<<<<<|>>>>>>>) ' -- '*.py' '*.md' '*.toml' >/dev/null 2>&1; then echo "!! conflict markers left in:"; git grep -lE '^(<<<<<<<|>>>>>>>) ' -- '*.py' '*.md' '*.toml'; exit 2; fi
  echo "== 3. rewrite old imports (tools, validation, x3d_utils, transfer, mcp_compat, mujoco_bridge) in the rest of the repo =="
  DIRS=$(ls -d */ 2>/dev/null | tr -d / | grep -vxE 'src|tests|ci|docs|node_modules|vendor|\.git|\.venv|build|dist' || true)
  [ -n "$DIRS" ] && python3 -I "$HERE/relayout_imports.py" $DIRS || true
  git add -u
  echo; echo "== 4. leftovers worth a look (old paths in non-Python files, sys.path hacks) =="
  git grep -nE 'src/(tools|validation|x3d_utils|transfer|mcp_compat|mujoco_bridge)\b|PYTHONPATH' -- ':!README.md' ':!docs' ':!tests' ':!src' | head -40 || true
  echo; echo "== staged merge ready on $BR =="; git status --short | wc -l | xargs echo "changed paths:"
  echo "Next: pip install -e '.[dev,blob,splat]' && python -m pytest -q    then:  bash $0 commit"
  ;;
commit)
  git rev-parse -q --verify MERGE_HEAD >/dev/null || { echo "no merge in progress; run apply first"; exit 1; }
  git commit -q -m "Merge Web3DConsortium/x3d_mcp main into compat/mcp-2

Adopts the upstream x3d_mcp package layout: tools, validation, x3d_utils, transfer,
mcp_compat and mujoco_bridge now live under src/x3d_mcp/ and import as x3d_mcp.*.
Keeps the fork's blob/splat/semantic-web/geo/BIM/render_aovs tools and mcp 1.x+2.x support,
and adds upstream's archives, schematron, document_x3d, query_scene_semantics and validator fixes."
  git log --oneline -3
  ;;
push)
  git push -u origin "$BR"      # your fork only; nothing is sent to the consortium repo
  ;;
*) echo "usage: $0 [apply|commit|push]"; exit 1;;
esac
