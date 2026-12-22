#!/usr/bin/env node
/**
 * A primitive never imports an adapter, proven on source.
 *
 * A published component kit tiers its public surface: a **primitive** takes no
 * data dependency and performs no I/O, an **adapter** knows a wire format or an
 * endpoint, and an **internal** directory is the package's own plumbing. The
 * tiering is only worth anything if the dependency arrow runs one way — an
 * adapter may know the primitives it carries over a wire, and a primitive that
 * reaches an adapter has quietly acquired a socket.
 *
 * `ts/tests/distOutput.test.ts:333` already proves this on **built output**: it
 * walks each primitive subpath's emitted bundle and asserts no adapter marker
 * appears in it. That test is the stronger one and it stays. What it cannot do
 * is run at pre-commit, because it needs `ts/dist` and a build is not something
 * a hook can afford. So this gate proves the same property on source,
 * diff-scoped and with no build, and the two are expected to agree.
 *
 * ## The tiers are read, never restated
 *
 * Every tier in this file comes out of the graded repository's own
 * `src/surface.ts`. A gate carrying its own list of adapter directories would
 * pass every test written against today's tree and go silently wrong the day a
 * third adapter is added — which is exactly the drift `registry.py`'s docstring
 * describes ("the gate list existed in four places and had already drifted").
 * Two consequences the tests pin: re-tiering a directory moves the verdict with
 * it, and a directory `surface.ts` does not classify is **reported**, not
 * guessed. Defaulting an unclassified directory to `primitive` silently widens
 * the rule; defaulting it to `adapter` silently narrows it.
 *
 * A missing or unreadable `surface.ts` is a refusal rather than a pass. With no
 * tiers there is no rule, and a gate that reports a pass there has been off
 * since whenever the file moved.
 *
 * ## What counts as an import
 *
 * The AST, so a comment naming an adapter is prose and a string holding its
 * path is a string. `import type` is excluded: it is erased at compile time and
 * cannot pull an adapter into a primitive's bundle, which is the property
 * `distOutput.test.ts` measures — flagging it would make the two disagree.
 *
 * Both spellings of reaching an area are caught. `../sockets/transport` is the
 * relative one; `@lore-eden/ui/sockets` is the long way round, and a gate
 * matching only relative paths misses it. Because the graded repository's own
 * package name is not something this gate can rely on knowing (a consumer's
 * manifest may sit anywhere), a bare specifier is read by its trailing path
 * segment: `<anything>/sockets` is an import of the `sockets` area. That is
 * deliberately loose in one direction only — it can over-match a third-party
 * package whose last subpath segment happens to be an area's name, which is a
 * finding a reader can see is wrong, rather than under-matching a real reach
 * into an adapter, which is a finding nobody ever sees.
 *
 * Usage:
 *     ts_layering_check.cjs [files...]
 *     ts_layering_check.cjs --repo PATH --scope worktree|staged|branch
 */

const fs = require("fs");
const path = require("path");

const {
  UnexaminableError,
  parseGradedFile,
  readSource,
  runGate,
  tsSourceRoot,
  walk,
} = require("./ts_gate_harness.cjs");

/** Where the tiers live, relative to the TypeScript project directory. */
const SURFACE_RELATIVE = path.join("src", "surface.ts");

/**
 * The tiers, read off `src/surface.ts`.
 *
 * Matched by text rather than by AST, and confined to everything *after* the
 * first mention of `PUBLIC_SUBPATHS`, because the file states the rule in prose
 * above the list and the helpers `primitive`/`adapter` are defined above it
 * too. Two entry spellings are accepted, because the real file and a minimal
 * one legitimately differ:
 *
 *     primitive('tokens')                                  — the helper form
 *     { subpath: './tokens', dir: 'tokens', tier: 'primitive' }  — the literal
 *
 * A file that yields no entry at all is unreadable for this purpose, whatever
 * the reason, and the caller refuses.
 */
function readTiers(surfacePath) {
  const text = fs.readFileSync(surfacePath, "utf8");
  const marker = text.indexOf("PUBLIC_SUBPATHS");
  const body = marker === -1 ? "" : text.slice(marker);
  const tiers = new Map();

  for (const match of body.matchAll(/\b(primitive|adapter)\(\s*['"]([A-Za-z0-9_-]+)['"]\s*\)/g)) {
    tiers.set(match[2], match[1]);
  }
  for (const match of body.matchAll(
    /dir:\s*['"]([A-Za-z0-9_-]+)['"][^}]*?tier:\s*['"](primitive|adapter)['"]/g,
  )) {
    tiers.set(match[1], match[2]);
  }
  for (const match of body.matchAll(
    /tier:\s*['"](primitive|adapter)['"][^}]*?dir:\s*['"]([A-Za-z0-9_-]+)['"]/g,
  )) {
    tiers.set(match[2], match[1]);
  }

  const internal = new Set();
  const internalBlock = /INTERNAL_DIRS[^=]*=\s*\[([^\]]*)\]/.exec(text);
  if (internalBlock) {
    for (const match of internalBlock[1].matchAll(/['"]([A-Za-z0-9_-]+)['"]/g)) {
      internal.add(match[1]);
    }
  }
  return { tiers, internal };
}

/** The tiers for this repository, or a refusal naming the file they live in. */
function tiersOrRefuse(repoRoot) {
  const surfacePath = path.join(tsSourceRoot(repoRoot), SURFACE_RELATIVE);
  const shown = path.relative(repoRoot, surfacePath) || surfacePath;
  if (!fs.existsSync(surfacePath)) {
    throw new UnexaminableError(
      `${shown} is not present, so this run has no tiers to apply; with no tiers ` +
        "there is no layering rule, and a pass here would mean the gate has been off " +
        "since the file moved",
    );
  }
  const { tiers, internal } = readTiers(surfacePath);
  if (tiers.size === 0) {
    throw new UnexaminableError(
      `${shown} yielded no tiered directory this run could read, so it cannot be ` +
        "treated as the enumeration the rule is derived from",
    );
  }
  return { tiers, internal, shown };
}

/**
 * The area a path under `src/` belongs to, or null when it belongs to none.
 *
 * `src/surface.ts` and `src/index.ts` sit at the top level and are nobody's
 * area: they are the surface declaration and the root barrel, and neither is a
 * module a tier applies to.
 */
function areaOf(filePath, sourceDir) {
  const relative = path.relative(sourceDir, filePath);
  if (relative.startsWith("..") || path.isAbsolute(relative)) return null;
  const parts = relative.split(path.sep);
  return parts.length > 1 ? parts[0] : null;
}

/** Every module specifier this file imports a *value* from, with its line. */
function valueImports(ast) {
  const found = [];
  walk(ast, (node) => {
    const isImport = node.type === "ImportDeclaration";
    const isReExport =
      node.type === "ExportNamedDeclaration" || node.type === "ExportAllDeclaration";
    if (!isImport && !isReExport) return undefined;
    // `import type` / `export type` is erased, so it cannot carry an adapter
    // into a primitive's bundle. Flagging it would disagree with the built-output
    // test this gate mirrors.
    if (node.importKind === "type" || node.exportKind === "type") return undefined;
    const source = node.source;
    if (!source || typeof source.value !== "string") return undefined;
    found.push({ specifier: source.value, line: source.loc ? source.loc.start.line : 0 });
    return undefined;
  });
  return found;
}

/**
 * The area a specifier reaches, or null.
 *
 * A relative specifier is resolved against the importing file and read back as
 * an area the same way any other path is. A bare one is read by its trailing
 * segment — see the module docstring for why that is the loose direction worth
 * taking.
 */
function areaReached(specifier, fromFile, sourceDir, known) {
  if (specifier.startsWith(".")) {
    const resolved = path.resolve(path.dirname(fromFile), specifier);
    return areaOf(resolved, sourceDir);
  }
  const segments = specifier.split("/").filter(Boolean);
  const last = segments[segments.length - 1];
  return segments.length > 1 && known.has(last) ? last : null;
}

runGate({
  title: "TypeScript layering",
  suffixes: [".ts", ".tsx"],
  footer: [
    "   An adapter knows a wire format or an endpoint; a primitive takes no data",
    "   dependency and performs no I/O. The tiers are read from src/surface.ts —",
    "   change the tier there if the classification is what is wrong.",
  ],
  grade: ({ repoRoot }, { files }) => {
    const { tiers, internal, shown } = tiersOrRefuse(repoRoot);
    const sourceDir = path.join(tsSourceRoot(repoRoot), "src");
    const known = new Set([...tiers.keys(), ...internal]);
    const findings = [];

    for (const filePath of files) {
      const area = areaOf(filePath, sourceDir);
      if (area === null) continue;
      if (!known.has(area)) {
        findings.push(
          `${filePath}: \`${area}\` is a directory under src/ that ${shown} does not ` +
            "classify. Add it there as a primitive, an adapter or an internal dir — a " +
            "gate that guessed would either widen or narrow this rule silently",
        );
        continue;
      }
      if (tiers.get(area) !== "primitive") continue;

      const content = readSource(filePath, repoRoot);
      const ast = parseGradedFile(filePath, content);
      for (const { specifier, line } of valueImports(ast)) {
        const reached = areaReached(specifier, filePath, sourceDir, known);
        if (reached === null || tiers.get(reached) !== "adapter") continue;
        findings.push(
          `${filePath}:${line}: \`${area}\` is a primitive and \`${specifier}\` reaches the ` +
            `adapter \`${reached}\`. An adapter may know a primitive; the arrow does not ` +
            "run the other way",
        );
      }
    }
    return findings;
  },
  // The record the census ratchets lives outside `ts/`, and this gate's subject
  // does not — but both are reached through one scope helper, and confining
  // discovery to the TypeScript project is this gate's correct answer.
  selectRoot: (repoRoot) => tsSourceRoot(repoRoot),
});
