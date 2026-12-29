// Writes the sum of the sources beside the compiled screen; tests/test_view_assets.py computes the same.
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const web = fileURLToPath(new URL("..", import.meta.url));
const single = ["index.html", "package.json", "package-lock.json", "tsconfig.json", "vite.config.ts"];

function* below(folder) {
  for (const entry of readdirSync(join(web, folder), { withFileTypes: true })) {
    const name = `${folder}/${entry.name}`;
    if (entry.isDirectory()) yield* below(name);
    else if (!entry.name.includes(".test.") && entry.name !== ".DS_Store") yield name;
  }
}

function content(name) {
  const bytes = readFileSync(join(web, name));
  return name.endsWith(".png") ? bytes : Buffer.from(bytes.toString("latin1").replaceAll("\r\n", "\n"), "latin1");
}

const names = [...single, ...below("public"), ...below("src")];
names.sort((a, b) => Buffer.compare(Buffer.from(a), Buffer.from(b)));
const sum = createHash("sha256");
for (const name of names) {
  sum.update(name).update("\0").update(content(name)).update("\0");
}
writeFileSync(join(web, "../src/ddocgraph/view/static/source.sha256"), `${sum.digest("hex")}\n`);
