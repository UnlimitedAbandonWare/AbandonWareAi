"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { test } = require("node:test");

const settings = readFileSync(join(__dirname, "../../../main/resources/templates/settings.html"), "utf8");

test("settings keeps the saved oauth_api value and scopes the option to eligible screens", () => {
  const modeSelect = settings.match(/<select\b[^>]*data-preference="modelSelectionMode"[^>]*>([\s\S]*?)<\/select>/);
  assert.ok(modeSelect, "model selection mode control");
  assert.match(modeSelect[0], /aria-describedby="mode-help\b/);
  const option = modeSelect[1].match(/<option\s+value="oauth_api">([^<]+)<\/option>/);
  assert.ok(option, "oauth_api option");
  assert.equal(option[1], "OAuth 우선 · 허용 화면에서만 API (공개 /chat은 OAuth 전용, 로컬 제외)");
});

test("settings help distinguishes OAuth generation from retrieval provider policies", () => {
  const help = settings.match(/<p\b[^>]*id="mode-help"[^>]*>([\s\S]*?)<\/p>/);
  assert.ok(help, "model selection mode help");
  assert.match(help[1], /공개 \/chat의 답변과 보조 LLM 생성은 ChatGPT OAuth만 사용합니다 \(chat\.llm\.authOnly=true\)/);
  assert.match(help[1], /유료 API나 로컬 LLM으로 자동 전환하지 않습니다/);
  assert.match(help[1], /웹 검색, 임베딩, 리랭킹은 각각 설정된 제공자 정책을 따릅니다/);
  assert.doesNotMatch(help[1], /(?:temperature|top\s*_?\s*p|max\s*_?\s*tokens)\s*[:=]?\s*\d/i);
});
