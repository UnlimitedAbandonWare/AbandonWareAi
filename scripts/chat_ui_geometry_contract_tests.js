const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const baseUrl = process.env.CHAT_UI_BASE_URL || "http://127.0.0.1:18183/chat-ui";
const session = `chat-ui-geometry-${process.pid}`;
const artifactRoot = path.resolve("output", "playwright");
const localPlaywrightCli = process.env.CHAT_UI_PLAYWRIGHT_CLI || findCachedPlaywrightCli();
const npxCli = path.join(
    process.env.ProgramFiles || "C:\\Program Files",
    "nodejs",
    "node_modules",
    "npm",
    "bin",
    "npx-cli.js"
);
if (!localPlaywrightCli && !fs.existsSync(npxCli)) {
    throw new Error("Node.js npx-cli.js is required for the Playwright geometry contract");
}
fs.mkdirSync(artifactRoot, { recursive: true });

function findCachedPlaywrightCli() {
    // Launch the JS entry point directly so long eval arguments never reach cmd.exe.
    for (const appData of [process.env.LOCALAPPDATA, process.env.APPDATA]) {
        if (!appData) continue;
        const cacheRoot = path.join(appData, "npm-cache", "_npx");
        if (!fs.existsSync(cacheRoot)) continue;

        let newestEntry;
        let newestMtime = -Infinity;
        for (const directory of fs.readdirSync(cacheRoot, { withFileTypes: true })) {
            if (!directory.isDirectory()) continue;
            const entry = path.join(cacheRoot, directory.name, "node_modules", "@playwright", "cli", "playwright-cli.js");
            const metadata = fs.statSync(entry, { throwIfNoEntry: false });
            if (metadata?.isFile() && metadata.mtimeMs > newestMtime) {
                newestEntry = entry;
                newestMtime = metadata.mtimeMs;
            }
        }
        if (newestEntry) return newestEntry;
    }
}

function cli(...args) {
    const launcher = localPlaywrightCli
        ? [path.resolve(localPlaywrightCli)]
        : [npxCli, "--yes", "--package=@playwright/cli@latest", "playwright-cli"];
    const result = spawnSync(
        process.execPath,
        [...launcher, "--session", session, ...args],
        { cwd: artifactRoot, encoding: "utf8", windowsHide: true }
    );
    const output = `${result.stdout || ""}${result.stderr || ""}`;
    if (result.status !== 0) {
        throw new Error(`playwright-cli failed (${result.status}): ${result.error || output.trim()}`);
    }
    return output;
}

function parseEval(output) {
    const match = output.match(/### Result\r?\n("(?:\\.|[^"\\])*")/);
    if (!match) {
        throw new Error(`missing Playwright evaluation result: ${output.trim()}`);
    }
    return JSON.parse(JSON.parse(match[1]));
}

function measureInBrowser(measure, ...args) {
    const argumentsJson = JSON.stringify(args);
    return parseEval(cli("eval", `async () => JSON.stringify(await (${measure})(...${argumentsJson}))`));
}

function assertGeometry(measurement) {
    const failures = [];
    if (measurement.composerBottom > measurement.wrapperBottom + 1) {
        failures.push("composer escapes wrapper");
    }
    if (measurement.inputBottom > measurement.viewportHeight + 1) {
        failures.push("input is below viewport");
    }
    if (measurement.documentScrollWidth > measurement.viewportWidth + 1) {
        failures.push("document overflows horizontally");
    }
    if (measurement.ragIntroRect && (measurement.ragIntroRect.left < -1 || measurement.ragIntroRect.right > measurement.viewportWidth + 1)) {
        failures.push("[data-rag-intro] clips outside the viewport");
    }
    if (!measurement.inputHitTestable) {
        failures.push("input center is not hit-testable");
    }
    if (measurement.chatWindowOverflowY !== "auto") {
        failures.push("chat window is not the single vertical scroll owner");
    }
    if (measurement.wrapperScrollHeight > measurement.wrapperClientHeight + 1) {
        failures.push("chat chrome overflows the fixed wrapper");
    }
    if (measurement.viewportWidth <= 760) {
        if (measurement.topBarRect.height > 100) {
            failures.push(`mobile utility bar is too tall (${measurement.topBarRect.height.toFixed(1)}px)`);
        }
        if (measurement.viewportHeight >= 600 && measurement.chatWindowRect.height < 176) {
            failures.push(`mobile transcript is too shallow (${measurement.chatWindowRect.height.toFixed(1)}px)`);
        }
        for (const item of measurement.topBarItems) {
            if (item.clipped) failures.push(`${item.name} clips inside the mobile utility bar`);
            if (
                item.rect.left < measurement.topBarRect.left - 1 ||
                item.rect.right > measurement.topBarRect.right + 1 ||
                item.rect.top < measurement.topBarRect.top - 1 ||
                item.rect.bottom > measurement.topBarRect.bottom + 1
            ) {
                failures.push(`${item.name} escapes the mobile utility bar`);
            }
        }
        for (const control of measurement.topBarInteractive) {
            if (control.height < 43.5) failures.push(`${control.name} is below the 44px touch target`);
        }
        if (measurement.topBarItemOverlap) {
            failures.push("mobile utility bar items overlap");
        }
        const navRect = measurement.topBarItems.find((item) => item.name === "navigation")?.rect;
        const minMenuTop = (navRect ? navRect.bottom : measurement.topBarRect.bottom) - 3;
        if (
            !measurement.adminMenuRect ||
            measurement.adminMenuRect.top < minMenuTop ||
            measurement.adminMenuRect.left < -1 ||
            measurement.adminMenuRect.right > measurement.viewportWidth + 1
        ) {
            failures.push("mobile Admin tools menu is not anchored below the navigation control");
        }
    }
    if (failures.length > 0) {
        throw new Error(`${measurement.viewportWidth}x${measurement.viewportHeight}: ${failures.join(", ")}`);
    }
}

function assertInspectorGeometry(measurement) {
    const { viewportWidth, viewportHeight, statusRail, decision, stages } = measurement;
    const failures = [];
    const visibleInDrawer = ({ rect, scrollport }) => rect.width > 0 && rect.height > 0 &&
        rect.left >= scrollport.left - 1 && rect.right <= scrollport.right + 1 &&
        rect.top >= scrollport.top - 1 && rect.bottom <= scrollport.bottom + 1;
    if (!measurement.inspectorModal || !measurement.answerToolsOpen || !measurement.exportOpen) {
        failures.push("Inspector and both answer-tools disclosures must open through their controls");
    }
    if (!visibleInDrawer(statusRail)) failures.push("status rail escapes the visible Inspector");
    if (measurement.visiblePills !== 7) failures.push("status rail does not expose seven visible pills");
    if (!visibleInDrawer(decision)) failures.push("Decision ribbon escapes the visible Inspector");
    if (stages.length !== 6) failures.push("Decision ribbon does not expose six stages");
    for (const stage of stages) {
        if (!stage.text) failures.push(`${stage.name} has no readable text`);
        if (!visibleInDrawer(stage)) failures.push(`${stage.name} escapes the visible Inspector`);
        if (stage.clipped) failures.push(`${stage.name} text is clipped`);
    }
    if (viewportWidth <= 760) {
        if (statusRail.rect.height > 252) failures.push("mobile status rail exceeds 252px");
        if (decision.rect.height > 112) failures.push("mobile Decision ribbon exceeds 112px");
    }
    if (failures.length) {
        throw new Error(`${viewportWidth}x${viewportHeight} Inspector: ${failures.join(", ")}`);
    }
}

function assertOpenDiagnosticsGeometry(measurement) {
    const failures = [];
    const shortViewportReflow = measurement.viewportWidth <= 760 && measurement.viewportHeight <= 880;
    if (!shortViewportReflow && Math.abs(measurement.wrapperClientHeight - measurement.closedWrapperClientHeight) > 1) {
        failures.push("opening Diagnostics changes the fixed wrapper height");
    }
    if (measurement.composerBottom > measurement.wrapperBottom + 1) {
        failures.push("composer escapes wrapper while Diagnostics is open");
    }
    if (measurement.inputBottom > measurement.viewportHeight + 1) {
        failures.push("input is below viewport while Diagnostics is open");
    }
    if (measurement.wrapperScrollHeight > measurement.wrapperClientHeight + 1) {
        failures.push("open Diagnostics overflows the fixed wrapper");
    }
    if (!measurement.inputHitTestableAfterClose) {
        failures.push("input center is not hit-testable after closing the Inspector");
    }
    if (measurement.diagnosticsOverflowY !== "auto" || measurement.diagnosticsHeight <= 0) {
        failures.push("Diagnostics detail is not a usable internal scroll owner");
    }
    if (
        measurement.diagnosticsTop < measurement.disclosureTop - 1 ||
        measurement.diagnosticsBottom > measurement.disclosureBottom + 1
    ) {
        failures.push("Diagnostics detail is clipped by its disclosure");
    }
    if (measurement.diagnosticsVisibleHeight < Math.min(32, measurement.diagnosticsHeight)) {
        failures.push("Diagnostics detail has no usable visible scroll area");
    }
    if (!measurement.diagnosticsOpen) {
        failures.push("Diagnostics did not remain open for geometry measurement");
    }
    if (failures.length > 0) {
        throw new Error(`${measurement.viewportWidth}x${measurement.viewportHeight} open Diagnostics: ${failures.join(", ")}`);
    }
}

function assertStoppedTerminalGeometry(measurement) {
    const failures = [];
    if (measurement.composerBottom > measurement.wrapperBottom + 1) {
        failures.push("composer escapes wrapper");
    }
    if (measurement.wrapperScrollHeight > measurement.wrapperClientHeight + 1) {
        failures.push("chat chrome overflows the fixed wrapper");
    }
    if (!measurement.inputHitTestable) {
        failures.push("input center is not hit-testable");
    }
    if (measurement.diagnosticsSummary !== "Response stopped · user cancelled") {
        failures.push("stopped primary diagnostic is not visible");
    }
    if (!measurement.diagnosticsSummaryHitTestable) {
        failures.push("stopped primary diagnostic is not reachable inside the Inspector");
    }
    if (failures.length > 0) {
        throw new Error(`390x700 stopped-terminal: ${failures.join(", ")}`);
    }
}

function assertZoomEquivalentGeometry(measurement) {
    try {
        assertGeometry(measurement);
    } catch (error) {
        throw new Error(`200%-zoom-equivalent ${error.message}`);
    }
}

function assertSelectionEntropyGeometry(measurement) {
    const failures = [];
    if (!measurement?.cardRect) failures.push("Selection replay card is not measurable");
    if (measurement.rowPairCount !== 12 || measurement.visibleRowCount !== 24) {
        failures.push("Selection replay does not preserve all 12 visible definition rows");
    }
    if (measurement.ariaLabel !== "Selection replay: Not requested" || measurement.ariaHidden !== null) {
        failures.push("Selection replay accessible naming changed");
    }
    if (measurement.cardRect?.height > 320) {
        failures.push(`Selection replay card is too tall (${measurement.cardRect.height.toFixed(1)}px)`);
    }
    if (measurement.cardRect?.width < measurement.transcriptRect.width * 0.75) {
        failures.push("Selection replay card does not use the available transcript width");
    }
    if (
        measurement.cardRect?.left < measurement.transcriptRect.left - 1 ||
        measurement.cardRect?.right > measurement.transcriptRect.right + 1 ||
        measurement.documentScrollWidth > measurement.viewportWidth + 1
    ) {
        failures.push("Selection replay card overflows the conversation surface");
    }
    if (measurement.clippedRowCount > 0) failures.push("Selection replay row text is clipped");
    if (["auto", "scroll"].includes(measurement.cardOverflowY) || ["auto", "scroll"].includes(measurement.listOverflowY)) {
        failures.push("Selection replay introduces a nested vertical scroll owner");
    }
    if (failures.length > 0) {
        throw new Error(`390x700 selection-replay: ${failures.join(", ")}`);
    }
}

function assertCubeGeometry(measurement) {
    const { scenario, viewportWidth, viewportHeight, cubeRect, stageRect, svgRect } = measurement;
    const failures = [];
    const fitsHorizontally = (rect, container) => rect &&
        rect.left >= container.left - 1 && rect.right <= container.right + 1;
    const viewport = { left: 0, right: viewportWidth };
    if (measurement.documentScrollWidth > viewportWidth) failures.push("document overflows horizontally");
    if (!measurement.inputHitTestable) failures.push("message input center is not hit-testable");
    if (!cubeRect || cubeRect.width <= 180) failures.push("cube container must be wider than 180px");
    if (!svgRect || Math.min(svgRect.width, svgRect.height) <= 22) {
        failures.push("cube SVG is missing or crushed to 22px or less");
    }
    if (!stageRect || !fitsHorizontally(stageRect, viewport) ||
        !fitsHorizontally(cubeRect, stageRect) || !cubeRect || !fitsHorizontally(svgRect, cubeRect)) {
        failures.push("cube stage clips horizontally");
    }
    if (scenario === "U01 wait cube") {
        if (measurement.blockCount === 0) failures.push("Transformer Block stage was not rendered");
        if (!measurement.stopHitTestable) failures.push("progress Stop center is not hit-testable");
    } else {
        if (!measurement.mapOpen) failures.push("mechanism map disclosure is closed");
        if (measurement.nodeCount !== 7) failures.push(`expected seven mechanism nodes, got ${measurement.nodeCount}`);
    }
    for (const { name, rect, enabled } of measurement.targets) {
        if (!enabled || !rect || Math.min(rect.width, rect.height) < 44) {
            failures.push(`${name} must be an enabled 44×44px touch target`);
        }
        if (!fitsHorizontally(rect, viewport)) failures.push(`${name} clips horizontally`);
    }
    if (failures.length) {
        throw new Error(`${viewportWidth}x${viewportHeight} ${scenario}: ${failures.join(", ")}`);
    }
}

async function measureViewport(includeDiagnostics) {
    const rect = (node) => node.getBoundingClientRect().toJSON();
    const hitsCenter = (node) => {
        const { left, top, width, height } = rect(node);
        return width > 0 && height > 0 &&
            node.contains(document.elementFromPoint(left + width / 2, top + height / 2));
    };
    const clipped = (node) => node.scrollWidth > node.clientWidth + 1 || node.scrollHeight > node.clientHeight + 1;
    const overlaps = (a, b) => Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) *
        Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)) > 1;
    const wrapper = document.querySelector(".chat-area-wrapper");
    const composer = document.querySelector(".composer");
    const input = document.querySelector("#messageInput");
    const transcript = document.querySelector("#chatWindow");
    const topBar = document.querySelector(".top-utility-bar");
    const topBarItems = [
        ["brand", ".brand-mark"], ["navigation", ".app-menu-bar"], ["model", "[data-current-model]"]
    ].map(([name, selector]) => {
        const node = document.querySelector(selector);
        return { name, rect: rect(node), clipped: clipped(node) };
    });
    const adminTools = document.querySelector(".admin-tools");
    adminTools.querySelector("summary").click();
    const adminMenuRect = rect(document.querySelector(".admin-tools-menu"));
    adminTools.querySelector("summary").click();

    const dimensions = { viewportWidth: innerWidth, viewportHeight: innerHeight };
    const chrome = {
        ...dimensions,
        documentScrollWidth: document.documentElement.scrollWidth,
        ragIntroRect: rect(document.querySelector("[data-rag-intro]")),
        wrapperBottom: rect(wrapper).bottom,
        wrapperScrollHeight: wrapper.scrollHeight,
        wrapperClientHeight: wrapper.clientHeight,
        composerBottom: rect(composer).bottom,
        inputBottom: rect(input).bottom,
        inputHitTestable: hitsCenter(input),
        chatWindowOverflowY: getComputedStyle(transcript).overflowY,
        chatWindowRect: rect(transcript),
        topBarRect: rect(topBar),
        topBarItems,
        topBarInteractive: Array.from(topBar.querySelectorAll("a, summary"))
            .filter((node) => rect(node).height > 0)
            .map((node) => ({
                name: (node.textContent || node.getAttribute("aria-label") || node.tagName).trim(),
                height: rect(node).height
            })),
        topBarItemOverlap: topBarItems.some((item, index) =>
            topBarItems.slice(index + 1).some((other) => overlaps(item.rect, other.rect))),
        adminMenuRect
    };

    const trigger = document.querySelector("#inspectorTrigger");
    trigger.closest(".workspace-menu").querySelector("summary").click();
    trigger.click();
    const drawer = document.querySelector("#chatInspector");
    if (!drawer.matches(":modal")) throw new Error("Inspector trigger did not open a modal dialog");
    await Promise.all(drawer.getAnimations().map((animation) => animation.finished));
    const drawerBody = drawer.querySelector(".inspector-body");
    const answerTools = drawer.querySelector(".answer-tools:not([data-conversation-export])");
    const exportTools = drawer.querySelector(".answer-tools[data-conversation-export]");
    const openDisclosure = (details) => {
        if (!details.open) details.querySelector(":scope > summary").click();
    };
    openDisclosure(answerTools);
    openDisclosure(exportTools);

    const scrollport = () => {
        const bounds = rect(drawerBody);
        return {
            left: bounds.left + drawerBody.clientLeft,
            right: bounds.left + drawerBody.clientLeft + drawerBody.clientWidth,
            top: Math.max(0, bounds.top),
            bottom: Math.min(innerHeight, bounds.bottom)
        };
    };
    const rail = drawer.querySelector(".status-rail");
    const ribbon = drawer.querySelector("#decisionRibbon");
    rail.scrollIntoView({ block: "nearest", inline: "nearest" });
    const railBounds = { rect: rect(rail), scrollport: scrollport() };
    const visiblePills = Array.from(rail.querySelectorAll(".status-pill"))
        .filter((node) => rect(node).width > 0 && rect(node).height > 0).length;
    ribbon.scrollIntoView({ block: "nearest", inline: "nearest" });
    const ribbonScrollport = scrollport();
    const inspector = {
        ...dimensions,
        inspectorModal: drawer.matches(":modal"),
        answerToolsOpen: answerTools.open,
        exportOpen: exportTools.open,
        statusRail: railBounds,
        visiblePills,
        decision: { rect: rect(ribbon), scrollport: ribbonScrollport },
        stages: Array.from(ribbon.querySelectorAll("[data-decision-stage]")).map((node) => ({
            name: node.dataset.decisionStage,
            text: node.textContent.trim(),
            clipped: clipped(node),
            rect: rect(node),
            scrollport: ribbonScrollport
        }))
    };

    const disclosure = answerTools.querySelector('[data-testid="chat-diagnostics"]');
    const summary = disclosure.querySelector(":scope > summary");
    let diagnostics;
    if (includeDiagnostics) {
        openDisclosure(disclosure);
        const detail = disclosure.querySelector(".diagnostics-stack");
        detail.scrollIntoView({ block: "nearest", inline: "nearest" });
        const detailRect = rect(detail);
        const disclosureRect = rect(disclosure);
        const visible = scrollport();
        diagnostics = {
            ...dimensions,
            closedWrapperClientHeight: chrome.wrapperClientHeight,
            wrapperBottom: rect(wrapper).bottom,
            wrapperScrollHeight: wrapper.scrollHeight,
            wrapperClientHeight: wrapper.clientHeight,
            composerBottom: rect(composer).bottom,
            inputBottom: rect(input).bottom,
            diagnosticsOpen: disclosure.open,
            diagnosticsHeight: detailRect.height,
            diagnosticsTop: detailRect.top,
            diagnosticsBottom: detailRect.bottom,
            diagnosticsVisibleHeight: Math.max(0,
                Math.min(detailRect.bottom, disclosureRect.bottom, visible.bottom) -
                Math.max(detailRect.top, disclosureRect.top, visible.top)),
            disclosureTop: disclosureRect.top,
            disclosureBottom: disclosureRect.bottom,
            diagnosticsOverflowY: getComputedStyle(detail).overflowY
        };
        summary.click();
    }
    summary.scrollIntoView({ block: "nearest", inline: "nearest" });
    const diagnosticsSummary = document.querySelector("#diagnosticsSummary").textContent.trim();
    const diagnosticsSummaryHitTestable = hitsCenter(summary);
    exportTools.querySelector(":scope > summary").click();
    answerTools.querySelector(":scope > summary").click();
    drawer.close();
    if (diagnostics) diagnostics.inputHitTestableAfterClose = hitsCenter(input);
    return { chrome, inspector, diagnostics, diagnosticsSummary, diagnosticsSummaryHitTestable };
}

function measureCubes() {
    const rect = (node) => node?.getBoundingClientRect().toJSON() || null;
    const hitsCenter = (node) => {
        const bounds = rect(node);
        return Boolean(bounds?.width && bounds.height && node.contains(
            document.elementFromPoint(bounds.left + bounds.width / 2, bounds.top + bounds.height / 2)));
    };
    const target = (name, node) => ({ name, rect: rect(node), enabled: Boolean(node && !node.disabled) });
    const measurePage = (scenario) => ({
        scenario,
        viewportWidth: innerWidth,
        viewportHeight: innerHeight,
        documentScrollWidth: document.documentElement.scrollWidth,
        inputHitTestable: hitsCenter(document.querySelector("#messageInput"))
    });
    const transcript = document.querySelector("#chatWindow");
    const composerStop = document.querySelector("#stopBtn");
    const pending = document.createElement("article");
    pending.className = "message assistant";
    transcript.replaceChildren(pending);
    setComposerBusy(true, true);
    composerStop.disabled = false;
    markAssistantClientWait(pending, 1000);
    updateAssistantWaitProgress(pending, { code: "answer_generation_started" });
    window.AwxChatProgressView.observeBlocks(pending, {
        status: "running",
        blocks: [{ id: "model", label: "Transformer Block", status: "running" }]
    });
    transcript.scrollTop = transcript.scrollHeight;
    const progress = pending.querySelector(".chat-wait-progress[data-chat-progress-view]");
    const waitCube = progress?.querySelector(":scope > .chat-wait-cube");
    const waitSvg = waitCube?.querySelector("svg.chat-wait-cube__svg");
    const stop = progress?.querySelector(".chat-progress-stop");
    const wait = {
        ...measurePage("U01 wait cube"),
        stageRect: rect(progress),
        cubeRect: rect(waitCube),
        svgRect: rect(waitSvg),
        blockCount: waitSvg?.querySelectorAll("[data-tesseract-blocks] > [data-block-id]").length ?? 0,
        stopHitTestable: hitsCenter(stop),
        targets: [target("progress Stop", stop)]
    };

    setComposerBusy(false);
    composerStop.disabled = true;
    const answer = document.createElement("article");
    answer.className = "message assistant";
    answer.dataset.state = "ready";
    answer.dataset.sessionId = "1";
    answer.dataset.turnId = "1";
    answer.textContent = "Answer [1]";
    transcript.replaceChildren(answer);
    window.ChatEvidenceGraph.restore(answer, {
        sessionId: 1,
        turnId: 1,
        answerText: answer.textContent,
        evidence: [{ id: 1, title: "Geometry fixture source", source: "https://example.test/source" }]
    });
    const mechanismProjection = window.AwxChatMechanismProjection.buildMechanismProjection(null, {}, {
        executionTrace: { facts: { "rag.dynamic.route": "WEB_SEARCH_RAG", observedModel: "gpt-6.2-sol" } }
    });
    window.AwxChatProgressView.restore(answer, { observedModel: "gpt-6.2-sol", mechanismProjection });
    const panel = transcript.querySelector("[data-chat-mechanism]");
    if (panel && !panel.open) panel.querySelector(":scope > summary").click();
    const map = panel?.querySelector(".chat-mechanism-map");
    const nodes = Array.from(map?.querySelectorAll(".chat-mechanism-node") || []);
    const mechanism = {
        ...measurePage("U02 mechanism map"),
        mapOpen: panel?.open === true,
        stageRect: rect(map),
        cubeRect: rect(map?.querySelector(".chat-mechanism-cube-row")),
        svgRect: rect(map?.querySelector("svg.chat-mechanism-cube-svg")),
        nodeCount: nodes.length,
        targets: [
            ...nodes.map((node) => target(`mechanism node ${node.dataset.nodeId}`, node)),
            target("mechanism Sources jump", map?.querySelector(".chat-mechanism-jump-sources"))
        ]
    };
    return [wait, mechanism];
}

const viewports = [
    { width: 320, height: 760 },
    { width: 360, height: 900 },
    { width: 375, height: 900 },
    { width: 390, height: 700 },
    { width: 639, height: 900 },
    { width: 760, height: 900 },
    { width: 1024, height: 900 },
    { width: 1440, height: 900 }
];
const zoomEquivalentViewport = { width: 640, height: 450 };
const cubeWidths = new Set([320, 360, 390, 760, 1024, 1440]);
const measurements = [];
const inspectorMeasurements = [];
const openDiagnosticsMeasurements = [];
const cubeMeasurements = [];
let stoppedTerminalMeasurement = null;
let zoomEquivalentMeasurement = null;
let selectionEntropyMeasurement = null;

try {
    cli("open", baseUrl);
    for (const viewport of [...viewports, zoomEquivalentViewport]) {
        cli("resize", String(viewport.width), String(viewport.height));
        const isZoomEquivalent = viewport === zoomEquivalentViewport;
        const { chrome, inspector, diagnostics } = measureInBrowser(measureViewport, !isZoomEquivalent);
        if (chrome.viewportWidth !== viewport.width || chrome.viewportHeight !== viewport.height) {
            throw new Error("Playwright did not apply the requested viewport");
        }
        inspectorMeasurements.push(inspector);
        process.stdout.write(JSON.stringify({ scenario: "inspector", ...inspector }) + "\n");
        if (isZoomEquivalent) {
            zoomEquivalentMeasurement = chrome;
        } else {
            measurements.push(chrome);
            openDiagnosticsMeasurements.push(diagnostics);
            process.stdout.write(JSON.stringify({ scenario: "open-diagnostics", ...diagnostics }) + "\n");
        }
        process.stdout.write(JSON.stringify({ scenario: "chat-chrome", ...chrome }) + "\n");
    }
    cli("resize", "390", "700");
    cli(
        "eval",
        "(() => {" +
            "syncCurrentTurnHealthOverlay('stopped','geometry-fixture',{streamStopped:true});" +
            "renderDecisionRibbon(presentObservedDecision({streamStatus:'stopped',healthOverlay:currentTurnHealthOverlay}));" +
            "renderPrimaryDiagnostic(selectPrimaryDiagnostic({healthOverlay:currentTurnHealthOverlay,streamStatus:'stopped',isStopAvailable:false}));" +
            "return true;" +
        "})()"
    );
    const stopped = measureInBrowser(measureViewport, false);
    stoppedTerminalMeasurement = {
        ...stopped.chrome,
        diagnosticsSummary: stopped.diagnosticsSummary,
        diagnosticsSummaryHitTestable: stopped.diagnosticsSummaryHitTestable
    };
    process.stdout.write(JSON.stringify({ scenario: "stopped-terminal", ...stoppedTerminalMeasurement }) + "\n");
    cli(
        "eval",
        "(() => {" +
            "const chatWindow=document.querySelector('#chatWindow');" +
            "const bubble=document.createElement('div');" +
            "bubble.className='message assistant';" +
            "bubble.dataset.state='ready';" +
            "bubble.textContent='Answer';" +
            "chatWindow.replaceChildren(bubble);" +
            "renderSelectionEntropyTrace({selectionEntropySignal:{" +
                "schema:'awx.selection-entropy.v1',mode:'standard',replayAccepted:false,coherenceStatus:'not_requested'," +
                "replayReference:null,algorithmVersion:'selection-entropy-v1',decisionDigest:'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'," +
                "decisionCount:0,drawCount:0,stableTieBreakCount:0,candidateDriftCount:0,routerDrawCount:0,strategyDrawCount:0,ensembleDrawCount:0," +
                "completionOrderDeterministic:false,reasonCode:''" +
            "}},bubble);" +
            "return true;" +
        "})()"
    );
    selectionEntropyMeasurement = parseEval(cli(
        "eval",
        "JSON.stringify((() => {" +
            "const transcript=document.querySelector('#chatWindow');" +
            "const card=transcript.querySelector('[data-selection-entropy-card]');" +
            "const list=card?.querySelector('dl');" +
            "const rows=Array.from(list?.children||[]);" +
            "return {" +
                "scenario:'selection-replay',viewportWidth:innerWidth,documentScrollWidth:document.documentElement.scrollWidth," +
                "transcriptRect:transcript.getBoundingClientRect().toJSON(),cardRect:card?.getBoundingClientRect().toJSON()||null," +
                "rowPairCount:rows.length/2,visibleRowCount:rows.filter((node)=>node.getClientRects().length>0).length," +
                "clippedRowCount:rows.filter((node)=>node.scrollWidth>node.clientWidth+1||node.scrollHeight>node.clientHeight+1).length," +
                "ariaLabel:card?.getAttribute('aria-label')||null,ariaHidden:card?.getAttribute('aria-hidden')??null," +
                "cardOverflowY:card?getComputedStyle(card).overflowY:null,listOverflowY:list?getComputedStyle(list).overflowY:null" +
            "};" +
        "})())"
    ));
    process.stdout.write(`${JSON.stringify(selectionEntropyMeasurement)}\n`);
    for (const viewport of viewports.filter(({ width }) => cubeWidths.has(width))) {
        cli("resize", String(viewport.width), String(viewport.height));
        const cubes = measureInBrowser(measureCubes);
        for (const cube of cubes) {
            if (cube.viewportWidth !== viewport.width || cube.viewportHeight !== viewport.height) {
                throw new Error("Playwright did not apply the requested cube viewport");
            }
            cubeMeasurements.push(cube);
            process.stdout.write(JSON.stringify(cube) + "\n");
        }
    }
} finally {
    try {
        cli("close");
    } catch (_) {
        // A failed assertion must not be hidden by best-effort browser cleanup.
    }
}

const failures = [];
function verify(check, measurement) {
    try {
        check(measurement);
    } catch (error) {
        failures.push(error.message);
    }
}
for (const measurement of measurements) verify(assertGeometry, measurement);
for (const measurement of inspectorMeasurements) verify(assertInspectorGeometry, measurement);
for (const measurement of openDiagnosticsMeasurements) verify(assertOpenDiagnosticsGeometry, measurement);
for (const measurement of cubeMeasurements) verify(assertCubeGeometry, measurement);
verify(assertStoppedTerminalGeometry, stoppedTerminalMeasurement);
verify(assertZoomEquivalentGeometry, zoomEquivalentMeasurement);
verify(assertSelectionEntropyGeometry, selectionEntropyMeasurement);
if (failures.length) throw new Error("Geometry contracts failed:\n" + failures.join("\n"));
process.stdout.write("chat-ui stopped-terminal geometry contract passed (390x700)\n");
process.stdout.write("chat-ui zoom-equivalent geometry contract passed (640x450)\n");
process.stdout.write("chat-ui selection-replay geometry contract passed (390x700)\n");
process.stdout.write("chat-ui U01/U02 geometry contracts passed (" + cubeMeasurements.length + ")\n");
process.stdout.write("chat-ui Inspector geometry contracts passed (" + inspectorMeasurements.length + ")\n");
process.stdout.write("chat-ui open-Diagnostics geometry contracts passed (" + openDiagnosticsMeasurements.length + ")\n");
process.stdout.write("chat-ui geometry contracts passed (" + measurements.length + ")\n");
