const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const root = process.env.STATE_root;
if (root) {
  const memory = path.join(root, "memory");
  // This step also runs after a worker crash or a watchdog exit, without a JUnit file.
  const mounted = fs.existsSync(memory) && fs.statSync(memory).dev !== fs.statSync(root).dev;
  try {
    if (!mounted) {
      const message = "Missing pytest tmpfs mount. Usage unavailable.";
      fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, message + "\n");
      throw new Error(message);
    }
    const usage = execFileSync("df", ["-B1", "-T", memory], { encoding: "utf8" });
    const stats = fs.statfsSync(memory);
    const full = stats.bavail === 0 || stats.ffree === 0 || fs.existsSync(path.join(root, "full"));
    const label = full ? "Storage full (ENOSPC or SQLITE_FULL) — check pytest tmpfs usage" : "Pytest tmpfs usage";
    const report = `### ${label} in bytes\n\n    ${usage.trim().replaceAll("\n", "\n    ")}\n`;
    console.log(report);
    fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, report);
    for (const id of ["gw0", "gw1"]) {
      if (!fs.existsSync(path.join(root, id))) {
        throw new Error(`No verified pytest base directory for ${id}`);
      }
    }
  } finally {
    if (mounted) {
      execFileSync("sudo", ["-n", "umount", "--", memory], { stdio: "inherit" });
    }
    fs.rmSync(root, { recursive: true });
  }
}
