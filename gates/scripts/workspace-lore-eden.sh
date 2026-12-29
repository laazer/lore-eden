#!/usr/bin/env bash
# lore-eden launcher (managed): written by lore-eden's install-workspace-hooks.sh.
# Do not edit by hand; a reinstall overwrites it.
#
# Runs lore-eden's gates from wherever this machine keeps lore-eden, so what this
# repository commits names no one's home directory:
#
#   bash .lefthook/scripts/lore-eden.sh workspace-gates.sh run --profile ...
#   bash .lefthook/scripts/lore-eden.sh root     # print where lore-eden is
#
# Looked for in this order; the first one set is the answer:
#   1. the LORE_EDEN_ROOT environment variable
#   2. git config lore-eden.root   (the installer records it per clone)
#   3. a folder named lore-eden beside this repository's primary checkout, so a
#      linked worktree finds the same one
#
# No lore-eden on this machine: a commit hook says its gates were skipped and lets
# the commit through. Any other run is refused, because a check that ran nothing
# is not a pass. So is a location that is set but wrong, or a folder that is not a
# whole lore-eden: that machine has it, and its gates must not stop unnoticed.
set -uo pipefail

EX_UNAVAILABLE=69
TOP="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

say() { printf 'lore-eden: %s\n' "$*" >&2; }

refuse() {
  say "$1"
  say "point this clone at lore-eden:  git config lore-eden.root /path/to/lore-eden"
  exit "$EX_UNAVAILABLE"
}

name="${1:-}"
case "$name" in
  workspace-gates.sh | root) shift ;;
  *)
    say "usage: lore-eden.sh (workspace-gates.sh | root) [arguments]"
    exit 2
    ;;
esac

root="${LORE_EDEN_ROOT:-}"
found_by="the LORE_EDEN_ROOT environment variable"
if [ -z "$root" ]; then
  root="$(git -C "$TOP" config --type=path --get lore-eden.root)"
  rc=$?
  # 1 is "not set". Anything else is a config git could not read, and reading
  # that as "no lore-eden here" would skip the gates.
  [ "$rc" -le 1 ] || refuse "git could not read lore-eden.root (exit $rc)"
  found_by="git config lore-eden.root"
fi
if [ -z "$root" ]; then
  common="$(git -C "$TOP" rev-parse --path-format=absolute --git-common-dir)" ||
    refuse "git could not find this repository's primary checkout from $TOP"
  root="$(dirname "$(dirname "$common")")/lore-eden"
  found_by=""
fi

if [ -n "$found_by" ] || [ -e "$root" ]; then
  case "$root" in
    /*) ;;
    *) refuse "$found_by is '$root', which is not an absolute path" ;;
  esac
  entry="$root/gates/scripts/workspace-gates.sh"
  [ -f "$entry" ] ||
    refuse "$root${found_by:+ (from $found_by)} has no gates/scripts/workspace-gates.sh; it is not lore-eden, or is a checkout that needs to pull main"
  if [ "$name" = root ]; then
    printf '%s\n' "$root"
    exit 0
  fi
  exec bash "$entry" "$@"
fi

case "$name $* " in
  "workspace-gates.sh "*" --surface hook "*)
    say "not installed on this machine (looked for $root)"
    say "SKIPPED its gates; this commit is unchecked by them"
    say "point this clone at lore-eden:  git config lore-eden.root /path/to/lore-eden"
    exit 0
    ;;
esac
refuse "not installed on this machine (looked for $root)"
