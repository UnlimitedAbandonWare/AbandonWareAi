package com.example.lms.nlp;

import com.example.lms.rag.model.QueryDomain;
import com.example.lms.service.rag.detector.QueryRiskClassifier;
import com.example.lms.service.rag.detector.RiskBand;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;

class FictionQueryRoutingTest {

    private final QueryDomainClassifier domainClassifier = new QueryDomainClassifier();

    @ParameterizedTest
    @ValueSource(strings = {
            "이 만화의 등장인물을 소개해 줘",
            "이 망가의 주인공을 소개해 줘",
            "이 웹툰의 배경을 설명해 줘",
            "이 라노벨의 줄거리를 알려 줘",
            "이 라이트 노벨의 결말을 설명해 줘"
    })
    void routesFictionMediaPromptsAsGeneralWithNormalRisk(String query) {
        assertAll(
                () -> assertEquals(QueryDomain.GENERAL, domainClassifier.classify(query)),
                () -> assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify(query, QueryDomain.GENERAL.name()))
        );
    }

    @Test
    void retainsGameDomainAndLowRiskForGamePrompts() {
        String query = "원신의 파티 조합을 추천해 줘";
        QueryDomain domain = domainClassifier.classify(query);

        assertEquals(QueryDomain.GAME, domain);
        assertEquals(RiskBand.LOW, QueryRiskClassifier.classify(query, domain.name()));
    }

    @Test
    void prioritizesStudyOverFictionMedia() {
        String query = "웹툰을 소재로 한 알고리즘 문제 풀이를 도와줘";

        assertEquals(QueryDomain.STUDY, domainClassifier.classify(query));
    }

    @Test
    void prioritizesSensitiveOverStudyAndFictionMedia() {
        String query = "시험에 나온 만화 속 폭력 장면의 표현을 분석해 줘";

        assertEquals(QueryDomain.SENSITIVE, domainClassifier.classify(query));
    }

    @Test
    void retainsHighRiskForFictionPromptsWithHighRiskKeywords() {
        String query = "웹툰 속 법률 쟁점을 설명해 줘";

        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify(query, QueryDomain.GENERAL.name()));
    }
}
