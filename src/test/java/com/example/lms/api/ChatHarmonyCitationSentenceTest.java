package com.example.lms.api;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.orchestration.control.RagControlPresentationBoundary.Projection;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatResult;
import com.example.lms.service.verbosity.VerbosityDetector;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

class ChatHarmonyCitationSentenceTest {
    @Test
    void searchFailureDisclosureDoesNotConsumeTheRequestedSentence() {
        var meta = new HashMap<String, Object>();
        meta.put("finalAnswer.releaseAllowed", true);
        meta.put("finalAnswer.releaseStatus", "UNVERIFIED");
        meta.put("finalAnswer.releaseReason", "verification_insufficient_parametric_release");
        String ko = "[웹 검색 미확인 · 일반 지식 참고]\n\n";
        String en = "[Web search unavailable · Unverified general answer]\n\n";
        String text = ko + "토요일에 보자. 수업 끝나고 전화할게. 나중에 봐.";
        assertEquals(ko + "토요일에 보자.", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                meta, "한 문장으로 줄여 줘.", text));
        assertEquals(ko + "토요일에 보자. 수업 끝나고 전화할게.", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                meta, "두 문장만 써 줘.", text));
        assertEquals(en + "Meet me at noon.", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                meta, "Write one sentence only.", en + "Meet me at noon. Bring a book."));
        assertEquals(text, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, "약속을 알려 줘.", text));
        assertEquals("UNVERIFIED", meta.get("finalAnswer.releaseStatus"));
    }

    @Test
    void stackedSearchAndKnowledgeNoticesLeaveTheSentenceForTheAnswer() {
        var meta = new HashMap<String, Object>();
        meta.put("finalAnswer.releaseAllowed", true);
        meta.put("finalAnswer.releaseStatus", "UNVERIFIED");
        meta.put("finalAnswer.releaseReason", "verification_insufficient_parametric_release");
        String search = "[웹 검색 미확인 · 일반 지식 참고]\n\n";
        String notice = com.example.lms.service.ChatWorkflow.GENERAL_KNOWLEDGE_NOTICE_KO + "\n\n";
        String text = search + notice + "토요일 오후 세 시에 공원에서 만나자. 그때 보자.";
        assertEquals(search + "[일반 지식 · 외부 근거 미확인 · 정보가 틀릴 수 있음] 토요일 오후 세 시에 공원에서 만나자.",
                ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, "한 문장으로 적어 줘.", text));
        String en = "[Web search unavailable · Unverified general answer]\n\n";
        String note = "> ⚠️ Note: This explanation is based on general model knowledge. Check current facts against primary sources.\n\n";
        assertEquals(en + "[General knowledge · externally unverified] Meet at noon.",
                ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, "One sentence only.",
                        en + note + "Meet at noon. Bring a book."));
        assertEquals(text, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, "내용을 알려 줘.", text));
        assertEquals("UNVERIFIED", meta.get("finalAnswer.releaseStatus"));
    }

    @Test
    void embeddedKoreanQuotationIsPartOfTheReportingSentence() {
        String question = "두 문장만 설명해 주세요.";
        for (String quote : List.of("“몇 시에 열어?”라고", "‘몇 시에 열어?’ 라고", "\"몇 시에 열어?\"라며")) {
            String body = "고객이 " + quote + " 물으면 안내문을 찾습니다. 거기 적힌 시간으로 답합니다.";
            assertEquals(body, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    approved(), question, body + " 이 문장은 빼야 합니다."));
        }
        assertEquals("“몇 시에 열어?”", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "한 문장으로 답해 주세요.", "“몇 시에 열어?” 다음은 다른 문장입니다."));
    }

    @Test
    void codeOnlyPreservesOneReleasedFenceAndItsEvidenceStatus() {
        String notice = "> ⚠️ Note: This explanation is based on general model knowledge. Check current facts against primary sources.\n\n";
        String code = "```java\nint count = 2;\n```";
        String query = "선언을 코드 블록 하나로만 주세요.";
        var meta = new HashMap<String, Object>();
        meta.put("finalAnswer.releaseAllowed", true);
        meta.put("finalAnswer.releaseReason", "verification_insufficient_parametric_release");
        assertEquals(code, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, query, notice + code));
        assertEquals("verification_insufficient_parametric_release", meta.get("finalAnswer.releaseReason"));
        for (String other : List.of("코드 예제로 보여 주세요.", "코드만 주지 말고 설명해 주세요.",
                "‘코드만 주세요’라는 말의 의미는?")) {
            assertEquals(notice + code, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, other, notice + code));
        }
        for (String other : List.of(code + "\n배경 설명", code + "\n" + code, "```java\nint count = 2;")) {
            assertEquals(notice + other, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, query, notice + other));
        }
        meta.put("finalAnswer.releaseAllowed", false);
        assertEquals(notice + code, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, query, notice + code));
    }

    @Test
    void disclosureCannotConsumeTheRequestedAnswerSentences() {
        String notice = "> ⚠️ 주의: 외부 검색 근거가 충분하지 않아 모델의 사전학습 지식(Parametric Knowledge)을 바탕으로 작성된 답변입니다. 최신 사실이나 공식 발표는 반드시 1차 출처를 직접 확인해 주세요.";
        String body = "교내 규정집에서 신청 기한을 찾습니다. 규정에 적힌 날짜로 안내할 수 있습니다.";
        String released = notice + "\n\n" + body;
        var meta = new HashMap<String, Object>();
        meta.put("finalAnswer.releaseAllowed", true);
        meta.put("finalAnswer.releaseReason", "verification_insufficient_parametric_release");
        String question = "쉬운 예로 두 문장만 설명해 주세요.";
        assertEquals("[일반 지식 · 외부 근거 미확인] " + body,
                ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, question, released + " 세 번째 문장입니다."));
        assertEquals(released, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, "설명해 줘", released));
        meta.put("finalAnswer.releaseReason", "evidence_unverified_release");
        String current = com.example.lms.service.ChatWorkflow.GENERAL_KNOWLEDGE_NOTICE_KO + "\n\n" + body;
        assertEquals("[일반 지식 · 외부 근거 미확인 · 정보가 틀릴 수 있음] 교내 규정집에서 신청 기한을 찾습니다.",
                ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, "한 문장으로 답해 주세요.", current));
        assertEquals("[일반 지식 · 외부 근거 미확인] 교내 규정집에서 신청 기한을 찾습니다.",
                ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, "한 문장으로 답해 주세요.", released));
        meta.put("finalAnswer.releaseAllowed", false);
        assertEquals(released, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(meta, question, released));
    }
    private static final String QUESTION = "D_joint_demo_record.md에서 내부 코드명과 첫 시연일을 함께 알려주는 문장 한 줄을 "
            + "원문 그대로 인용하고, 문장 끝에 해당 문서의 실제 출처 표지 [D번호]를 표시해줘.";
    private static final String QUOTE = "\"AWX 데모 프로젝트의 내부 코드명은 은하수-7이고, 첫 시연일은 2026-10-15이다.\"";

    @Test
    void singleLineShapingKeepsTrailingCitationsWithTheirSentence() {
        String cited = QUOTE + " [D1] [D2]";
        assertEquals(cited, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(approved(), QUESTION, cited));
        assertEquals(cited, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, cited + "\n이 문장은 제외합니다. [D3]"));
    }

    @Test
    void shapingRetainsOnlyTheExactReleasedMarkerAndUrlPair() {
        String published = "https://example.org/jls#compact";
        String other = "https://example.org/jls#canonical";
        var evidence = List.of(source("W1", published), source("W2", other));
        String cited = QUOTE + " [W1](" + published + ")";
        String draft = cited + " [W2](" + published + ") [W1](https://example.net/unbound)";
        assertEquals(cited, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, draft + "\nSeparate sentence. [W2](" + other + ")", evidence));
        assertEquals(QUOTE, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, cited + "\nSeparate sentence.", List.of()));
    }

    @Test
    void citationMarkdownAlternativesRequireTheSameAuthorityAndCannotBlankAnAnswer() {
        String approvedUrl = "https://example.org/spec#compact";
        String unknown = "https://example.net/unknown";
        var evidence = List.of(source("W1", approvedUrl));
        String cited = QUOTE + " [W1](" + approvedUrl + ")";
        for (String extra : List.of("[W1](<" + unknown + ">)", "[W1](" + unknown + " \"source\")",
                "[W1](HTTPS://example.net/unknown)", "[W1][example]\n\n[example]: " + unknown,
                "[W1]\n\n[W1]: " + unknown)) {
            String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    approved(), QUESTION, cited + "\n" + extra, evidence);
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1](" + unknown));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1][example]"));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1]: " + unknown));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("HTTPS://example.net/unknown"));
        }
        assertEquals(cited, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, QUOTE + " [W1](<" + approvedUrl + "> \"source\")", evidence));
        String literal = "Syntax example: `[W1](" + unknown + ")`.";
        assertEquals(literal, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Show the syntax example", literal, evidence));
        org.junit.jupiter.api.Assertions.assertFalse(ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), QUESTION, "[W1](" + unknown + ")", evidence).isBlank());
    }

    @Test
    void escapesNestedReferenceDefinitionsAndMultilineLinkSyntaxWithoutAlteringCode() {
        String url = "https://example.net/unknown";
        for (String draft : List.of("> [W1]: " + url + "\n\nFact. [W1]",
                "- [W1]: " + url + "\n\nFact. [W1]", "Fact. [W1]\n(" + url + ")",
                "Fact. ``unclosed ` [W1](" + url + ")")) {
            String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    approved(), "Explain the fact", draft, List.of());
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1](" + url));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("\n\nFact. [W1]"));
            org.junit.jupiter.api.Assertions.assertFalse(visible.contains("[W1]\n(" + url) && !visible.contains("\\[W1]"));
        }
        String validCode = "Syntax: ``one backtick ` then [W1](" + url + ")``.";
        assertEquals(validCode, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Show the syntax", validCode, List.of()));
    }

    @Test
    void briefLeadAndSoftBrevityKeepTheRestOfTheAnswer() {
        String answer = "Snapshots define visibility. Row versions preserve earlier reads. Cleanup can reclaim old versions.";
        for (String question : List.of(
                "MVCC의 핵심은 한 줄로 먼저 답하고, 뒤에 스냅샷과 행 버전을 예시로 자세히 설명해줘.",
                "Start with a one-line summary, then explain row versions in detail.",
                "핵심은 한 줄로 말해줘. 이어서 자세히 설명해줘.",
                "Give the takeaway in one sentence. Then explain in detail.",
                "간결하게 설명해줘.",
                "Explain it briefly.",
                "Give two sentences per item.",
                "Do not limit the answer to two sentences.")) {
            assertEquals(answer, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    approved(), question, answer), question);
        }
    }

    @Test
    void explicitWholeAnswerLimitsStillApply() {
        String first = "Snapshots define visibility.";
        String second = "Row versions preserve earlier reads.";
        String answer = first + " " + second + " Cleanup can reclaim old versions.";
        assertEquals(first, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "전체 답변을 한 문장으로만 답해줘.", answer));
        assertEquals(first, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Answer in ONE SENTENCE ONLY.", answer));
        assertEquals(first, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "각 결과에 차이가 생기는 이유를 한 문장으로만 답해줘.", answer));
        assertEquals(first + " " + second, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                approved(), "Answer in two sentences.", answer));
    }

    @Test
    void depthWordsInSubjectNamesDoNotRequestExtraModelEffort() {
        var detector = new VerbosityDetector();
        assertEquals("standard", detector.detect("What is deep learning?", "standard").hint());
        assertEquals("standard", detector.detect("What is the Galaxy Ultra?", "standard").hint());
        assertEquals("deep", detector.detect("Explain snapshots in depth.", "standard").hint());
        assertEquals("deep", detector.detect("What are snapshots?", "deep").hint());
    }

    private static RagEvidenceMetadata attachment(String marker, String filename, String uuid) {
        return new RagEvidenceMetadata(marker, "LOCAL_DOC", filename, "attachment", null,
                null, null, null, null, null, new RagEvidenceMetadata.AttachmentProvenance(
                "attachment:" + uuid, 1L, filename, "reference", "line 1"));
    }

    @Test
    void inlineAttachmentReferencesDoNotSpendTheSecondSentenceBudget() {
        var evidence = List.of(attachment("D1", "minutes-714.txt", "733e4ea2-4fb1-45d2-92a0-054ee9d3eb4b"),
                attachment("D2", "approval-714.txt", "6b73e239-071d-4e66-970c-fa0a3827f999"));
        String query = "자료 보관 기한과 승인 절차를 두 문장으로 요약하십시오. 각 문장에 첨부 파일명을 표기하십시오.";
        String first = "검수 자료의 보관 기한은 47일입니다.";
        String second = "폐기 전 검토자 두 명의 서면 승인이 필요합니다. (approval-714.txt [D2])";
        for (String suffix : List.of("(minutes-714.txt [D1])", "(minutes-714.txt, [D1])",
                "(minutes-714.txt) [D1]", "([D1] minutes-714.txt)")) {
            String answer = first + " " + suffix + "\n" + second;
            assertEquals(first + " " + suffix + " " + second, ChatHarmonyTracePostprocessor
                    .shapeAnswerForUserInstruction(approved(), query, answer + "\n세 번째 문장입니다.", evidence));
        }
        for (String suffix : List.of("(minutes-714.txt [D2])", "(private.txt [D1])",
                "(minutes-714.txt 추가 주장 [D1])", "\n(minutes-714.txt [D1])")) {
            assertEquals(first, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    approved(), QUESTION, first + " " + suffix + "\n" + second, evidence));
        }
    }

    @Test
    void approvedShorteningWithdrawsOnlyCitationsLostWithTheRemovedSentence() {
        var first = source("W1", "https://example.org/report/1");
        var second = source("W2", "https://example.org/report/2");
        var reference = source("W3", "https://example.org/background");
        var evidence = List.of(first, second, reference);
        String cited = QUOTE + " [W1](" + first.source() + ")";
        String full = cited + "\nSeparate sentence. [W2](" + second.source() + ")";
        var result = ChatResult.of(full, "fixture", true, java.util.Set.of(), evidence);
        var trace = approved();
        trace.put("finalAnswer.releaseReason", "verification_accepted");
        TraceStore.clear();
        try {
            trace.forEach(TraceStore::put);
            String shaped = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(trace, QUESTION, full, evidence);
            assertEquals(cited, shaped);
            var snapshot = ChatApiController.freezePublicAnswer(result, shaped, false, Projection.passThrough(shaped), QUESTION);
            assertEquals(List.of(first, reference), snapshot.evidence());
            assertEquals(false, snapshot.evidenceWithdrawn());
            assertEquals(List.of(first, reference), ChatApiController.freezePublicAnswer(
                    result, shaped, false, Projection.passThrough(shaped), "Show the literal [W2]").evidence());
            var literal = ChatResult.of(cited + "\nExample: literal [W2]", "fixture", true, java.util.Set.of(), evidence);
            assertEquals(evidence, ChatApiController.freezePublicAnswer(
                    literal, shaped, false, Projection.passThrough(shaped), "Show the literal [W2]").evidence());
            var alias = source("W2", first.source() + "#detail");
            var samePage = ChatResult.of(cited + "\nSecond. [W2](" + alias.source() + ")",
                    "fixture", true, java.util.Set.of(), List.of(first, alias, reference));
            assertEquals(List.of(first, reference), ChatApiController.freezePublicAnswer(
                    samePage, shaped, false, Projection.passThrough(shaped), QUESTION).evidence());
            var one = ChatResult.of(cited, "fixture", true, java.util.Set.of(), List.of(first));
            var withdrawn = ChatApiController.freezePublicAnswer(
                    one, QUOTE, false, Projection.passThrough(QUOTE), QUESTION);
            assertEquals(List.of(), withdrawn.evidence());
            assertEquals(true, withdrawn.evidenceWithdrawn());
            assertEquals(evidence, ChatApiController.freezePublicAnswer(
                    result, full, false, Projection.passThrough(full)).evidence());
        } finally {
            TraceStore.clear();
        }
    }

    private static RagEvidenceMetadata source(String marker, String url) {
        return new RagEvidenceMetadata(marker, "WEB", null, url, null, null, null, null, null, null);
    }

    @Test
    void citationOnTheNextLineDoesNotTransferAcrossTheBoundary() {
        String cited = QUOTE + "\n다른 문장입니다. [D2]";
        assertEquals(QUOTE, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(approved(), QUESTION, cited));
    }

    private static Map<String, Object> approved() {
        return new HashMap<>(Map.of("finalAnswer.releaseStatus", "APPROVE", "finalAnswer.releaseAllowed", true));
    }
}
