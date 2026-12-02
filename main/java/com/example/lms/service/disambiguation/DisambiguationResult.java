package com.example.lms.service.disambiguation;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import lombok.Data;
import java.util.Locale;
import java.util.Map;



/**
 * 사용자의 모호한 질의를 재작성하고 해소한 결과를 담는 DTO입니다.
 * LLM이 생성한 JSON 응답을 이 객체로 매핑합니다.
 */
@Data
@JsonIgnoreProperties(ignoreUnknown = true) // LLM이 예상치 못한 필드를 추가해도 오류 없이 파싱
public class DisambiguationResult {

    /**
     * 모호하다고 판단된 원본 텍스트의 일부입니다.
     * 예: "유리"
     */
    private String ambiguousTerm;

    /**
     * LLM이 판별한 사용자의 최종 의도입니다.
     * 예: "유리(GIRL·FRIEND)에 대한 정보 검색"
     */
    private String resolvedIntent;

    /**
     * 모호성이 해소되어 검색에 더 적합하도록 재작성된 쿼리입니다.
     * 예: "걸그룹 여자친구 유리"
     */
    private String rewrittenQuery;

    /**
     * 판별 결과에 대한 LLM의 자신감 수준입니다.
     * ( "low" | "medium" | "high" 또는 자유 텍스트 )
     */
    private String confidence;

    /**
     * 판별 결과에 대한 신뢰도 점수입니다. (0.0 ~ 1.0)
     */
    private Double score;

    /**
     * 이 판별 결과를 신뢰하고 재작성된 쿼리를 사용할지 결정하는 운영 기준 메서드입니다.
     *
     * @return true for a calibrated score of at least 0.65 or an exact positive confidence label
     */
    public boolean isConfident() {
        if (score != null) {
            return score >= 0.65;
        }
        if (confidence == null) {
            return false;
        }
        String c = confidence.trim().toLowerCase(Locale.ROOT);
        return switch (c) {
            case "high", "very high", "high confidence", "confident", "very confident", "sure" -> true;
            default -> false;
        };
    }


    /** ELECTRONICS, ANIMAL, REAL_ESTATE, DEV_TOPIC, EDUCATION, GAME, GENERAL 등 */
    private String detectedCategory;

    /** 메인 대상 객체 (예: "Galaxy Fold", "강아지 사료", "Spring Boot 프로젝트") */
    private String targetObject;

    /** 자유로운 key-value 속성들 (brand, action, color, price_range, framework, language 등) */
    private Map<String, String> attributes = java.util.Collections.emptyMap();

    /** GENERAL_SEARCH, SPECIFIC_ITEM, HOW_TO, DEBUGGING, OPINION … */
    private String queryIntent;


}
