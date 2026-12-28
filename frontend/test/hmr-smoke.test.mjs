import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import {
  access,
  copyFile,
  link,
  mkdir,
  mkdtemp,
  readFile,
  readdir,
  readlink,
  symlink,
  rm,
  writeFile
} from "node:fs/promises";
import { connect, createServer } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { performance } from "node:perf_hooks";
import test from "node:test";
import { fileURLToPath } from "node:url";

const frontendRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const sourcePagePath = join(frontendRoot, "src", "app", "ops-preview", "page.js");
const sourceNextCliPath = join(frontendRoot, "node_modules", "next", "dist", "bin", "next");
const initialMarker = "ops-preview-hmr-marker-v1";
const reloadedMarker = "ops-preview-hmr-marker-v2";
const forbiddenPorts = new Set([3000, 18180, 18190]);

const copiedProjectFiles = [
  "package.json",
  "next.config.mjs",
  "jsconfig.json",
  join("src", "app", "layout.js"),
  join("src", "app", "globals.css"),
  join("src", "app", "ops-preview", "page.js")
];

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function freeLoopbackPort() {
  for (let attempt = 0; attempt < 20; attempt += 1) {
    const server = createServer();
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const { port } = server.address();
    await new Promise((resolve, reject) => {
      server.close((error) => (error ? reject(error) : resolve()));
    });
    if (!forbiddenPorts.has(port)) return port;
  }
  throw new Error("no usable ephemeral loopback port found");
}

function captureOutput(child) {
  const output = { stdout: "", stderr: "" };
  child.stdout?.on("data", (chunk) => {
    output.stdout = (output.stdout + chunk.toString("utf8")).slice(-4096);
  });
  child.stderr?.on("data", (chunk) => {
    output.stderr = (output.stderr + chunk.toString("utf8")).slice(-4096);
  });
  return output;
}

function compact(text) {
  return text.replace(/\s+/g, " ").trim().slice(-600);
}

function formatOutput(output) {
  return `stdout=${JSON.stringify(compact(output.stdout))} stderr=${JSON.stringify(compact(output.stderr))}`;
}

function childHasExited(child) {
  return child.exitCode !== null || child.signalCode !== null;
}

async function waitForMarker(url, marker, child, output, timeoutMs) {
  const deadline = performance.now() + timeoutMs;
  let lastError = "no response yet";
  while (performance.now() < deadline) {
    if (childHasExited(child)) {
      throw new Error(
        `next dev exited before ${marker}: code=${child.exitCode} signal=${child.signalCode}; ${formatOutput(output)}`
      );
    }
    try {
      const response = await fetch(url, {
        cache: "no-store",
        signal: AbortSignal.timeout(2500)
      });
      const body = await response.text();
      if (response.status === 200 && body.includes(marker)) return body;
      lastError = `status=${response.status} markerPresent=${body.includes(marker)} bodyTail=${JSON.stringify(compact(body).slice(-240))}`;
    } catch (error) {
      lastError = error instanceof Error ? error.message : String(error);
    }
    await delay(250);
  }
  throw new Error(`timed out after ${timeoutMs}ms waiting for ${marker}; ${lastError}; ${formatOutput(output)}`);
}

async function observeExit(exitPromise, timeoutMs) {
  return Promise.race([
    exitPromise.then((value) => value, () => false),
    delay(timeoutMs).then(() => false)
  ]);
}

async function terminateProcessTree(child, exitPromise) {
  if (!child || child.pid == null) {
    return { exitObserved: true, method: "not-started", taskkillStatus: null };
  }
  if (childHasExited(child)) {
    return {
      exitObserved: true,
      method: "already-exited",
      taskkillStatus: null,
      exitCode: child.exitCode,
      signalCode: child.signalCode
    };
  }

  let taskkillStatus = null;
  if (process.platform === "win32") {
    const result = spawnSync("taskkill.exe", ["/PID", String(child.pid), "/T", "/F"], {
      encoding: "utf8",
      windowsHide: true
    });
    taskkillStatus = result.status;
  } else {
    try {
      process.kill(-child.pid, "SIGTERM");
    } catch {
      try {
        child.kill("SIGTERM");
      } catch {
      }
    }
  }

  let exitObserved = await observeExit(exitPromise, 5000);
  if (!exitObserved && process.platform !== "win32") {
    try {
      process.kill(-child.pid, "SIGKILL");
    } catch {
      try {
        child.kill("SIGKILL");
      } catch {
      }
    }
    exitObserved = await observeExit(exitPromise, 2000);
  }

  return {
    exitObserved,
    method: process.platform === "win32" ? "taskkill-tree" : "process-group-signal",
    taskkillStatus
  };
}

function canConnect(port) {
  return new Promise((resolve) => {
    let settled = false;
    const socket = connect({ host: "127.0.0.1", port });
    const finish = (value) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolve(value);
    };
    socket.once("connect", () => finish(true));
    socket.once("error", () => finish(false));
    socket.setTimeout(750, () => finish(false));
  });
}

async function hardlinkTree(source, target) {
  await mkdir(target, { recursive: true });
  for (const entry of await readdir(source, { withFileTypes: true })) {
    const sourcePath = join(source, entry.name);
    const targetPath = join(target, entry.name);
    if (entry.isDirectory()) {
      await hardlinkTree(sourcePath, targetPath);
    } else if (entry.isFile()) {
      await link(sourcePath, targetPath);
    } else if (entry.isSymbolicLink()) {
      await symlink(await readlink(sourcePath), targetPath);
    } else {
      throw new Error(`unsupported node_modules entry type: ${sourcePath}`);
    }
  }
}

async function createIsolatedNextProject() {
  const tempRoot = await mkdtemp(join(tmpdir(), "demo1-ops-preview-hmr-"));
  try {
    for (const relativePath of copiedProjectFiles) {
      const target = join(tempRoot, relativePath);
      await mkdir(dirname(target), { recursive: true });
      await copyFile(join(frontendRoot, relativePath), target);
    }
    await hardlinkTree(join(frontendRoot, "node_modules"), join(tempRoot, "node_modules"));
  } catch (error) {
    await rm(tempRoot, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 }).catch(() => {});
    throw error;
  }
  return {
    tempRoot,
    pagePath: join(tempRoot, "src", "app", "ops-preview", "page.js"),
    nextCliPath: join(tempRoot, "node_modules", "next", "dist", "bin", "next")
  };
}

async function removeWithRetries(target) {
  let lastError = null;
  for (let attempt = 0; attempt < 6; attempt += 1) {
    try {
      await rm(target, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 });
      return;
    } catch (error) {
      lastError = error;
      await delay(300);
    }
  }
  throw lastError;
}

test("ops-preview reloads its HMR marker on an isolated ephemeral Next dev port", { timeout: 180000 }, async () => {
  let tempRoot = null;
  let child = null;
  let exitPromise = null;
  let output = { stdout: "", stderr: "" };
  let port = null;
  let startupMs = null;
  let reloadMs = null;
  let teardown = null;
  let primaryError = null;
  let cleanupError = null;

  try {
    await access(sourceNextCliPath);
    const originalSource = await readFile(sourcePagePath, "utf8");
    assert.match(originalSource, new RegExp(initialMarker));
    assert.match(originalSource, /export const dynamic = "force-dynamic";/);
    assert.doesNotMatch(originalSource, /chat\/(page|lab)/);

    const packageJson = JSON.parse(await readFile(join(frontendRoot, "package.json"), "utf8"));
    assert.match(packageJson.dependencies.next, /^16\./);

    const mutatedSource = originalSource.replaceAll(initialMarker, reloadedMarker);
    assert.notEqual(mutatedSource, originalSource);

    const project = await createIsolatedNextProject();
    tempRoot = project.tempRoot;
    const copiedSource = await readFile(project.pagePath, "utf8");
    assert.equal(copiedSource, originalSource);

    port = await freeLoopbackPort();
    assert.equal(forbiddenPorts.has(port), false, `ephemeral port ${port} collided with a forbidden port`);
    const url = `http://127.0.0.1:${port}/ops-preview`;

    const env = {
      ...process.env,
      NODE_ENV: "development",
      NEXT_TELEMETRY_DISABLED: "1"
    };
    delete env.PORT;

    const startedAt = performance.now();
    child = spawn(process.execPath, [
      project.nextCliPath,
      "dev",
      "--hostname",
      "127.0.0.1",
      "--port",
      String(port)
    ], {
      cwd: tempRoot,
      detached: process.platform !== "win32",
      env,
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true
    });
    exitPromise = once(child, "exit").then(() => true, () => false);
    output = captureOutput(child);

    const initialHtml = await waitForMarker(url, initialMarker, child, output, 90000);
    startupMs = Math.round(performance.now() - startedAt);
    assert.ok(initialHtml.includes(initialMarker));

    await writeFile(project.pagePath, mutatedSource, "utf8");
    const reloadStartedAt = performance.now();
    const reloadedHtml = await waitForMarker(url, reloadedMarker, child, output, 60000);
    reloadMs = Math.round(performance.now() - reloadStartedAt);
    assert.ok(reloadedHtml.includes(reloadedMarker));
    assert.ok(startupMs >= 0);
    assert.ok(reloadMs >= 0);
  } catch (error) {
    primaryError = error;
  }

  try {
    if (child) teardown = await terminateProcessTree(child, exitPromise);
    if (tempRoot) await removeWithRetries(tempRoot);
    if (teardown && !teardown.exitObserved) {
      throw new Error(`next dev child tree did not exit after teardown: ${JSON.stringify(teardown)}`);
    }
    if (port && await canConnect(port)) {
      throw new Error(`ephemeral port ${port} is still accepting connections after teardown`);
    }
  } catch (error) {
    cleanupError = error;
  }

  if (primaryError && cleanupError) {
    throw new Error(`primary: ${primaryError.message}; cleanup: ${cleanupError.message}`);
  }
  if (primaryError) throw primaryError;
  if (cleanupError) throw cleanupError;

  assert.equal(teardown.exitObserved, true);
  console.log(
    `hmr-smoke port=${port} startupMs=${startupMs} reloadMs=${reloadMs} teardown=${teardown.method} taskkillStatus=${teardown.taskkillStatus}`
  );
});
