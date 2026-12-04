"use strict";
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.ArbiterService = void 0;
exports.validNegativeOutput = validNegativeOutput;
exports.qualifyingEvidence = qualifyingEvidence;
const common_1 = require("@nestjs/common");
const EV_MIN_LEN = 16;
const EV_FILE_LINE = /[\w.\-\/\\]+\.[A-Za-z0-9]{1,8}:\d+/;
const EV_PROCEDURE = /(repro|재현|steps?\b|command\b|exit\s*code|observed)/i;
const EV_PLACEHOLDER = /^(?:(?:unknown|none|null|undefined|n\/a|todo|tbd|[?.-]+)[\s,;:]*)+$/i;
const hasText = (v) => typeof v === 'string' && v.trim().length > 0;
function validNegativeOutput(value) {
    return Array.isArray(value?.risks) && value.risks.every((r) => r && hasText(r.id) && hasText(r.claim) &&
        ['low', 'med', 'high', 'critical'].includes(r.severity) &&
        (r.evidence == null || typeof r.evidence === 'string') &&
        (r.repro == null || typeof r.repro === 'string'));
}
/** Parsed JSON is not schema validation; distinguish a valid empty critique from missing fields. */
function invalidBranches(x) {
    const invalid = [];
    if (!Array.isArray(x.pos?.candidates) || !x.pos.candidates.length ||
        !x.pos.candidates.every((c) => c && hasText(c.id) && hasText(c.idea)))
        invalid.push('pos');
    if (!hasText(x.neu?.plan) || !Array.isArray(x.neu?.chosen) || !x.neu.chosen.length ||
        !x.neu.chosen.every(hasText))
        invalid.push('neu');
    if (!validNegativeOutput(x.neg))
        invalid.push('neg');
    return invalid;
}
/** ARCH-03: a veto needs substance — evidence >=16 chars carrying a file:line pointer or a
 *  repro/procedure form; a non-trivial `repro` field also qualifies. Anything weaker is discounted,
 *  not blocking (keeps the evidence-less-opposition discount while denying vacuous strings a veto). */
function qualifyingEvidence(r) {
    const ev = r.evidence == null ? '' : String(r.evidence).trim();
    const repro = r.repro == null ? '' : String(r.repro).trim();
    if (repro.length >= 8 && !EV_PLACEHOLDER.test(repro))
        return true;
    if (!ev || EV_PLACEHOLDER.test(ev) || ev.length < EV_MIN_LEN)
        return false;
    return EV_FILE_LINE.test(ev) || EV_PROCEDURE.test(ev);
}
/**
 * Evidence-based arbiter. NOT a majority vote.
 * Weights: executed tests > reproducible risks (with evidence) > sourced claims > speculation.
 * A risk without evidence is discounted (counters over-conservative vetoes); a high/critical risk WITH evidence
 * that the neutral solution did not address blocks acceptance.
 */
let ArbiterService = class ArbiterService {
    judge(x) {
        const rationale = [];
        const failureCauses = [...x.parseErrors];
        if (x.policyBlocked) {
            return { iteration: x.iteration, decision: 'reject', score: 0, rationale: [`policy: ${x.policyBlocked}`, 'meta: blockingCount=0 overGuard=0'], evidence: x.evidence, confirmedRisks: [], discountedRisks: [], failureCauses: [`policy_blocked:${x.policyBlocked}`] };
        }
        // ARCH-01: a failed/absent branch (parse error or null output) can never approve.
        for (const k of ['pos', 'neu', 'neg'])
            if (x[k] == null)
                failureCauses.push(`branch_missing:${k}`);
        const invalid = invalidBranches(x);
        for (const k of invalid)
            failureCauses.push(`branch_invalid:${k}`);
        const branchFailed = x.parseErrors.length > 0 || invalid.length > 0;
        // ARCH-01: finalVerify failure/missing can never approve; its critical findings stay blocking.
        const fv = x.finalVerify;
        const fvBad = fv === null || (fv !== undefined && (fv.ok !== true || !!fv.parseError));
        if (fv === null)
            failureCauses.push('final_verify_missing');
        else if (fvBad)
            failureCauses.push(`final_verify_failed:${(fv.parseError || 'llm_error').slice(0, 120)}`);
        const risks = Array.isArray(x.neg?.risks) ? x.neg.risks.filter((r) => r && typeof r === 'object') : [];
        const confirmed = [];
        const discounted = [];
        let overGuard = 0;
        for (const r of risks) {
            if (!qualifyingEvidence(r)) {
                discounted.push(r.id);
                if (r.severity === 'high' || r.severity === 'critical')
                    overGuard++;
                continue;
            }
            // ARCH-02: a high/critical risk re-raised this round blocks — a neutral addressedRisks
            // self-declaration alone does not resolve it (resolution = the verifier stops re-raising it).
            if (r.severity === 'high' || r.severity === 'critical')
                confirmed.push(r.id);
        }
        if (fv !== undefined && fv !== null)
            for (const id of fv.criticalIds || [])
                if (!confirmed.includes(id))
                    confirmed.push(id);
        if ((fv?.criticalIds || []).length)
            failureCauses.push(`final_verify_critical:${fv.criticalIds.join(',')}`);
        const tests = x.evidence.filter((e) => e.kind === 'test');
        const testOk = tests.length > 0 && tests.every((e) => e.ok === true && (e.exitCode === undefined || e.exitCode === 0));
        let score = 0;
        if (x.hasTest) {
            if (testOk) {
                score += 0.5;
                rationale.push('tests passed (+0.50)');
            }
            else {
                failureCauses.push(tests.length ? `test_failed(exit=${tests.map((t) => t.exitCode).join(',')})` : 'test_not_run');
                rationale.push('tests failed or not run (+0)');
            }
            if (x.neu?.plan)
                score += 0.15;
            if ((x.neu?.chosen || []).length)
                score += 0.1;
        }
        else {
            if (x.neu?.plan) {
                score += 0.4;
                rationale.push('neutral plan parsed (+0.40)');
            }
            else
                failureCauses.push('neutral_no_plan');
            if ((x.neu?.chosen || []).length) {
                score += 0.15;
                rationale.push('adopted positive candidate (+0.15)');
            }
            if ((x.neu?.files || []).length)
                score += 0.1;
        }
        if (!confirmed.length) {
            score += 0.1;
            rationale.push('no evidenced high/critical risk on the table (+0.10)');
        }
        if (!confirmed.length) {
            score += 0.15;
            rationale.push('no unaddressed evidenced high/critical risk (+0.15)');
        }
        else {
            failureCauses.push(`confirmed_risks:${confirmed.join(',')}`);
            rationale.push(`blocking risks with evidence: ${confirmed.join(',')}`);
        }
        if (discounted.length)
            rationale.push(`discounted ${discounted.length} risk(s) without qualifying evidence`);
        if (!x.pos?.candidates?.length)
            failureCauses.push('positive_no_candidates');
        rationale.push(`meta: blockingCount=${confirmed.length} overGuard=${overGuard}`);
        score = Math.max(0, Math.min(1, score));
        let decision;
        if (score >= x.acceptScore && !confirmed.length && !branchFailed && !fvBad && (!x.hasTest || testOk))
            decision = 'accept';
        else if (x.iteration >= x.maxIterations)
            decision = 'escalate';
        else
            decision = 'revise';
        return { iteration: x.iteration, decision, score, rationale, evidence: x.evidence, confirmedRisks: confirmed, discountedRisks: discounted, failureCauses };
    }
};
exports.ArbiterService = ArbiterService;
exports.ArbiterService = ArbiterService = __decorate([
    (0, common_1.Injectable)()
], ArbiterService);
//# sourceMappingURL=arbiter.service.js.map