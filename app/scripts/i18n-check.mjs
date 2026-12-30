// Перевірка перекладів: кожен рядок із t("…") / N("…") у src має бути в словнику EN.
//   bun scripts/i18n-check.mjs      → код 1, якщо бракує перекладів; зайві ключі — попередження.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = join(root, "src");

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    return statSync(p).isDirectory() ? walk(p) : /\.(svelte|ts)$/.test(name) ? [p] : [];
  });
}

// t( або N( з рядковим літералом першим аргументом; «t» не має бути частиною довшого імені чи властивістю.
const CALL = /(?<![\w$.])(?:t|N)\(\s*("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\$]|\\.)*`)/g;
const unquote = (lit) => lit.slice(1, -1).replace(/\\(.)/g, (_, c) => (c === "n" ? "\n" : c));

const used = new Map(); // ключ → перше місце
for (const file of walk(src)) {
  if (file.endsWith("i18n.en.ts")) continue;
  const text = readFileSync(file, "utf8");
  for (const m of text.matchAll(CALL)) {
    const key = unquote(m[1]);
    const line = text.slice(0, m.index).split("\n").length;
    if (!used.has(key)) used.set(key, `${relative(root, file).replaceAll("\\", "/")}:${line}`);
  }
}

const { EN } = await import("../src/lib/i18n.en.ts");
const missing = [...used].filter(([k]) => !(k in EN));
const unusedKeys = Object.keys(EN).filter((k) => !used.has(k));
const empty = Object.entries(EN).filter(([, v]) => !v.trim()).map(([k]) => k);
// Заповнювачі {name} мають збігатися в джерелі й перекладі.
const holes = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(",");
const mismatched = Object.entries(EN).filter(([k, v]) => holes(k) !== holes(v)).map(([k]) => k);

for (const k of unusedKeys) console.warn(`warn: unused EN key: ${JSON.stringify(k)}`);
for (const [k, where] of missing) console.error(`MISSING: ${JSON.stringify(k)}  (${where})`);
for (const k of empty) console.error(`EMPTY: ${JSON.stringify(k)}`);
for (const k of mismatched) console.error(`PLACEHOLDERS differ: ${JSON.stringify(k)}`);

const bad = missing.length + empty.length + mismatched.length;
console.log(`i18n: ${used.size} keys in code, ${Object.keys(EN).length} in EN, ` +
  `${missing.length} missing, ${unusedKeys.length} unused, ${mismatched.length} placeholder mismatches`);
process.exit(bad ? 1 : 0);
