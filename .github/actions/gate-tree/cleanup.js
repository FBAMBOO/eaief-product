const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

// Only diagnose a failed unmount. Do not print arguments, paths or file contents.
function reportHolders(memory) {
  const device = fs.statSync(memory).dev;
  const holders = [];
  for (const pid of fs.readdirSync("/proc")) {
    if (!/^\d+$/.test(pid)) continue;
    const proc = path.join("/proc", pid);
    try {
      const fds = fs.readdirSync(path.join(proc, "fd"));
      const handles = ["cwd", "root", "exe", ...fds.map(fd => `fd/${fd}`)];
      const onMount = handle =>
        fs.statSync(path.join(proc, handle), { throwIfNoEntry: false })?.dev === device;
      if (handles.some(onMount)) {
        const name = fs.readFileSync(path.join(proc, "comm"), "utf8").trim();
        holders.push(`PID ${pid} (${name.replace(/[^\w.-]/g, "?")})`);
      }
    } catch {
      // The process may have exited or belong to another user.
    }
  }
  console.error(
    "Processes holding the pytest mount:",
    holders.join(", ") || "none visible",
    "(not checked: processes with unreadable entries and files held only by memory mappings)"
  );
}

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
    const missing = ["gw0", "gw1"].filter(id => !fs.existsSync(path.join(root, id)));
    if (missing.length) {
      console.error(
        `Pytest did not confirm startup for ${missing.join(", ")}. Check the test step for the first error.`
      );
      process.exitCode = 1;
    }
  } finally {
    if (mounted) {
      try {
        execFileSync("sudo", ["-n", "umount", "--", memory], { stdio: "inherit" });
      } catch (error) {
        try {
          reportHolders(memory);
        } catch {
          console.error("Failed to list processes holding the pytest mount.");
        }
        throw error;
      }
    }
    fs.rmSync(root, { recursive: true });
  }
}
