#!/usr/bin/env python3
"""Live end-to-end Playwright persistent browser session & restart benchmark.

Spins up an isolated 127.0.0.1 HTTP dev dashboard server with in-memory
synthetic test credentials (never written to disk or stdout) and proves:
  1) Unauthenticated first access -> redirects to /login (REAUTH_REQUIRED)
  2) Initial normal login -> accesses /dashboard + submits interactive item form
  3) Full browser exit + fresh browser restart using same persistent profile ->
     accesses /dashboard with ZERO re-login (REUSE_VALID, login_posts delta = 0)
  4) Two more consecutive repeat sessions -> ZERO re-login / approval prompts
  5) Server-side session expiry (/api/expire) -> accurately detects REAUTH_REQUIRED
     without bypassing security
  6) Concurrent profile lock contention -> safely blocks with PROFILE_LOCKED
  7) Entire run executes unelevated (non-admin) with ZERO plaintext secrets in
     receipts or stdout.
"""
from __future__ import annotations

from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
from urllib.parse import parse_qs

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from scripts import vibe_browser_session as vbs  # noqa: E402

RECEIPT_PATH = REPO_ROOT / "var" / "vibe-browser-profiles" / "e2e-persistence-receipt.json"
PROFILE_NAME = "e2e-dashboard-persist"

NODE_LOGIN_AND_INTERACT = r"""
const path = require('node:path');
const { createRequire } = require('node:module');

async function main() {
  const cfg = JSON.parse(process.argv[1]);
  const req = createRequire(cfg.repoRoot + path.sep + 'package.json');
  let chromium;
  for (const mod of ['playwright', 'playwright-core', path.join(cfg.repoRoot, 'var', 'input-verify', 'node_modules', 'playwright-core')]) {
    try { ({ chromium } = req(mod)); break; } catch {}
  }
  if (!chromium) throw new Error('playwright_missing');
  let ctx;
  let usedChannel = null;
  for (const ch of ['chrome', 'msedge']) {
    try {
      ctx = await chromium.launchPersistentContext(cfg.profileDir, {
        channel: ch, headless: true, args: ['--disable-gpu'], serviceWorkers: 'block', timeout: 25000
      });
      usedChannel = ch;
      break;
    } catch {}
  }
  if (!ctx) throw new Error('browser_launch_failed');
  let consoleErrors = 0;
  let pageErrors = 0;
  try {
    const page = ctx.pages()[0] || await ctx.newPage();
    page.on('console', m => { if (m.type() === 'error') consoleErrors += 1; });
    page.on('pageerror', () => { pageErrors += 1; });
    await page.goto(cfg.baseUrl + '/dashboard', { waitUntil: 'domcontentloaded', timeout: 20000 });
    const redirectedPath = new URL(page.url()).pathname;
    await page.fill('#username', cfg.username);
    await page.fill('#password', cfg.password);
    await Promise.all([
      page.waitForURL('**/dashboard', { timeout: 15000 }),
      page.click('#loginBtn'),
    ]);
    await page.fill('#itemInput', 'vibe-verified-widget');
    await Promise.all([
      page.waitForResponse(r => r.url().includes('/api/items') && r.status() === 200, { timeout: 10000 }),
      page.click('#addItemBtn'),
    ]);
    await page.waitForFunction(() => document.body.innerText.includes('vibe-verified-widget'), null, { timeout: 10000 });
    const afterAddText = await page.evaluate(() => document.body.innerText);
    console.log(JSON.stringify({
      ok: true,
      channel: usedChannel,
      initialRedirectPath: redirectedPath,
      finalPath: new URL(page.url()).pathname,
      itemAddedVisible: afterAddText.includes('vibe-verified-widget'),
      consoleErrors,
      pageErrors,
    }));
  } finally {
    await ctx.close();
  }
}
main().catch(err => {
  console.log(JSON.stringify({ ok: false, errorClass: err && err.name || 'Error', reason: String(err && err.message || '').slice(0, 120) }));
  process.exit(1);
});
"""


def start_dev_dashboard_server():
    test_user = "synth-vibe-user"
    test_pass = "synth-" + secrets.token_hex(8)
    state = {
        "valid_token": None,
        "items": ["initial-dashboard-card"],
        "login_posts": 0,
        "dashboard_hits_authed": 0,
        "dashboard_hits_unauthed": 0,
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _is_authed(self) -> bool:
            raw = self.headers.get("Cookie", "")
            c = SimpleCookie()
            c.load(raw)
            morsel = c.get("vibe_sid")
            return bool(state["valid_token"] and morsel and morsel.value == state["valid_token"])

        def do_GET(self):
            if self.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if self.path == "/login":
                html = (
                    "<!doctype html><html><body><h1>Dev Dashboard Login</h1>"
                    "<form method='POST' action='/login'>"
                    "<input id='username' name='username'/>"
                    "<input id='password' name='password' type='password'/>"
                    "<button id='loginBtn' type='submit'>Sign In</button>"
                    "</form></body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(html)
                return
            if self.path == "/dashboard":
                if not self._is_authed():
                    state["dashboard_hits_unauthed"] += 1
                    self.send_response(302)
                    self.send_header("Location", "/login")
                    self.end_headers()
                    return
                state["dashboard_hits_authed"] += 1
                lis = "".join(f"<li>{item}</li>" for item in state["items"])
                html = (
                    "<!doctype html><html><body>"
                    "<h1>Vibe Dev Dashboard Authenticated</h1>"
                    f"<ul id='items'>{lis}</ul>"
                    "<input id='itemInput'/><button id='addItemBtn'>Add</button>"
                    "<script>"
                    "document.getElementById('addItemBtn').addEventListener('click', async () => {"
                    "  const v = document.getElementById('itemInput').value;"
                    "  const r = await fetch('/api/items', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({item:v}) });"
                    "  if (r.ok) { const li = document.createElement('li'); li.textContent = v; document.getElementById('items').appendChild(li); }"
                    "});"
                    "</script></body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(html)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            if self.path == "/login":
                state["login_posts"] += 1
                form = parse_qs(body)
                if form.get("username", [""])[0] == test_user and form.get("password", [""])[0] == test_pass:
                    token = "sid-" + secrets.token_hex(12)
                    state["valid_token"] = token
                    self.send_response(302)
                    self.send_header("Set-Cookie", f"vibe_sid={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=3600")
                    self.send_header("Location", "/dashboard")
                    self.end_headers()
                    return
                self.send_response(401)
                self.end_headers()
                return
            if self.path == "/api/items":
                if not self._is_authed():
                    self.send_response(401)
                    self.end_headers()
                    return
                data = json.loads(body or "{}")
                item = str(data.get("item") or "").strip()[:64]
                if item:
                    state["items"].append(item)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True, "count": len(state["items"])}).encode("utf-8"))
                return
            if self.path == "/api/expire":
                state["valid_token"] = None
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"expired":true}')
                return
            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, state, test_user, test_pass


def main() -> int:
    profile_dir = vbs.profile_path(PROFILE_NAME, create=False)
    if profile_dir.exists():
        shutil.rmtree(profile_dir, ignore_errors=True)
    server, state, test_user, test_pass = start_dev_dashboard_server()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    dashboard_url = base_url + "/dashboard"
    checks: dict[str, dict] = {}
    try:
        # 1. Unauthenticated first access -> REAUTH_REQUIRED
        step1 = vbs.verify_session(dashboard_url, profile=PROFILE_NAME)
        checks["1_initial_unauthenticated"] = {
            "pass": step1.get("status") == "OK" and step1.get("authState") == "REAUTH_REQUIRED",
            "authState": step1.get("authState"),
            "finalPath": step1.get("finalPath"),
        }

        # 2. Normal login + interactive form submission using persistent profile
        acq = vbs.acquire_profile(PROFILE_NAME, owner="e2e-login", purpose="initial-auth")
        assert acq["status"] == "ACQUIRED", f"profile lock failed: {acq}"
        try:
            node = shutil.which("node")
            proc = subprocess.run(
                [
                    node, "-e", NODE_LOGIN_AND_INTERACT,
                    json.dumps({
                        "repoRoot": str(REPO_ROOT),
                        "profileDir": str(profile_dir),
                        "baseUrl": base_url,
                        "username": test_user,
                        "password": test_pass,
                    }),
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            step2 = json.loads((proc.stdout or "{}").strip().splitlines()[-1])
        finally:
            vbs.release_profile(PROFILE_NAME, owner="e2e-login")
        checks["2_initial_login_and_dashboard_interaction"] = {
            "pass": bool(step2.get("ok") and step2.get("finalPath") == "/dashboard" and step2.get("itemAddedVisible") and step2.get("consoleErrors") == 0 and step2.get("pageErrors") == 0),
            "channel": step2.get("channel"),
            "itemAddedVisible": step2.get("itemAddedVisible"),
            "loginPosts": state["login_posts"],
        }

        # 3. Full browser restart (new browser process, same persistent profile) -> ZERO re-login
        login_before_restart = state["login_posts"]
        step3 = vbs.verify_session(dashboard_url, profile=PROFILE_NAME, expect_text="vibe-verified-widget")
        checks["3_browser_restart_session_reuse"] = {
            "pass": (
                step3.get("status") == "OK"
                and step3.get("authState") == "REUSE_VALID"
                and step3.get("expectedTextFound") is True
                and state["login_posts"] == login_before_restart
                and step3.get("consoleErrors") == 0
                and step3.get("pageErrors") == 0
            ),
            "authState": step3.get("authState"),
            "expectedTextFound": step3.get("expectedTextFound"),
            "additionalLoginPosts": state["login_posts"] - login_before_restart,
        }

        # 4. Two consecutive repeat sessions -> ZERO re-login / approvals
        repeat_ok = True
        repeat_states = []
        for idx in range(2):
            rep = vbs.verify_session(dashboard_url, profile=PROFILE_NAME, expect_text="Vibe Dev Dashboard Authenticated")
            repeat_states.append(rep.get("authState"))
            if rep.get("status") != "OK" or rep.get("authState") != "REUSE_VALID" or rep.get("expectedTextFound") is not True:
                repeat_ok = False
        checks["4_consecutive_repeat_access_no_relogin"] = {
            "pass": repeat_ok and state["login_posts"] == login_before_restart,
            "states": repeat_states,
            "additionalLoginPosts": state["login_posts"] - login_before_restart,
        }

        # 5. Server-side expiry -> accurately reports REAUTH_REQUIRED (no security bypass)
        state["valid_token"] = None
        step5 = vbs.verify_session(dashboard_url, profile=PROFILE_NAME)
        checks["5_session_expiry_detected_cleanly"] = {
            "pass": step5.get("status") == "OK" and step5.get("authState") == "REAUTH_REQUIRED" and step5.get("finalPath") == "/login",
            "authState": step5.get("authState"),
            "finalPath": step5.get("finalPath"),
        }

        # 6. Concurrent profile lock protection
        holder = subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(20)"])
        try:
            vbs.acquire_profile(PROFILE_NAME, owner="peer-agent", purpose="lock-test", pid=holder.pid)
            contended = vbs.verify_session(dashboard_url, profile=PROFILE_NAME)
            checks["6_concurrent_profile_lock_guard"] = {
                "pass": contended.get("status") == "PROFILE_LOCKED" and contended.get("authState") == "PROFILE_LOCKED",
                "status": contended.get("status"),
            }
        finally:
            holder.terminate()
            holder.wait(timeout=10)
            vbs.release_profile(PROFILE_NAME, pid=holder.pid)

        # 7. Non-admin execution + zero plaintext secrets in receipt
        non_admin = not vbs.is_admin()
        receipt = {
            "schema": "awx.vibe-browser-e2e-persistence.v1",
            "executedUtc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "profile": PROFILE_NAME,
            "nonAdmin": non_admin,
            "serverStats": {
                "loginPosts": state["login_posts"],
                "dashboardHitsAuthed": state["dashboard_hits_authed"],
                "dashboardHitsUnauthed": state["dashboard_hits_unauthed"],
            },
            "checks": checks,
        }
        serialized = json.dumps(receipt, ensure_ascii=False)
        secret_leak = (test_pass in serialized) or ("vibe_sid=" in serialized)
        checks["7_non_admin_and_zero_plaintext_secrets"] = {
            "pass": non_admin and not secret_leak,
            "nonAdmin": non_admin,
            "secretLeakDetected": secret_leak,
        }
        all_pass = all(c["pass"] for c in checks.values())
        receipt["verdict"] = "PASS" if all_pass else "FAIL"
        RECEIPT_PATH.parent.mkdir(parents=True, exist_ok=True)
        RECEIPT_PATH.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return 0 if all_pass else 1
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
