// Worker build: install frontend deps only when missing (a local dev server
// locks esbuild.exe, so `npm ci` must not run on every local deploy), build
// the React app, then stage it into worker/public. Cross-platform (no rm/cp).
import { cpSync, existsSync, mkdirSync, rmSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const frontend = join(here, "..", "frontend");
const dist = join(frontend, "dist");
const pub = join(here, "public");

function run(cmd) {
  const r = spawnSync(cmd, { stdio: "inherit", shell: true, cwd: here });
  if (r.status !== 0) process.exit(r.status ?? 1);
}

// CI starts from a clean checkout (no node_modules) -> npm ci. Locally the
// deps are already installed and the dev server may hold file locks.
if (!existsSync(join(frontend, "node_modules"))) {
  console.log("[build] installing frontend dependencies (npm ci)");
  run(`npm ci --prefix "${frontend}"`);
}

console.log("[build] building frontend");
run(`npm run build --prefix "${frontend}"`);

rmSync(pub, { recursive: true, force: true });
mkdirSync(pub, { recursive: true });
cpSync(dist, pub, { recursive: true });
console.log(`[build] staged ${dist} -> ${pub}`);
