#!/usr/bin/env bash
#
# Prove @lore-eden/ui is installable and importable by somebody who is not us.
#
# Two applications sharing source by copy is the state this package exists to
# end, and a test that imports `../src/...` cannot tell the difference. So this
# packs the package, installs the tarball into a directory under `mktemp -d`
# *outside* this checkout, and imports it from there by name — through the
# `exports` map, with no path mapping, no TypeScript transform and no CSS
# transform.
#
# It exercises both module systems because AC7 names Jest, whose default
# runtime is CommonJS: an ESM-only artifact would make every consumer pass
# --experimental-vm-modules.
#
# Run it from anywhere: `ts/scripts/consumer-smoke.sh`.
set -euo pipefail

TS_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONSUMER="$(mktemp -d "${TMPDIR:-/tmp}/lore-eden-ui-consumer.XXXXXX")"
trap 'rm -rf "$CONSUMER"' EXIT

case "$CONSUMER" in
  "$TS_ROOT"*)
    echo "consumer-smoke: refusing to install inside the checkout at $TS_ROOT" >&2
    exit 1
    ;;
esac

echo "consumer-smoke: building @lore-eden/ui"
npm --prefix "$TS_ROOT" run build >/dev/null

echo "consumer-smoke: packing"
TARBALL_NAME="$(cd "$TS_ROOT" && npm pack --silent --ignore-scripts)"
TARBALL="$TS_ROOT/$TARBALL_NAME"
trap 'rm -rf "$CONSUMER"; rm -f "$TARBALL"' EXIT

echo "consumer-smoke: installing $TARBALL_NAME into $CONSUMER"
cat > "$CONSUMER/package.json" <<'JSON'
{
  "name": "lore-eden-ui-consumer",
  "version": "0.0.0",
  "private": true,
  "type": "module"
}
JSON
npm install --prefix "$CONSUMER" --no-audit --no-fund --silent \
  "$TARBALL" react@^19 react-dom@^19

INSTALLED="$CONSUMER/node_modules/@lore-eden/ui"

# The package must ship compiled output, not source. `files: ["dist"]` alone
# does not stop a build that emits .ts into dist, so the installed tree is the
# thing checked, not the manifest.
echo "consumer-smoke: asserting the installed tree ships no TypeScript source"
STRAY_TS="$(find "$INSTALLED" -name '*.ts' ! -name '*.d.ts' -print)"
if [ -n "$STRAY_TS" ]; then
  echo "consumer-smoke: TypeScript source in the installed package:" >&2
  echo "$STRAY_TS" >&2
  exit 1
fi

echo "consumer-smoke: importing three subpaths as ESM"
cat > "$CONSUMER/esm-check.mjs" <<'JS'
import { createRequire } from 'node:module';

import * as panes from '@lore-eden/ui/panes';
import * as chat from '@lore-eden/ui/chat';
import * as tokens from '@lore-eden/ui/tokens';

for (const [name, mod] of [['panes', panes], ['chat', chat], ['tokens', tokens]]) {
  if (Object.keys(mod).length === 0) {
    throw new Error(`@lore-eden/ui/${name} resolved to an empty module`);
  }
}
if (typeof tokens.tokens?.accent !== 'string') {
  throw new Error('@lore-eden/ui/tokens does not carry the token table');
}

// The stylesheet is resolved, not imported: Node cannot execute CSS, and the
// point is that the `exports` map exposes the file at all.
const resolved = createRequire(import.meta.url).resolve('@lore-eden/ui/styles.css');
if (!resolved.endsWith('.css')) {
  throw new Error(`@lore-eden/ui/styles.css resolved to ${resolved}`);
}
console.log('esm ok');
JS
node "$CONSUMER/esm-check.mjs"

echo "consumer-smoke: requiring the same three subpaths as CommonJS"
cat > "$CONSUMER/cjs-check.cjs" <<'JS'
const panes = require('@lore-eden/ui/panes');
const chat = require('@lore-eden/ui/chat');
const tokens = require('@lore-eden/ui/tokens');

for (const [name, mod] of [['panes', panes], ['chat', chat], ['tokens', tokens]]) {
  if (Object.keys(mod).length === 0) {
    throw new Error(`@lore-eden/ui/${name} required to an empty module`);
  }
}
if (typeof tokens.tokens.accent !== 'string') {
  throw new Error('@lore-eden/ui/tokens does not carry the token table');
}
require.resolve('@lore-eden/ui/styles.css');
console.log('cjs ok');
JS
node "$CONSUMER/cjs-check.cjs"

echo "consumer-smoke: ok"
