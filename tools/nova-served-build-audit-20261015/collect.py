"""R9 bounded, read-only static asset audit; only the output directory is written."""
import hashlib
import importlib.util
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
PREFIX = "main/resources/static/assets/display/"
NAMES = ["app.js", "meta/receiver.js", "display-focus-controls.js",
         "display-focus-flow.js", "display-input-arbiter.js", "display-conversate.js",
         "display-snapshot.js", "display-lens.js", "index.html", "receiver.html"]
SOURCES = [PREFIX + name for name in NAMES]


def stamp():
    return datetime.now(timezone.utc).isoformat()


def identity(path):
    if not path.is_file():
        return {"status": "absent", "sha256": None}
    before = path.stat()
    data = path.read_bytes()
    after = path.stat()
    return {"status": "measured", "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data), "mtimeNs": after.st_mtime_ns,
            "stableRead": (before.st_mtime_ns, before.st_size) ==
                          (after.st_mtime_ns, after.st_size)}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    spec = importlib.util.spec_from_file_location("r9_receipt", ROOT / "scripts/runtime_source_receipt.py")
    receipt_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(receipt_module)
    paths = list(SOURCES)
    for name in NAMES:
        paths.extend(["build/resources/main/static/assets/display/" + name,
                      "build/desktop/resources/main/static/assets/display/" + name])
    before = {p: identity(ROOT / p) for p in paths}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    http = []

    def get(url, timeout):
        allowed = ["http://127.0.0.1:18180/assets/display/" + n for n in NAMES]
        if url not in allowed or len(http) >= 10:
            raise ValueError("static-request-not-allowlisted")
        row = {"path": url.removeprefix("http://127.0.0.1:18180"), "atUtc": stamp()}
        http.append(row)
        req = urllib.request.Request(url, method="GET", headers={
            "User-Agent": "demo1-r9-readonly/1", "Accept-Encoding": "identity"})
        try:
            with opener.open(req, timeout=min(timeout, 4)) as response:
                body = response.read(2 * 1024 * 1024 + 1)
                if len(body) > 2 * 1024 * 1024:
                    raise ValueError("asset-too-large")
                row.update(httpStatus=response.status,
                           contentType=response.headers.get_content_type(),
                           sha256=hashlib.sha256(body).hexdigest(), bytes=len(body))
                return response.status, body
        except urllib.error.HTTPError as exc:
            row.update(httpStatus=exc.code, errorType="HTTPError")
            return exc.code, b""
        except Exception as exc:
            row.update(httpStatus=None, errorType=type(exc).__name__)
            raise

    receipt = receipt_module.build_receipt(ROOT, SOURCES, 18180, http_get=get, timeout=4)
    after = {p: identity(ROOT / p) for p in paths}
    comparisons = []
    for row in receipt["files"]:
        source = row["source"]
        name = source.removeprefix(PREFIX)
        disk = ["build/resources/main/static/assets/display/" + name,
                "build/desktop/resources/main/static/assets/display/" + name]
        served = next(r for r in http if r["path"] == "/assets/display/" + name)
        stable = all(before[p] == after[p] and after[p].get("stableRead", True)
                     for p in [source] + disk)
        src_hash = after[source].get("sha256")
        served_hash = served.get("sha256")
        js_type = (name.endswith(".html") or served.get("contentType") in
                   ("text/javascript", "application/javascript", "application/x-javascript"))
        if not stable:
            verdict = "INVALIDATED_SOURCE_OR_BUILD_CHANGED"
        elif served.get("httpStatus") != 200 or not served_hash:
            verdict = "UNKNOWN_SERVED_UNAVAILABLE"
        elif not js_type:
            verdict = "UNKNOWN_CONTENT_TYPE"
        elif src_hash and src_hash == served_hash:
            verdict = "SERVED_SOURCE_MATCH"
        else:
            verdict = "SOURCE_NOT_SERVED"
        comparisons.append({"source": source, "verdict": verdict, "stable": stable,
                            "sourceSha256": src_hash, "servedSha256": served_hash,
                            "built": [{"path": p, **after[p],
                                       "matchesSource": bool(src_hash and src_hash == after[p].get("sha256")),
                                       "matchesServed": bool(served_hash and served_hash == after[p].get("sha256"))}
                                      for p in disk]})
    result = {"schema": "demo1.display-r9.v1", "checkedAtUtc": stamp(),
              "receipt": receipt, "http": http, "comparisons": comparisons,
              "before": before, "after": after,
              "limits": {"realDevice": "NOT_RUN", "performanceMs": None,
                         "runtimeStart": 0, "runtimeRestart": 0, "paidApi": 0,
                         "modelApi": 0, "generation": 0, "guestEnabled": False},
              "notes": ["Exact static bytes only; no primary chat or physical-device verdict.",
                        "Canonical receipt verdict and split-build observations are separate.",
                        "No redirects, proxies, credential files, response bodies or cookies persisted."]}
    output = OUT / "comparison.json"
    if output.exists():
        raise FileExistsError("append-only-output-already-exists")
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for row in comparisons:
        print(row["verdict"], row["source"])
    print("receiptRunId=" + receipt["runId"])
    print("httpGet=" + str(len(http)))
    print("comparison=" + str(output.relative_to(ROOT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
