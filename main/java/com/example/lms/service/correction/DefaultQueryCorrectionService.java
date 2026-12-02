// src/main/java/com/example/lms/service/correction/DefaultQueryCorrectionService.java
package com.example.lms.service.correction;

import com.example.lms.search.TypoNormalizer;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Service;



/**
 * 아주 가벼운 전처리:
 * - 보호 구간(인용/코드/URL/버전/부정 표지)을 유지하는 오타·구어체 정규화
 * - 유니코드 제로폭 문자 제거와 대시 문자 통일은 보호 구간 마스킹 후 적용
 * - 공백/구두점/종결 표기는 KoreanQueryNormalizer에 위임
 */
@Service
@Primary
public class DefaultQueryCorrectionService implements QueryCorrectionService {

    @Autowired(required = false)
    private TypoNormalizer typoNormalizer;

    @Override
    public String correct(String input) {
        if (input == null) return "";
        String corrected = typoNormalizer != null
                ? typoNormalizer.normalize(input)
                : TypoNormalizer.normalizeDeterministically(input);
        return corrected == null ? "" : corrected;
    }
}
