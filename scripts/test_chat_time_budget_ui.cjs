const assert = require("node:assert/strict");
const path = require("node:path");

const proj = require(path.resolve(__dirname, "../main/resources/static/js/chat-mechanism-projection.js"));

const EXPECTED_NOTICES = {
  EVIDENCE_READY: "답변에 필요한 근거를 확보했습니다.",
  CHECKING_MORE_EVIDENCE: "추가 근거를 확인하고 있습니다.",
  PIVOTED_EFFICIENT_ROUTE: "더 효율적인 탐색 경로로 전환했습니다.",
  LOW_MARGINAL_GAIN_ANSWER: "추가 검색의 효과가 낮아 확보한 근거로 답변합니다.",
  BUDGET_REACHED_PARTIAL: "시간 예산에 도달하여 확인된 범위에서 답변합니다.",
};

for (const [code, text] of Object.entries(EXPECTED_NOTICES)) {
  const res = proj.buildMechanismProjection(null, {}, {
    executionTrace: {
      facts: {
        "timeBudget.policy.decision": "RETURN_PARTIAL",
        "timeBudget.policy.causeClass": "DIMINISHING_MARGINAL_UTILITY",
        "timeBudget.policy.pivotReason": "low_marginal_gain_return_partial",
        "timeBudget.policy.userNoticeCode": code,
        "timeBudget.policy.elapsedMs": 1250,
        "timeBudget.policy.budgetMs": 5000,
        "timeBudget.policy.remainingMs": 3750,
        "timeBudget.policy.reserveMs": 350,
        "timeBudget.policy.cumulativeWorkMs": 2400,
        "timeBudget.policy.routePath": "direct:self_ask",
        "timeBudget.policy.duplicateRewardSuppressed": true,
      },
    },
  });
  assert.ok(res.timeBudgetPolicy, `missing timeBudgetPolicy for ${code}`);
  assert.equal(res.timeBudgetPolicy.userNoticeCode, code);
  assert.equal(res.timeBudgetPolicy.userNoticeText, text);
  assert.equal(res.timeBudgetPolicy.elapsedMs, 1250);
  assert.equal(res.timeBudgetPolicy.cumulativeWorkMs, 2400);
  assert.equal(res.timeBudgetPolicy.routePath, "direct:self_ask");
  assert.equal(res.timeBudgetPolicy.duplicateRewardSuppressed, true);
}

// Counterexample: zero frontend fabrication when backend did not emit userNoticeCode
const noBackendJudgment = proj.buildMechanismProjection(null, {}, {
  executionTrace: {
    facts: {
      serverElapsedMs: 59000,
      "timeBudget.policy.userNoticeCode": "FRONTEND_FAKE_CODE",
      "timeBudget.policy.routePath": "https://private.invalid/leak",
    },
  },
});
assert.equal(noBackendJudgment.timeBudgetPolicy.userNoticeCode, null);
assert.equal(noBackendJudgment.timeBudgetPolicy.userNoticeText, null);
assert.equal(noBackendJudgment.timeBudgetPolicy.routePath, null);

console.log(JSON.stringify({ ok: true, noticesVerified: Object.keys(EXPECTED_NOTICES).length, testCount: 5, failures: 0 }));
