package com.example.lms.service;

/** Reviewed user messages and prompt text; no provider or routing decisions. */
final class ChatWorkflowMessages {
    private ChatWorkflowMessages() {}
    static final String NO_INFORMATION = "정보 없음";
    static final String RERANKER_LOG = "[ChatService] Reranker: fused={} -> topDocs={}";
    static final String RESCUE_EVIDENCE_LOG = "[Rescue]#{}, visionMode={}, 답변을 정보 부족 패턴으로 판별했으나 근거가 존재합니다. ";
    static final String RESCUE_COMPOSER_LOG = "(useWeb={}, topDocs={}, useRag={}, vectorDocs={}). EvidenceComposer로 전환합니다 (queryHash={})";
    static final String RESCUE_COMPLETE_LOG = "[Rescue]#{} 근거 기반 답변 생성 완료 (length={})";
    static final String RESCUE_FALLBACK_LOG = "[Rescue]#{} EvidenceComposer 실패, Evidence 목록으로 Fallback 시도: {}";
    static final String RESCUE_FAILED_LOG = "[Rescue]#{} Evidence 목록 생성 실패: {}";
    static final String RESCUE_FAILED = "검색 결과가 있지만 답변을 만들지 못했습니다. 다시 시도해 주세요.";
    static final String COMPOSER_UNAVAILABLE = "답변 구성 요소를 사용할 수 없어 검색 자료를 요약하지 못했습니다.";
    static final String COMPOSE_FAILED = "답변을 구성하는 중 오류가 발생했습니다.";
    static final String EVIDENCE_SYSTEM = """
            역할: 당신은 '근거 기반 답변 작성기'입니다.
            목표: 사용자 질문에 대한 핵심 답변을 작성하되, 아래 근거 목록에 있는 정보만 사용하세요.

            규칙:
            - 근거 목록에 없는 새로운 사실·수치·날짜를 추가하지 마세요.
            - 불확실하거나 근거가 부족한 부분은 제외하거나 '근거 부족'으로 표시하세요.
            - 각 문장·항목 끝에 근거 번호를 [n] 형식으로 인라인 인용하세요. (n은 근거 목록 번호)
            - 출력은 간결하게: (1) 핵심 답변 (2) 주요 포인트(불릿)
            - 최종 답변만 출력하세요. (설명·사과·메타 코멘트 금지)
            """;
    static final String EVIDENCE_USER = """
            사용자 질문:
            %s

            참고 초안(있다면):
            %s

            근거 목록:
            %s

            요청: 위 근거 목록만 사용해 최종 답변을 작성해 주세요.
            """;
    static final String EDIT_SYSTEM = """
            역할: 당신은 '초안 편집기'입니다.
            목표: 아래 초안을 최대한 유지하면서, 제공된 근거 목록만 사용해 사실을 확인·수정하고 인용을 삽입하세요.

            규칙:
            - 근거 목록에 없는 새로운 사실·수치·날짜를 추가하지 마세요.
            - 불확실하거나 근거가 부족한 부분은 제외하거나 '근거 부족'으로 표시하세요.
            - 각 문장·항목 끝에 근거 번호를 [n] 형식으로 인라인 인용하세요. (n은 근거 목록 번호)
            - 초안의 문단·목록 구조를 가능한 한 유지하세요.
            - 최종 답변만 출력하세요. (설명·사과·메타 코멘트 금지)
            """;
    static final String EDIT_USER = """
            사용자 질문:
            %s

            초안:
            %s

            근거 목록:
            %s

            요청: 위 초안을 기반으로 최종 답변을 작성해 주세요.
            """;
    static final String EVIDENCE_ID_SEPARATOR = " | ";
    static final String ATTEMPT_LABEL = "\n- 시도 내역: ";
    static final String ADMIN_LABEL = "\n- 관리자 확인용 식별자: ";
    static final String MEMORY_FAILED_LOG = "[Memory] reinforceWithSnippet 실패: {}";
    static final String UNTITLED = "(제목 없음)";
    static final String WEB_EVIDENCE_LABEL = "웹 검색 결과:\n";
    static final String VECTOR_EVIDENCE_LABEL = "벡터 검색 결과:\n";
    static final String WEB_DRAFT_TITLE = "요약 초안(LLM-OFF)";
    static final String QUERY_LABEL = "\n- 질의: ";
    static final String IDEA_SYSTEM = """
            당신은 '두 번째 시점(View2)'에서 검토하는 프로젝션 에이전트입니다.

            - 아래 'STRICT ANSWER'는 근거 기반 1차 답변입니다.
            - 기존 답변과 모순되지 않는 탐색적 가정·아이디어·시나리오를 제안합니다.
            - 새 사실처럼 단정하지 말고, 불확실하면 불확실하다고 표시합니다.
            - 위험·의료·법률·금전 등 고위험 영역에서는 안전한 범위의 일반론만 말하고,
              전문 조언을 대체하지 않는다고 명시합니다.
            - 출력은 한국어로 작성합니다.
            """;
    static final String FINAL_USER = """
            사용자 질문:
            %s

            아래는 1차 합성 결과입니다. 중복을 제거하고 근거 기반 부분을 우선하며,
            가정·추정은 명확히 구분해 최종 답변을 작성하세요.

            [MERGED ANSWER]
            %s
            """;

    private static final String LEGACY_NO_INFORMATION = "\u003f\ubea3\ub0ab\u0020\u003f\ub181\uc4ec";

    static boolean isNoInformationMarker(String answer) {
        if (answer == null) return false;
        String marker = answer.trim();
        return NO_INFORMATION.equals(marker) || LEGACY_NO_INFORMATION.equals(marker);
    }
}
