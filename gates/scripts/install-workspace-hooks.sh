#!/usr/bin/env bash
# Install lore-eden's shared gates into a repository's pre-commit hooks.
#
# The orchestration gates already run these against a workspace during an
# agent run. This covers the other half: commits a human makes by hand, which
# no orchestration gate ever sees.
#
# The installed entry *references* a checkout rather than copying it in. A
# copy in each repo is a copy that drifts, and these rules are meant to be one
# thing — three drifted forks of the same organization gate is the reason this
# library exists. It names a PROFILE, never a gate: adding or removing a gate is
# an edit in the library and no consumer's hook changes.
#
# Usage:
#   scripts/install-workspace-hooks.sh /path/to/repo [...]
#   scripts/install-workspace-hooks.sh --check /path/to/repo           # report only
#   scripts/install-workspace-hooks.sh --mode package /path/to/repo    # no checkout
#   scripts/install-workspace-hooks.sh --profile py /path/to/repo
#
# `--mode path` is the default. In lore-eden itself the block runs the gates by
# relative path. Elsewhere it runs .lefthook/scripts/lore-eden.sh, written beside
# it, which finds lore-eden on whichever machine it is on; commit both.
# `--mode package` writes a block that
# invokes `lore-eden-gates` by name, for a repository with no lore-eden checkout
# anywhere on the machine.
#
# Idempotent: the block is delimited by markers and rewritten in place. A block
# written by loregarden's predecessor of this script is replaced, not stacked.

set -euo pipefail

GATES_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lore_eden_gates"

# Collected rather than re-spelled per flag: the installer owns which values are
# legal, so a `--mode` it does not accept has to be refused there, by name,
# rather than silently dropped here.
passthrough=()
targets=()
while [ $# -gt 0 ]; do
  case "$1" in
    --check) passthrough+=(--check); shift ;;
    --mode|--profile)
      if [ $# -lt 2 ]; then
        echo "usage: $0 [--check] [--mode path|package] [--profile NAME] <repo-root> [...]" >&2
        exit 2
      fi
      passthrough+=("$1" "$2"); shift 2 ;;
    *) targets+=("$1"); shift ;;
  esac
done

if [ ${#targets[@]} -eq 0 ]; then
  echo "usage: $0 [--check] [--mode path|package] [--profile NAME] <repo-root> [...]" >&2
  exit 2
fi

status=0
for target in "${targets[@]}"; do
  # `-e`, not `-d`: in a git worktree `.git` is a *file* holding a `gitdir:`
  # pointer, so `-d` refused to install into any worktree — and this repo, and
  # every agent checkout of it, is worked in worktrees.
  if [ ! -e "$target/.git" ]; then
    echo "skip: $target is not a git repository" >&2
    status=1
    continue
  fi
  if [ ! -f "$target/lefthook.yml" ]; then
    echo "skip: $target has no lefthook.yml (install lefthook there first)" >&2
    status=1
    continue
  fi
  if ! python3 "$GATES_ROOT/install_workspace_hooks.py" \
    --config "$target/lefthook.yml" \
    --gates-root "$GATES_ROOT" \
    ${passthrough[@]+"${passthrough[@]}"}; then
    status=1
  fi
done

exit "$status"
