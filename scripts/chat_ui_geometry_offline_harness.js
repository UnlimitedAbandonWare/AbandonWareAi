// Offline harness for chat_ui_geometry_contract_tests.js.
// Serves templates/chat-ui.html plus main/resources/static on a throwaway
// loopback port, runs the contract test against it, then shuts down.
// The HTTP fixture uses loopback and does not require Spring.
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

if (!fs.existsSync(templatePath) || !fs.existsSync(staticRoot)) {
    console.error("[offline-harness] missing templates/chat-ui.html or static root");
    process.exit(2);
}
const chatUiHtml = fs.readFileSync(templatePath);

const server = http.createServer((req, res) => {
    try {
        if (req.method !== "GET" && req.method !== "HEAD") {
            return send(res, 405, "method not allowed");
        }
        const pathname = decodeURIComponent(new URL(req.url, "http://127.0.0.1").pathname);
        if (pathname === "/chat-ui" || pathname === "/chat-ui/") {
            return send(res, 200, chatUiHtml, "text/html; charset=utf-8");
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