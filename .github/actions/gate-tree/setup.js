const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

if (process.env.GITHUB_EVENT_NAME === "pull_request") {
  const root = fs.mkdtempSync(path.join(process.env.RUNNER_TEMP, "gate-tree-"));
  fs.appendFileSync(process.env.GITHUB_STATE, `root=${root}\n`);
  const memory = path.join(root, "memory");
  fs.mkdirSync(memory, { mode: 0o700 });
  fs.mkdirSync(path.join(root, "disk"), { mode: 0o700 });
  const options = `size=2G,mode=0700,uid=${process.getuid()},gid=${process.getgid()},nodev,nosuid`;
  execFileSync("sudo", ["-n", "mount", "-t", "tmpfs", "-o", options, "tmpfs", memory]);
  console.log("Mounted private pytest tmpfs", memory, options);
  // Only pytest's tree moves. Leave the system temp directory and Docker volumes alone.
  fs.appendFileSync(process.env.GITHUB_ENV, [
    `EAIEF_GATE_TREE=${root}`,
    `PYTEST_DEBUG_TEMPROOT=${memory}`,
    `PYTHONPATH=${[__dirname, process.env.PYTHONPATH].filter(Boolean).join(":")}`,
    "PYTEST_PLUGINS=gate_tree",
    "",
  ].join("\n"));
}
