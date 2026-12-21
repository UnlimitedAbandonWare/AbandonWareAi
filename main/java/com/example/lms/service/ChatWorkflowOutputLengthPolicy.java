package com.example.lms.service;

import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.llm.OpenAiTokenParamCompat;
import java.util.Locale;

/** Request output budgets and prompt rendering; no model calls or trace ownership. */
final class ChatWorkflowOutputLengthPolicy {
    private ChatWorkflowOutputLengthPolicy() {}
    static String build(String modelName, String verbosityHint, AnswerMode answerMode, Integer targetTokensOut) {
        int tok = targetTokensOut == null || targetTokensOut <= 0 ? 1024 : targetTokensOut;
        String vh = verbosityHint == null || verbosityHint.isBlank() ? "standard"
                : verbosityHint.trim().toLowerCase(Locale.ROOT);
        AnswerMode am = answerMode == null ? AnswerMode.ALL_ROUNDER : answerMode;
        boolean isOSeries = OpenAiTokenParamCompat.isOSeriesModel(modelName);
        String modelTag = isOSeries ? "o-series"
                : (OpenAiTokenParamCompat.isGpt5Family(modelName) ? "gpt-5.*" : "openai");
        Budget b = preset(vh);
        adjust(b, tok, am, isOSeries);
        return render(modelTag, vh, am, tok, b);
    }

    private static final class Budget {
        int hardCharCap, summaryMinLines, summaryMaxLines, coreMinLines, coreMaxLines;
        int evidenceBullets, explainBullets, nextBullets;
    }

    private static Budget preset(String vh) {
        Budget b = new Budget();
        switch (vh) {
            case "brief" -> {
                b.hardCharCap = 1300;
                b.summaryMinLines = 2;
                b.summaryMaxLines = 3;
                b.coreMinLines = 4;
                b.coreMaxLines = 7;
                b.evidenceBullets = 3;
                b.explainBullets = 4;
                b.nextBullets = 2;
            }
            case "deep" -> {
                b.hardCharCap = 2700;
                b.summaryMinLines = 3;
                b.summaryMaxLines = 5;
                b.coreMinLines = 8;
                b.coreMaxLines = 14;
                b.evidenceBullets = 7;
                b.explainBullets = 10;
                b.nextBullets = 4;
            }
            case "ultra" -> {
                b.hardCharCap = 3600;
                b.summaryMinLines = 3;
                b.summaryMaxLines = 6;
                b.coreMinLines = 10;
                b.coreMaxLines = 18;
                b.evidenceBullets = 9;
                b.explainBullets = 14;
                b.nextBullets = 5;
            }
            default -> { // standard
                b.hardCharCap = 1900;
                b.summaryMinLines = 2;
                b.summaryMaxLines = 4;
                b.coreMinLines = 6;
                b.coreMaxLines = 10;
                b.evidenceBullets = 5;
                b.explainBullets = 7;
                b.nextBullets = 3;
            }
        }

        return b;
    }

    private static void adjust(Budget b, int tok, AnswerMode am, boolean isOSeries) {
        // Token budget -> char cap scaling (Korean chars per token is variable; keep
        // conservative)
        int scaledCharCap = (int) Math.round(tok * 1.8);
        if (scaledCharCap < 900)
            scaledCharCap = 900;
        // Prefer the stricter of the two caps.
        b.hardCharCap = Math.min(b.hardCharCap, scaledCharCap);

        // --- AnswerMode adjustments ---
        switch (am) {
            case FACT -> {
                b.evidenceBullets = Math.min(12, b.evidenceBullets + 2);
                b.explainBullets = Math.max(3, b.explainBullets - 1);
            }
            case BALANCED -> {
                b.evidenceBullets = Math.min(12, b.evidenceBullets + 1);
            }
            case CREATIVE -> {
                b.evidenceBullets = Math.max(1, b.evidenceBullets - 2);
                b.explainBullets = Math.min(18, b.explainBullets + 2);
                b.nextBullets = Math.min(8, b.nextBullets + 1);
            }
            default -> {
                // ALL_ROUNDER: no changes
            }
        }

        // --- o-series adjustments (more aggressive compression; these models tend to
        // be verbose) ---
        if (isOSeries) {
            b.hardCharCap = (int) Math.round(b.hardCharCap * 0.85);
            b.explainBullets = Math.max(3, b.explainBullets - 2);
            b.coreMaxLines = Math.max(b.coreMinLines, b.coreMaxLines - 2);
        }

        // Final clamps
        if (b.hardCharCap < 800)
            b.hardCharCap = 800;
        if (b.evidenceBullets < 0)
            b.evidenceBullets = 0;

    }

    private static String render(String modelTag, String vh, AnswerMode am, int tok, Budget b) {
        String extraRules = "";
        if (am == AnswerMode.FACT) {
            extraRules = "- FACT 모드: 핵심 주장에는 가능한 한 [W#]/[V#] 근거 마커를 붙이고 근거가 약하면 '추정/확인 필요'로 명시.\n";
        } else if (am == AnswerMode.CREATIVE) {
            extraRules = "- CREATIVE 모드: 추측과 아이디어는 '(추측)' 또는 '(아이디어)'로 구분하고 사실처럼 단정하지 않는다.\n";
        }

        return """
                ### OUTPUT LENGTH POLICY (prompt-enforced)
                - model-group: %s
                - profile: verbosity=%s, answerMode=%s, targetTokensOut=%d
                - Hard cap: ~%d Korean characters. If you exceed, compress aggressively.
                - The user's requested format and length take priority; omit unnecessary sections.
                - Preserve supported claims, evidence markers and uncertainty when compressing.
                - Do NOT output internal chain-of-thought. Output final answer only.
                - Optional section budgets (use only sections that answer the question):
                  1) 요약: %d~%d줄
                  2) 핵심 답변: %d~%d줄
                  3) 근거(Evidence): 최대 %d개 bullet (각 bullet 1줄)
                  4) 추가 설명/비교: 최대 %d개 bullet
                  5) 다음 단계: 최대 %d개 bullet
                - Avoid filler. No long preambles. No repetition.
                %s
                """.formatted(modelTag, vh, am.name(), tok,
                b.hardCharCap, b.summaryMinLines, b.summaryMaxLines, b.coreMinLines, b.coreMaxLines,
                b.evidenceBullets, b.explainBullets, b.nextBullets, extraRules);
    }
}
