#!/usr/bin/env node
/**
 * Count the importers of every primitive, and refuse to let the unused set grow.
 *
 * `empty.tsx` and `item.tsx` shipped in this kit with zero importers
 * (`lor-what-new-83`). The reference this ticket surveys has the same
 * primitives *and imports them* — 18 files import its shared dialog. A
 * primitive nobody imports is not a primitive, it is a file, and a kit cannot
 * tell the difference without counting.
 *
 * The operator's answer (artifact fa048323) was **record them, delete nothing**:
 * a dated allowlist of today's zero-importer primitives that may only shrink,
 * naming the missing product app as the reason it is not empty. So this gate's
 * job is to stop the set growing, not to empty it. A zero-importer primitive on
 * the allowlist is clean, which means there is never a reason to reach for
 * deletion to go green.
 *
 * ## Two contracts a number cannot carry
 *
 * **What a primitive is**, fixed by the specification: an exported Capitalized
 * symbol defined in a `.tsx` under the source root, excluding SCREAMING_CASE
 * constants and `*Props` types. The looser reading that counts module constants
 * (`ANY`, `BORDER`, `COMPACT`, `EMPTY`, `HOME`, `ICON`, `LAYER`, `MAX`, `MIN`,
 * `PANE`, `RECT`, `SCREEN`, `XY`, `ZOOM` …) is the mistake that produced the
 * figure 27 an earlier plan version recorded; not one of those is a primitive.
 *
 * **What an importer is**, which the criterion does not fix and which moves the
 * answer by ten entries on this repository's own tree: a barrel re-export is
 * **not** an importer. `export { Toast } from './Toast'` publishes it; it does
 * not use it, and a primitive reachable only because its own area's `index.ts`
 * re-exports it has no consumer — precisely the condition the census exists to
 * make visible. An `index.tsx` is a barrel too: an area that re-exports a
 * component and a type together legitimately writes one, and reading only
 * `/index.ts` would make its re-export clear every primitive in the area at
 * once. Nor is a test an importer: the criterion's own wording is "no importer
 * outside `ts/tests`", and the census reads only the source root, so a file
 * outside it is not counted by construction.
 *
 * ## Why nothing is read with `grep`, and nothing is matched on raw text
 *
 * Eight `.tsx` files under `ts/src` hold a UTF-8 character in their prose, and
 * `grep` without `-a` reads them as **binary** and prints "Binary file …
 * matches" instead of the line. A census shelling out to `grep` under-counts
 * both the primitives in those files and their importers, and the second half
 * is the dangerous one: an importer the gate cannot see makes a *live* primitive
 * look like a zero-importer one. So the tree is read with the filesystem, as
 * UTF-8.
 *
 * Comments **and strings** are blanked before anything is counted.
 * `// Shell deliberately does not use Toast` is a mention and not an importer,
 * and so is `track('Toast')` — the same mention with no comment marker. A
 * stripper that read only comments would make that exclusion cosmetic.
 *
 * ## The burn-down
 *
 * The record also carries the count of absolute `font-size` literals in
 * stylesheets under the source root. The gate prints the measured number and
 * fails when it exceeds the recorded one, which makes it a ratchet rather than
 * a floor: a commit that converts one lowers the record to match, and the gate
 * says the new number so that commit knows what to write. `font-size:
 * var(--fs-micro)` is the fix and is counted as nothing.
 *
 * Usage:
 *     ts_primitive_census_check.cjs [files...]
 *     ts_primitive_census_check.cjs --repo PATH --scope worktree|staged|branch
 */

const fs = require("fs");
const path = require("path");
const { spawnSync } = require("child_process");

const { UnexaminableError, runGate } = require("./ts_gate_harness.cjs");

/** The gate's own record: the dated allowlist and the burn-down, in one file. */
const RECORD_RELATIVE = path.join("gates", "lore_eden_gates", "primitive_census_allowlist.json");

/** An exported Capitalized symbol, over comment- and string-blanked text. */
const EXPORTED_SYMBOL =
  /^[ \t]*export\s+(?:default\s+)?(?:async\s+)?(?:const|function|class)\s+([A-Za-z_$][A-Za-z0-9_$]*)/gm;

const SCREAMING_CASE = /^[A-Z0-9_]+$/;

/**
 * An absolute length, not a `var()`, not a keyword, not a percentage.
 *
 * Spelled exactly as `ts/tests/primitiveSourceFixture.ts` spells it, including
 * the three forms the obvious pattern misses — a leading dot (`.5px`), an
 * uppercase unit (`9.5PX`) and a signed length (`+9px`), each of which lands
 * below the 10px functional floor while reading as nothing. The two scans have
 * to agree: the test asserts measured equals recorded, and a gate counting a
 * different population than the test would make that comparison meaningless.
 */
const ABSOLUTE_FONT_SIZE = /font-size:\s*[+]?(?:\d+(?:\.\d+)?|\.\d+)(?:px|pt|pc|in|cm|mm|Q)\b/gi;

/**
 * Comments and string literals blanked, newlines preserved.
 *
 * A single left-to-right pass with three states, because a comment marker
 * inside a string is text and a string quote inside a comment is not a string.
 * Blanked rather than removed so a line number still names the line a reader
 * will open.
 *
 * An unterminated single- or double-quoted string stops at the newline rather
 * than swallowing the rest of the file: in a `.tsx` that is an apostrophe in
 * JSX text, not a string, and a stripper that ran on would blank every
 * remaining import in the file and report its primitives as unimported.
 */
function blankCommentsAndStrings(text) {
  const out = [];
  const blank = (from, to) => out.push(text.slice(from, to).replace(/[^\n]/g, " "));
  let index = 0;
  let mark = 0;
  while (index < text.length) {
    const char = text[index];
    if (char === "/" && text[index + 1] === "*") {
      out.push(text.slice(mark, index));
      const close = text.indexOf("*/", index + 2);
      const end = close === -1 ? text.length : close + 2;
      blank(index, end);
      index = end;
      mark = index;
      continue;
    }
    if (char === "/" && text[index + 1] === "/") {
      out.push(text.slice(mark, index));
      const newline = text.indexOf("\n", index);
      const end = newline === -1 ? text.length : newline;
      blank(index, end);
      index = end;
      mark = index;
      continue;
    }
    if (char === '"' || char === "'" || char === "`") {
      out.push(text.slice(mark, index + 1));
      const start = index + 1;
      index = start;
      while (index < text.length) {
        if (text[index] === "\\") {
          index += 2;
          continue;
        }
        if (text[index] === char) break;
        if (text[index] === "\n" && char !== "`") break;
        index += 1;
      }
      blank(start, index);
      // `mark` lands on the terminator — the closing quote, or the newline that
      // ended an unterminated one — so the next push keeps it as itself. Index
      // then steps *past* a closing quote: leaving it on the quote would make
      // the next turn of the loop read that same quote as an opening one, and
      // from there every string and every stretch of code between them swap
      // places. The symptom is not a crash, it is a census that silently
      // counts two thirds of the tree.
      mark = index;
      if (text[index] === char) index += 1;
      continue;
    }
    index += 1;
  }
  out.push(text.slice(mark));
  return out.join("");
}

/** Every file under `dir`, recursively, as absolute paths. */
function filesUnder(dir) {
  if (!fs.existsSync(dir)) return [];
  return fs.readdirSync(dir).flatMap((entry) => {
    const full = path.join(dir, entry);
    return fs.statSync(full).isDirectory() ? filesUnder(full) : [full];
  });
}

/** A barrel: an area's own `index.ts` or `index.tsx`, whose job is to re-export. */
function isBarrel(filePath) {
  const name = path.basename(filePath);
  return name === "index.ts" || name === "index.tsx";
}

/** The record, or a refusal naming the file it should be in. */
function readRecord(repoRoot) {
  const recordPath = path.join(repoRoot, RECORD_RELATIVE);
  if (!fs.existsSync(recordPath)) {
    throw new UnexaminableError(
      `${RECORD_RELATIVE} is not present. It is the one place the allowlist and the ` +
        "burn-down are recorded, so without it there is nothing to ratchet against and " +
        "a pass would mean the gate has been off since the file was deleted",
    );
  }
  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(recordPath, "utf8"));
  } catch (err) {
    throw new UnexaminableError(
      `${RECORD_RELATIVE} could not be read as JSON (${err.message}), so this run has no ` +
        "allowlist to compare against",
    );
  }
  return parsed;
}

/**
 * The record as it stands in `HEAD`, or null when `HEAD` does not carry it.
 *
 * The growth check needs a before and an after, and adding a name to the list
 * instead of adding a consumer is indistinguishable from a legitimate edit
 * unless the gate compares against the committed copy. Null is the honest
 * answer the first time the record lands: there is no earlier set to have grown
 * from.
 *
 * The environment is scrubbed of the variables that bind git to a repository —
 * a hook runs with `GIT_DIR` set, and inheriting it would read the record out of
 * whichever checkout invoked the hook rather than the one being graded.
 */
function committedRecord(repoRoot) {
  const env = { ...process.env };
  for (const name of [
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_CEILING_DIRECTORIES",
    "GIT_PREFIX",
  ]) {
    delete env[name];
  }
  const shown = RECORD_RELATIVE.split(path.sep).join("/");
  const result = spawnSync("git", ["show", `HEAD:${shown}`], {
    cwd: repoRoot,
    encoding: "utf8",
    env,
    maxBuffer: 16 * 1024 * 1024,
  });
  if (result.status !== 0 || typeof result.stdout !== "string") return null;
  try {
    return JSON.parse(result.stdout);
  } catch {
    // An unparseable committed record is not an earlier allowlist, so there is
    // nothing to have grown from. The worktree copy is still graded in full.
    return null;
  }
}

/** Names from a record's `primitives`, as a set. */
function allowlistOf(record) {
  const listed = Array.isArray(record && record.primitives) ? record.primitives : [];
  return new Set(listed.filter((name) => typeof name === "string"));
}

runGate({
  title: "primitive census",
  suffixes: [".ts", ".tsx", ".css", ".json"],
  footer: [
    "   A zero-importer primitive on the dated allowlist is clean — nothing here asks",
    "   for a deletion. Give it a consumer, or say in the record why it has none.",
  ],
  grade: ({ repoRoot }, { files: _files }) => {
    const record = readRecord(repoRoot);
    const sourceRoot = typeof record.source_root === "string" ? record.source_root : "ts/src";
    const sourceDir = path.join(repoRoot, sourceRoot);
    if (!fs.existsSync(sourceDir)) {
      throw new UnexaminableError(
        `${RECORD_RELATIVE} names \`${sourceRoot}\` as its source_root, which is not a ` +
          "directory in this repository; the census cannot count a tree it cannot find",
      );
    }

    const findings = [];
    if (!String(record.measured_at || "").trim()) {
      findings.push(
        `${RECORD_RELATIVE}: the allowlist carries no \`measured_at\` date. It is dated ` +
          "or it is not an allowlist — an undated set is one nobody can tell from a habit",
      );
    }
    if (!String(record.reason || "").trim()) {
      findings.push(
        `${RECORD_RELATIVE}: the allowlist states no \`reason\`. The operator's answer was ` +
          "to record these and name what is missing, and a list with no reason is a list " +
          "nobody can retire",
      );
    }

    const tsxFiles = filesUnder(sourceDir).filter((file) => file.endsWith(".tsx"));
    const moduleFiles = filesUnder(sourceDir).filter(
      (file) => file.endsWith(".ts") || file.endsWith(".tsx"),
    );
    const code = new Map(
      moduleFiles.map((file) => [file, blankCommentsAndStrings(fs.readFileSync(file, "utf8"))]),
    );

    /** name -> the files defining it. A symbol exported twice is one primitive. */
    const definedIn = new Map();
    for (const file of tsxFiles) {
      for (const match of code.get(file).matchAll(EXPORTED_SYMBOL)) {
        const name = match[1];
        if (!/^[A-Z]/.test(name)) continue;
        if (SCREAMING_CASE.test(name)) continue;
        if (name.endsWith("Props")) continue;
        definedIn.set(name, new Set([...(definedIn.get(name) || []), file]));
      }
    }

    const allowed = allowlistOf(record);
    const unimported = [];
    for (const [name, definers] of [...definedIn].sort((a, b) => a[0].localeCompare(b[0]))) {
      const word = new RegExp(`\\b${name}\\b`);
      const consumer = moduleFiles.find(
        (file) => !definers.has(file) && !isBarrel(file) && word.test(code.get(file)),
      );
      if (consumer !== undefined) continue;
      unimported.push(name);
      if (allowed.has(name)) continue;
      const where = [...definers].map((file) => path.relative(repoRoot, file)).join(", ");
      findings.push(
        `${where}: \`${name}\` is a primitive with no importer outside the tests, and it is ` +
          `not in ${RECORD_RELATIVE}. Give it a consumer — nothing here asks for it to be ` +
          "deleted",
      );
    }

    for (const name of [...allowed].sort()) {
      if (definedIn.has(name)) continue;
      findings.push(
        `${RECORD_RELATIVE}: \`${name}\` is on the allowlist and the tree defines no such ` +
          "primitive. Nothing is deleted by this rule, so a name that went missing is a " +
          "rename — and the renamed primitive is a new zero-importer one under a new name",
      );
    }

    const before = committedRecord(repoRoot);
    if (before !== null) {
      const grown = [...allowed].filter((name) => !allowlistOf(before).has(name)).sort();
      if (grown.length > 0) {
        findings.push(
          `${RECORD_RELATIVE}: the allowlist may only shrink, and this change would grow it ` +
            `by ${grown.join(", ")}. Adding the name instead of adding a consumer is the ` +
            "move the record exists to refuse",
        );
      }
    }

    let literals = 0;
    for (const sheet of filesUnder(sourceDir).filter((file) => file.endsWith(".css"))) {
      const text = blankCommentsAndStrings(fs.readFileSync(sheet, "utf8"));
      literals += [...text.matchAll(ABSOLUTE_FONT_SIZE)].length;
    }
    const recorded =
      typeof record.font_size_literals === "number" ? record.font_size_literals : null;
    if (recorded === null) {
      findings.push(
        `${RECORD_RELATIVE}: no \`font_size_literals\` is recorded, so the burn-down has no ` +
          "number to ratchet",
      );
    } else if (literals > recorded) {
      findings.push(
        `${sourceRoot}: ${literals} absolute font-size literal(s) against ${recorded} ` +
          "recorded. The burn-down can only fall — put the size on the type scale rather " +
          "than writing a new literal",
      );
    }

    // Always, pass or fail: a census that reports a verdict without saying what
    // it counted is indistinguishable from one that counted nothing.
    console.log(
      `gate: primitive census examined ${definedIn.size} primitive(s) across ` +
        `${tsxFiles.length} .tsx file(s) under ${sourceRoot}; ${unimported.length} with no ` +
        `importer outside the tests, ${allowed.size} allowlisted; ${literals} absolute ` +
        `font-size literal(s) against ${recorded === null ? "none" : recorded} recorded.`,
    );

    return findings;
  },
  // The repository root, not the TypeScript project: the record this gate
  // ratchets lives under `gates/`, and a change that edits only the record is
  // exactly the one that must not arrive as `examined 0 file(s)` and a pass.
  selectRoot: (repoRoot) => repoRoot,
});
