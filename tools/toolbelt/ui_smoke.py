"""Fresh-context loopback UI probes. Persist metadata only, never auth/trace."""
import argparse
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE / "chat_bench"))
from bench import validate_target


def body_summary(text):
    codes, ids = set(), set()
    content_chars = 0
    for raw in text.splitlines() or [text]:
        raw = raw.removeprefix("data:").strip()
        try:
            item = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        def inspect(obj):
            nonlocal content_chars
            if isinstance(obj, dict):
                for key, value in obj.items():
                    if key in ("reasonCode", "errorCode", "failureClass", "code") and isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,100}", value):
                        codes.add(value)
                    if key in ("content", "error") and value in ("backend_unavailable", "model_unavailable", "message_failed", "HOLD"):
                        codes.add(value)
                    if key in ("requestId", "traceId", "runId") and isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,120}", value):
                        ids.add(value)
                    if key in ("content", "delta", "text") and isinstance(value, str):
                        content_chars += len(value)
                    if isinstance(value, (dict, list)):
                        inspect(value)
            elif isinstance(obj, list):
                for entry in obj:
                    inspect(entry)
        inspect(item)
    return {"reasonCodes": sorted(codes), "requestIds": sorted(ids), "contentChars": content_chars}


STREAM_PROBE = r"""(() => {
  window.__tbStreams = [];
  const fetchOriginal = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const response = await fetchOriginal(...args);
    if (new URL(response.url, location.href).pathname !== '/api/chat/stream') return response;
    const clockStart = performance.now();
    const item = {requestId: response.headers.get('x-request-id'), httpStatus: response.status,
      reasonCodes: [], requestIds: [], contentChars: 0, finished: false, phases: []};
    window.__tbStreams.push(item);
    const inspect = value => {
      if (!value || typeof value !== 'object') return;
      for (const [key, entry] of Object.entries(value)) {
        if (['reasonCode', 'errorCode', 'failureClass', 'code'].includes(key) &&
            typeof entry === 'string' && /^[\w.:-]{1,100}$/.test(entry)) {
          if (!item.reasonCodes.includes(entry)) item.reasonCodes.push(entry);
          if (['started','web_search_running','waiting_for_default_model','answer_generation_started','ok','finalizing'].includes(entry) &&
              !item.phases.some(p=>p.stage===entry)) item.phases.push({stage:entry, atMs:performance.now()-clockStart});
        }
        if (['content', 'error'].includes(key) &&
            ['backend_unavailable', 'model_unavailable', 'message_failed', 'HOLD'].includes(entry)) {
          if (!item.reasonCodes.includes(entry)) item.reasonCodes.push(entry);
        }
        if (['requestId', 'traceId', 'runId'].includes(key) && typeof entry === 'string' &&
            /^[\w.:-]{1,120}$/.test(entry) && !item.requestIds.includes(entry)) item.requestIds.push(entry);
        if (['content', 'delta', 'text'].includes(key) && typeof entry === 'string') item.contentChars += entry.length;
        if (entry && typeof entry === 'object') inspect(entry);
      }
    };
    (async () => {
      const reader = response.clone().body.getReader();
      const decoder = new TextDecoder(); let pending = '';
      try {
        for (;;) {
          const chunk = await reader.read(); if (chunk.done) break;
          pending += decoder.decode(chunk.value, {stream: true});
          const lines = pending.split('\n'); pending = lines.pop();
          for (const line of lines) {
            if (!line.startsWith('data:')) continue;
            try { inspect(JSON.parse(line.slice(5).trim())); } catch {}
          }
          // Keep only an incomplete SSE line in memory, with a hard ceiling.
          if (pending.length > 262144) pending = '';
        }
        item.finished = true;
      } catch { item.readCancelled = true; }
      finally { reader.releaseLock(); }
    })();
    return response;
  };
})();"""


def phase_intervals(phases):
    return [{"stage": a["stage"] + "-to-" + b["stage"],
             "elapsedMs": round(max(0, b["atMs"] - a["atMs"]), 2)}
            for a, b in zip(phases, phases[1:])]


def logout_observed(events):
    return any(e.get("path") == "/logout" and e.get("method") == "POST" and
               e.get("httpStatus") in (200,204,302,303) for e in events)


def chat_case(browser, base, prompt, index, timeout, artifacts):
    context = browser.new_context(service_workers="block")
    context.add_init_script(STREAM_PROBE)
    started = time.perf_counter()
    responses, finished, failed = [], set(), []
    page = context.new_page()
    page.on("response", lambda r: responses.append(r) if urlsplit(r.url).path.startswith("/api/chat/") else None)
    page.on("requestfinished", lambda r: finished.add(r))
    page.on("requestfailed", lambda r: failed.append({"path": urlsplit(r.url).path, "failed": True}))
    row = {"case": index, "freshContext": True, "firstBodyMs": None, "status": "NOT_RUN"}
    try:
        navigation = page.goto(base + "/chat", wait_until="domcontentloaded", timeout=15000)
        row["pageHttpStatus"] = navigation.status if navigation else None
        page.locator("#messageInput").fill(prompt)
        page.locator("#sendBtn").click(timeout=15000)
        sent = time.perf_counter()
        deadline = sent + timeout
        while time.perf_counter() < deadline:
            texts = page.locator(".message.assistant:not([data-pending-placeholder]):not([data-state='pending'])").evaluate_all(
                "nodes => nodes.map(n => {const c=n.cloneNode(true); c.querySelectorAll('.message-debug-fx, [data-wait-progress]').forEach(x=>x.remove()); return c.textContent;})")
            body = "\n".join(texts).strip()
            if body and row["firstBodyMs"] is None:
                row["firstBodyMs"] = round((time.perf_counter() - sent) * 1000, 2)
            if body and page.locator("#messageInput").is_enabled():
                break
            page.wait_for_timeout(100)
        row.update(status="OBSERVED" if row["firstBodyMs"] is not None else "FAIL",
                   bodyPresent=bool(body), holdObserved=bool(re.search(r"\bHOLD\b|응답.*보류", body, re.I)),
                   backendUnavailableObserved="backend_unavailable" in body,
                   completed=page.locator("#messageInput").is_enabled(), networkFailures=failed)
        network = []
        for response in responses:
            path = urlsplit(response.url).path
            if any(part in path for part in ("heartbeat", "/state", "/models")):
                continue
            request_id = response.header_value("x-request-id")
            detail = {"path": path, "httpStatus": response.status, "requestId": request_id,
                      "reasonCodes": [], "requestIds": [], "bodyObserved": False}
            if response.request in finished:
                detail.update(body_summary(response.text()), bodyObserved=True)
            network.append(detail)
        row["http"] = network
        row["streamMetadata"] = page.evaluate("window.__tbStreams || []")
        for stream in row["streamMetadata"]:
            stream["phaseIntervals"] = phase_intervals(stream["phases"])
        reasons = {code for stream in row["streamMetadata"] for code in stream["reasonCodes"]}
        row["backendUnavailableObserved"] |= "backend_unavailable" in reasons
        row["serverReasonObserved"] = bool(reasons)
        row["status"] = "FAIL" if row["backendUnavailableObserved"] or not row["completed"] or not row["bodyPresent"] else "OBSERVED"
        if artifacts:
            screenshot = artifacts / f"chat-{index}.png"
            page.screenshot(path=str(screenshot), full_page=False)
            row["screenshot"] = str(screenshot.resolve())
    except Exception as error:
        row.update(status="FAIL", failureClass=type(error).__name__)
    finally:
        row["elapsedMs"] = round((time.perf_counter() - started) * 1000, 2)
        context.close()
    return row


def auth_cases(browser, base, admin_path):
    rows = []
    context = browser.new_context(service_workers="block")
    page = context.new_page()
    http_events = []
    page.on("response", lambda r: http_events.append({"path": urlsplit(r.url).path,
        "method": r.request.method, "httpStatus": r.status, "requestId": r.header_value("x-request-id")})
        if urlsplit(r.url).path in (admin_path, "/login", "/logout") else None)
    try:
        response = page.goto(base + admin_path, wait_until="domcontentloaded", timeout=15000)
        rows.append({"case": "anonymous-admin", "httpStatus": response.status,
                     "landedPath": urlsplit(page.url).path, "freshContext": True})
        page.goto(base + "/login", wait_until="domcontentloaded", timeout=15000)
        page.locator("#username").fill("toolbelt-invalid-account")
        page.locator("#password").fill("toolbelt-synthetic-invalid")
        page.locator('button[type="submit"]').click()
        page.wait_for_load_state("domcontentloaded")
        rows.append({"case": "invalid-login", "errorRedirect": "error" in urlsplit(page.url).query,
                     "landedPath": urlsplit(page.url).path})
        response = page.goto(base + admin_path, wait_until="domcontentloaded")
        rows.append({"case": "invalid-account-admin", "httpStatus": response.status,
                     "landedPath": urlsplit(page.url).path,
                     "protectionObserved": response.status in (401,403) or urlsplit(page.url).path == "/login"})
        # Custom login pages need an explicit POST logout; GET may legitimately 404.
        # Transfer only the page's CSRF hidden field within the browser, never to output.
        page.goto(base + "/login", wait_until="domcontentloaded")
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.evaluate("""() => {const form=document.createElement('form'); form.method='POST';
              form.action='/logout'; const csrf=document.querySelector('input[name="_csrf"]');
              if(csrf) form.appendChild(csrf.cloneNode(true)); document.body.appendChild(form); form.submit();}""")
        rows.append({"case": "logout", "executed": logout_observed(http_events),
                     "status": "OBSERVED" if logout_observed(http_events) else "FAIL"})
        response = page.goto(base + admin_path, wait_until="domcontentloaded")
        rows.append({"case": "post-logout-admin", "httpStatus": response.status,
                     "landedPath": urlsplit(page.url).path,
                     "protectionObserved": response.status in (401,403) or urlsplit(page.url).path == "/login"})
        rows.append({"case": "auth-http-correlation", "http": http_events})
        rows.append({"case": "valid-admin-login", "status": "NOT_RUN", "reasonCode": "credentials-not-supplied"})
    except Exception as error:
        rows.append({"case": "auth-probe", "status": "FAIL", "failureClass": type(error).__name__})
    finally:
        context.close()
    return rows


def assess_auth(rows, deferred):
    if any(r.get("case")=="auth-probe" and r.get("status")=="FAIL" for r in rows):
        return "FAIL"
    if deferred and rows:
        return "DEFERRED_SECURITY"
    if any(r.get("protectionObserved") is False or r.get("status")=="FAIL" for r in rows):
        return "FAIL"
    return "PARTIAL" if any(r.get("status")=="NOT_RUN" for r in rows) else "OBSERVED"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:18180")
    ap.add_argument("--timeout", type=int, default=90)
    ap.add_argument("--send", action="store_true", help="Explicitly authorize three model-triggering UI sends")
    ap.add_argument("--cases", nargs="+", type=int, choices=(1,2,3), default=(1,2,3))
    ap.add_argument("--auth", action="store_true")
    ap.add_argument("--defer-security", action="store_true", help="Record auth HTTP only; do not judge PROTO_OPEN access as a tool failure")
    ap.add_argument("--admin-path", default="/admin/pipeline-status")
    ap.add_argument("--screenshots", action="store_true")
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    validate_target(args.base, 1, 3)
    if not 1 <= args.timeout <= 180 or not args.admin_path.startswith("/admin/") or "?" in args.admin_path:
        ap.error("bounded timeout and admin path required")
    if (ROOT / "var/live-test/active.json").exists():
        print(json.dumps({"status": "NOT_RUN", "reasonCode": "live-test-marker-present"}))
        return 3
    from playwright.sync_api import sync_playwright
    artifacts = HERE / "artifacts"
    artifacts.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            cases = [chat_case(browser, args.base, prompt, i, args.timeout,
                               artifacts if args.screenshots else None)
                     for i, prompt in enumerate(("안녕?", "1 더하기 1은 무엇인가요?", "자바에서 리스트와 배열의 차이를 설명해 주세요."), 1)
                     if i in args.cases] if args.send else []
            auth = auth_cases(browser, args.base, args.admin_path) if args.auth else []
        finally:
            browser.close()
    auth_status=assess_auth(auth,args.defer_security)
    if args.defer_security:
        auth=[{key:value for key,value in row.items() if key in ("case","httpStatus","landedPath","http","failureClass")}
              | {"status":"FAIL" if row.get("case")=="auth-probe" and row.get("status")=="FAIL" else "DEFERRED_SECURITY"}
              for row in auth]
    failed = any(r["status"] == "FAIL" for r in cases) or auth_status=="FAIL"
    status="FAIL" if failed else "PARTIAL" if auth_status=="PARTIAL" else "DEFERRED_SECURITY" if auth_status=="DEFERRED_SECURITY" and not cases else "OBSERVED"
    result = {"status":status, "securityDisposition":auth_status, "surface": "/chat", "cases": cases, "auth": auth,
              "authStateSaved": False, "traceSaved": False, "modelTriggeringSends": len(cases),
              "phaseMetricMeaning": "Intervals between first client observations of SSE codes; not exclusive server stage durations"}
    if args.output:
        if args.output.resolve().parent != artifacts.resolve():
            ap.error("output must stay in ignored tools/toolbelt/artifacts")
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    return 1 if failed else 3 if result["status"] == "PARTIAL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
