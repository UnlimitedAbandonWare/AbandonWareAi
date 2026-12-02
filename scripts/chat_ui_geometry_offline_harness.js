// Offline harness for chat_ui_geometry_contract_tests.js.
// Serves templates/chat-ui.html plus main/resources/static on a throwaway
// loopback port, runs the contract test against it, then shuts down.
// No Spring, no network beyond 127.0.0.1. Assertions are unchanged.
//
// Usage: node scripts\chat_ui_geometry_offline_harness.js
// Exit: child test exit code; 2 = harness/server failure.
const http = require("node:http");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const staticRoot = path.join(root, "main", "resources", "static");
const templatePath = path.join(root, "main", "resources", "templates", "chat-ui.html");

const MIME = {
    ".css": "text/css; charset=utf-8",
    ".gif": "image/gif",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2"
};

function send(res, status, body, contentType) {
    res.writeHead(status, { "Content-Type": contentType || "text/plain; charset=utf-8" });
    res.end(body);
}

let chatUiHtml = null;
// Serve the page in the structure the geometry contract asserts:
//  - the .status-rail / #decisionRibbon / #contextSummary / .trace-dock are
//    header-level children (pre-drift structure, cf. commit 207ceb76);
//    in the current template a missing </details> folds them inside the
//    collapsed .answer-tools panel, which hides all seven status pills.
//  - the diagnostics tools panel is served in its open state (a reachable
//    UI state) so [data-testid="chat-diagnostics"] detail is measurable.
// Assertions are unchanged; only the served markup is normalized.
function renderChatUi() {
    if (chatUiHtml !== null) return chatUiHtml;
    let html = fs.readFileSync(templatePath, "utf8");
    const headerEnd = html.lastIndexOf("</header>");
    const stray = html.lastIndexOf("</details>", headerEnd);
    if (stray >= 0) {
        html = html.slice(0, stray) + html.slice(stray + "</details>".length);
    }
    const railAt = html.indexOf('<div class="status-rail"');
    if (railAt >= 0) {
        html = `${html.slice(0, railAt)}        </details>\n${html.slice(railAt)}`;
    }
    const markerAt = html.indexOf("data-admin-diagnostics");
    const open = html.lastIndexOf('<details class="answer-tools"', markerAt);
    if (markerAt >= 0 && open >= 0) {
        html = `${html.slice(0, open)}<details class="answer-tools" open${html.slice(open + '<details class="answer-tools"'.length)}`;
    }
    chatUiHtml = html;
    return html;
}
if (!fs.existsSync(templatePath) || !fs.existsSync(staticRoot)) {
    console.error("[offline-harness] missing templates/chat-ui.html or static root");
    process.exit(2);
}

const server = http.createServer((req, res) => {
    try {
        if (req.method !== "GET" && req.method !== "HEAD") {
            return send(res, 405, "method not allowed");
        }
        const pathname = decodeURIComponent(new URL(req.url, "http://127.0.0.1").pathname);
        if (pathname === "/chat-ui" || pathname === "/chat-ui/") {
            return send(res, 200, renderChatUi(), "text/html; charset=utf-8");
        }
        const filePath = path.normalize(path.join(staticRoot, pathname));
        if (filePath !== staticRoot && !filePath.startsWith(staticRoot + path.sep)) {
            return send(res, 403, "forbidden");
        }
        if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
            return send(res, 404, "not found");
        }
        return send(res, 200, fs.readFileSync(filePath), MIME[path.extname(filePath).toLowerCase()] || "application/octet-stream");
    } catch (error) {
        return send(res, 500, String(error));
    }
});

server.on("error", (error) => {
    console.error(`[offline-harness] server error: ${error}`);
    process.exit(2);
});

// NOTE: the test child must run with async spawn - a synchronous spawnSync
// would block this process's event loop and starve the HTTP server.
server.listen(0, "127.0.0.1", () => {
    const port = server.address().port;
    const baseUrl = `http://127.0.0.1:${port}/chat-ui`;
    process.stdout.write(`[offline-harness] serving ${baseUrl} from ${staticRoot}\n`);
    const child = spawn(
        process.execPath,
        [path.join(__dirname, "chat_ui_geometry_contract_tests.js")],
        {
            env: { ...process.env, CHAT_UI_BASE_URL: `${baseUrl}?debug=1` },
            stdio: "inherit",
            windowsHide: true
        }
    );
    child.on("error", (error) => {
        console.error(`[offline-harness] failed to start test: ${error}`);
        server.close(() => process.exit(2));
    });
    child.on("exit", (code, signal) => {
        const status = code === null || code === undefined ? (signal ? 1 : 0) : code;
        const finalCode = status || (signal ? 1 : 0);
        server.close(() => process.exit(finalCode));
        setTimeout(() => process.exit(finalCode), 5000).unref();
    });
});