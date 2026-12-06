package com.example.lms.service.rag.detector;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

class QueryRiskClassifierTest {

    @Test
    void everydayKoreanSubstringsDoNotFalseTriggerHighRisk() {
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("회의록을 요약해 줘", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("약 3분 걸려요", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("서비스 이용약관 핵심만 알려줘", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("파일 암호화 방법 설명해 줘", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("암묵적 타입 변환이 뭐야?", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("서버 장애 진단 방법", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("운영 진단 화면에서 뭘 확인해?", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("앱의 알림 옵션을 설명해 줘", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("Spring Boot 가상 스레드 설정 옵션", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("생일 선물 추천해 줘", null));
        assertEquals(RiskBand.NORMAL, QueryRiskClassifier.classify("선물 포장 옵션 보여 줘", null));
    }

    @Test
    void genuineMedicalLegalAndFinancialQueriesRemainHighRisk() {
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("이 약은 먹어도 돼?", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("이 약 3알 먹어도 돼?", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("약", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("회의록을 요약해 줘. 이 약은 먹어도 돼?", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("폐암이 걱정돼요", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("당뇨병을 진단받았어요", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("자가진단 키트 양성", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("콜옵션의 손익 구조", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("코스피200 선물은 어떻게 거래해?", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("옵션", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("문서 요약하고 이 약 3알 복용법 알려줘", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("암호화 정책과 폐암 진단 기준", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("서버 장애 진단과 골절 진단 기준을 알려줘", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("웹에서 비염 진단 기준 찾아줘", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("서버에서 비염 진단 기준 찾아줘", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("로그에서 축농증 진단 기록 찾아줘", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("수면 장애 진단 기준 알려줘", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("설정 화면에서 통화 옵션 헤지", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("생일날 구리 선물 매수 방법", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("알림 옵션 설정과 환율 옵션 헤지 전략", null));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("생일 선물 추천과 원유 선물 증거금 알려줘", null));
    }

    @Test
    void domainCodeCaseNormalizationAndHighRiskPrecedenceWork() {
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("오늘 일정 알려 줘", "MEDICINE"));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("절차 순서 알려 줘", "LEGAL"));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("포트폴리오 요약", "FINANCE"));
        assertEquals(RiskBand.LOW, QueryRiskClassifier.classify("원신 파티 조합 옵션을 알려 줘", "GAME"));
        assertEquals(RiskBand.HIGH, QueryRiskClassifier.classify("이 약 3알 먹어도 돼?", "GAME"));
    }
}
