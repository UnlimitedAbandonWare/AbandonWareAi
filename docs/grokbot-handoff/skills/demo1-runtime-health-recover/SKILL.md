---
name: demo1-runtime-health-recover
description: >-
  Use this when demo-1's main server 18180 or the public HTTPS (Caddy :443,
  abandonwareai.kro.kr) may be down, after the PC reconnects, or when you must
  prove the running server actually serves the latest source (source = build =
  running JAR = HTTP response) before calling a fix "live".
---
# demo-1 Runtime Health, Recovery and Served-Version Check (2026-10-18)

## 1. Health check (read-only, every tick or on suspicion)
1. 18180: process + `http://127.0.0.1:18180` 200; note PID and start time (KST). An unexplained restart = record "who restarted unknown", do not guess.
2. Public: `http://abandonwareai.kro.kr` (Caddy 308) and `https://abandonwareai.kro.kr/chat` (200). TLS EOF/timeout with http alive → Caddy/443 problem on the PC (caddy process, `Get-NetTCPConnection -LocalPort 443`, Caddy log, cert expiry; Let's Encrypt until 2027-01-08 (re-verified 2026-11-01 02:15 KST)).
3. PC/desktop app offline → do nothing, say so, re-check next tick.

## 2. Recovery
- Both down / crashed: restart immediately without asking using the existing scripts (`Start-Meta-Display.bat` / `Start-RAG.bat` / `start_rag_stack.ps1 -MetaDisplay`, Caddy as configured). Restarting 18180 and any demo-1 port/server is 100% FREE for all agents (Codex/dot/Devin/Grok Bot) without asking, announcing, or waiting for a reload window (user rule 10/22 & 10/24). Never write '18180 재시작 금지' in any brief or channel.
- Evidence: new PID, local 200, public 200, `src\var\rag-launcher\<ts>\result.json`. "Verify-RAG exit 0" while the whole command exit 1 = PARTIAL, not DONE.

## 3. Served-version proof (before saying a fix is live)
1. Static files: source hash = build copy hash = HTTP response hash.
2. Java: compiled class/JAR timestamp after the edit and the running JVM started after that build ([demo1-dev-reload](sand-workflow:demo1-dev-reload)).
3. Multiple listening ports: check every port, not the first.
4. A pass needs more than one run record (process + HTTP evidence).
5. Second instance (`scripts\start_second_instance.ps1`) loads `.env` and may route models to paid OpenAI and inherit main DB/env → prefer read-only checks; isolated-instance proof ≠ main 18180 proof.
6. Report status as: source only / isolated instance / main 18180 / real device.

## 4. Deploying fixes to main 18180
Do NOT ask before restarting 18180. Restart 18180 freely (`Close-Meta-Display.bat` -> `Start-Meta-Display.bat` / `Start-RAG.bat`), verify served-version proof (`Verify-Meta-Display.bat` exit 0, `freshness=current`), and report the live result.

