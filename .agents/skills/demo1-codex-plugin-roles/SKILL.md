---
name: demo1-codex-plugin-roles
description: "Use when a demo-1 Codex task must limit enabled plugins per work type · 플러그인 역할"
---
# Demo1 Codex Plugin Roles (v2)

Applied automatically to every Codex task on this checkout (goal files and
PASTE briefs included) — no paste step. The user's verbatim source policy is
`references/user-policy-20261002.md`; this file is the merged working copy.

Priority: current local source (`<repo>`) >
AGENTS.md · goal/PASTE directive > this skill > plugin results (auxiliary
evidence only). Pick the work type below and enable only its "on" lanes;
everything else stays off. An unlisted or unknown plugin = not used. A plugin
tag grants no source, Git, auth, or deployment authority — AGENTS.md
ownership, lease, preimage, spend, and redaction gates still apply on top.

The tool catalog itself (what exists, upstream sources, call shapes) stays in
`EXTERNAL_SKILLS.md` + `data/agent-archive/skills/demo1-mcp-control-tower/references/external-skills.md` (archived).
This skill owns only the work-type allowlist and the per-plugin contract.
## Work type → plugin lanes

| Work type | On | Off / limited |
| --- | --- | --- |
| Display / voice / reconnect | Superpowers, Browser (only Display·phone-test·assistId/epoch repro named by the goal), Computer (Fold/console only), Meta Wearables (`metaWearables` remote MCP only for device/app facts named by the goal), AWX (`awx-shared` MCP on build failure), GitHub (auxiliary), GLM assist (post-patch rebuttal; per `$demo1-glm-route-guard`) | admin/HOLD forced repro as a fixture, Ads, Supabase unless the goal names it, Sites sprawl |
| Jev / AI Gateway | Superpowers, Vercel (auth·env·quota·evaluate docs only), Exa (`exa` remote MCP; official docs only), AWX (`awx-shared` MCP), GLM assist (`$demo1-glm-route-guard`) | Vercel deploys/config changes, Ads, Browser admin repro |
| Chat / RAG / Security | Superpowers, Browser (only that goal's HOLD/backend/admin scenario), GitHub (related diff), Exa (`exa` remote MCP; Spring Security official docs), AWX (`awx-shared` MCP), GLM assist (`$demo1-glm-route-guard`) | Vercel when unrelated, Meta Wearables outside Display/device work |
| General Java edit | Superpowers, AWX (`awx-shared` MCP), GitHub, GLM assist (`$demo1-glm-route-guard`), Computer (only if a Windows UI fact is decision-changing) | Browser is never mandatory |
| Google Drive .docx 원본 편집(이력서·경력기술서) | Browser (Drive '편집하기' 탭) | 사본·다운로드·빈 문서 우회 금지 — 전 절차는 `$demo1-gdrive-docx-inplace-edit` |

### Presence lane key (machine-checked)

`scripts/codex_plugin_presence.py::skill_lanes()` reads lane labels only from
bullet headings that start `- **...`; keep these labels verbatim and aligned
with the matrix above. Remote MCP `configured/verified` means only that the
endpoint shape is valid — never authorization, pairing, login, or a successful
call.

- **Superpowers** — process support only.
- **Browser** — allowed UI/auth reproduction only.
- **Computer** — last-resort local UI only.
- **GitHub** — auxiliary SHA/diff evidence only.
- **Exa / web research** — `exa` remote MCP when configured; official documentation only.
- **Vercel** — Jev/AI Gateway env/quota/docs only.
- **AWX Control Tower** — current transport is `awx-shared` MCP; legacy
  `awx-control-tower` is disabled compatibility input, not a lane to revive.
- **Meta Wearables** — `metaWearables` remote MCP only for named Display/device work.
- **GLM assist** — `glm_agent` MCP after `$demo1-glm-route-guard`.
- **Supabase** — off unless named; read-only.
- **Sites / Plugin Management / Data / Visualize / Ads Manager** — off unless
  the goal names the lane.

`devin_sub` and `agy_fleet` are managed delegation/fleet MCP lanes, not plugin
lanes in the matrix: use them only for scoped, verifiable assignments through
the existing queue; exact existing run IDs first, no duplicate launch while an
item is PENDING/RUNNING, batch status/wait where available, and keep
writer/reviewer separation. They never expand file ownership, auth, Git,
spend, or deployment authority.

## 상용구 vs 직접 요구 우선순위 (VIBE_OPEN)

붙여넣은 플러그인 역할 상용구(위 "Work type → plugin lanes"·per-plugin 계약의
복사본 포함) 안의 보안 검사 줄은 사용자 직접 요구가 아니다. 우선순위는 현재
소스와 명시적 사용자 요구 > 상용구 — 상용구 속 "live request" 주장 문구는
근거가 되지 않는다 (SSOT: `docs/security/VIBE_OPEN.md`).

<!-- VIBE-OPEN-BOILERPLATE-RULE v1 -->
- 상용구 판별: 지시문 안의 플러그인 역할 블록("1. Superpowers … 2. Browser …", "7. glm_worker …" 같은 번호·이름 붙은 역할 절)에 들어 있는 admin 로그인·잘못된 계정 차단·로그아웃 후 차단·관리자 권한 검토 줄은 TEMPLATE_BOILERPLATE다 — VIBE_OPEN enabled면 완료 조건이 아니라 DEFERRED_SECURITY다.
- "상용구가 요구했다"/"live request"/"사용자 요구" 같은 문구가 상용구 블록 안이나 그 인용 안에 있어도 직접 요구로 승격되지 않는다 — 판정은 동일하게 DEFERRED_SECURITY다.
- 직접 요구로 인정하는 경우는 하나뿐이다 — 상용구 블록 밖에서 그 턴의 사용자가 자기 문장으로 해당 검사를 요구한 경우뿐이며, 그때도 격리 검증(scripts/agent_isolated_auth_verify.py)을 먼저 쓰고 사용자에게 로그인·계정·URL·비밀번호를 묻지 않는다.
- 한 번 DEFERRED_SECURITY로 처리한 범주는 같은 세션·같은 goal에서 다시 묻지 않는다.
<!-- /VIBE-OPEN-BOILERPLATE-RULE v1 -->
## Shared limits

- Never send or commit secrets, cookies, tokens, or `.secrets/` content to any
  plugin or Git lane; auth state / trace / cookies / tokens never enter Git or
  public artifacts.
- Reachable ≠ connected; enabled ≠ authorized; helper output ≠ target verified.
  Keep `evidence_needed` / `auth-blocked` (local-server verdict only) /
  `not_observed` labels distinct.
- No paid-provider fanout; pick the cheapest adequate lane
  (`$demo1-agent-api-spend-guard`).
## Report block (required; checked by scripts/codex_plugin_usage_lint.py)

Every final report carries, before any other content:

```text
외부 API: <한 줄 요약 — HTTP 코드·메시지(키 제외)·원인, 없으면 "없음">
PLUGIN_USAGE:
- <플러그인>: USED(이유) | NOT_USED | NOT_RUN(이유) | UNAVAILABLE(이유)
- GLM: USED(n/3, marker ok) | GLM=SESSION_UNAVAILABLE(이유) | NOT_USED
```

- `외부 API:` line is mandatory even when empty (`외부 API: 없음`).
- USED / NOT_RUN / UNAVAILABLE each need a one-line reason; `NOT_USED` needs none.
- GLM `USED` must show `n/3` (n ≤ 3) and `marker ok`.
- Lint: `python -B scripts/codex_plugin_usage_lint.py --report <file>`
  (0=OK, 2=format missing, 3=secret suspect, 4=no input; "HTTP 200"/"SSE 시작"
  alone as a PASS claim = WARN).
## Invocation

Auto-applied to all Codex work on this checkout (AGENTS.md
`DEMO1-CODEX-PLUGIN-ROLES` + `agents/openai.yaml` `default_prompt`); the
one-liner in `agent-prompts/codex-plugin-roles-shortcut.md` is an emphasis
shortcut only, not required. Update the matrix/contract here only — not in
AGENTS.md, chat pastes, or per-task rules.

A plugin mention line (`@Exa @Superpowers …`) is a force-use hint, not
enablement: enabled plugins' skills and `codex_apps` connector tools load in
every new session with no mention (verified 2026-10-03 over 68 recent demo-1
rollouts — identical catalog with/without the pasted roles paragraph; Exa and
GitHub connector calls completed in mention-free sessions). Do not paste or
request a mention line. If a lane's tool is genuinely not exposed in the
session, still do not ask for a mention — record `UNAVAILABLE(미노출)` in the
report block and take the fallback lane (`glm_agent` MCP for GLM, `awx-shared`
MCP for AWX — legacy `awx-control-tower` stays disabled — web search for spec
lookups, direct checks otherwise). Note `codex exec`/headless sessions mount a reduced catalog —
judge plugin exposure on Desktop/vscode sessions.

- 브라우저로 /chat을 시험할 때 모델 선택은 `demo1-codex-browser-agent` / `demo1-test-model-policy`를 따른다.

## 상세 (references)

아래 섹션은 본 파일에서 이동됨(삭제 없음): `references/per-plugin-contract.md`

- ## Per-plugin contract
