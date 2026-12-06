package com.example.lms.service;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

class DeterministicLiteralAnswersTest {

    @Test
    void answersStandaloneKoreanSubtractionWithOnlyTheNumber() {
        assertEquals("13", DeterministicLiteralAnswers.numberOnlyArithmetic(
                "20에서 7을 빼면 얼마인가요? 숫자만 답해주세요."));
        assertEquals("-13", DeterministicLiteralAnswers.numberOnlyArithmetic(
                "7에서 20을 빼면 얼마입니까? 숫자만 답해 주세요."));
    }

    @Test
    void doesNotTakeOverCompoundQuestionsOrIdentifiers() {
        assertNull(DeterministicLiteralAnswers.numberOnlyArithmetic(
                "20에서 7을 빼면 얼마인가요? 숫자만 답해주세요. 그리고 출처를 찾아줘."));
        assertNull(DeterministicLiteralAnswers.numberOnlyArithmetic(
                "제품 X20에서 7을 빼면 얼마인가요? 숫자만 답해주세요."));
    }

    @Test
    void preservesExistingAdditionAndMultiplication() {
        assertEquals("27", DeterministicLiteralAnswers.numberOnlyArithmetic("20 + 7"));
        assertEquals("140", DeterministicLiteralAnswers.numberOnlyArithmetic("What is 20 * 7? Number only."));
    }

    @Test
    void answersCompactKoreanSubtractionWithOnlyTheNumber() {
        assertEquals("13", DeterministicLiteralAnswers.numberOnlyArithmetic(
                "20에서 7을 빼면? 숫자만"));
        assertEquals("-13", DeterministicLiteralAnswers.numberOnlyArithmetic(
                "7에서 20을 빼면? 숫자만"));
    }

    @Test
    void rejectsCompactSubtractionFollowedBySearchOrSecondTask() {
        assertNull(DeterministicLiteralAnswers.numberOnlyArithmetic(
                "20에서 7을 빼면? 숫자만. 그리고 출처를 검색해줘."));
        assertNull(DeterministicLiteralAnswers.numberOnlyArithmetic(
                "20에서 7을 빼면? 숫자만. 그리고 3 + 4도 계산해줘."));
    }
}
