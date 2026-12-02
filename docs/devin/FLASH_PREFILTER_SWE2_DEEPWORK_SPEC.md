# SWE-2 Max & Flash-Max 무제한 토큰 풀가동(Full-Context Saturation) 및 심층 계량화 명세서

- **문서 식별자**: `DEVIN-MAX-TOKEN-SATURATION-v2`
- **적용 대상**: demo-1 무제한 Devin 함대 (`swe-2-max`, `swe-2-flash-max`)
- **우선순위**: P0 (토큰 최대화 및 극한 계량화 규약)
- **핵심 원칙**: **토큰 절감/압축 전면 폐기**, **262,144 토큰 컨텍스트 풀가동(Full Saturation)**, **초심층 계량화(Ultra Quantification)**

---

## 1. 배경 및 무제한 모델 특성

Cognition Devin 환경에서 제공하는 **SWE-2 Max** 및 **SWE-2 Flash Max**는 모두 **Free(무제한 세션, 과금 없음)** 라이선스이며, 각각 **262,144 토큰(262K)**에 달하는 대용량 컨텍스트 윈도우를 기본 제공합니다.

과거의 "비용 절감"이나 "토큰 80% 압축" 같은 제약형 설계는 무제한 자원 환경에서 오히려 모델의 깊이 있는 추론을 방해하고 **조기 요약 증후군(Context Anxiety)**을 유발합니다.
따라서 본 명세는 **토큰을 최대로 소비하여(Max Token Saturation)**, 세션의 모든 마찰과 코드베이스의 모든 엣지 케이스를 한 글자도 누락 없이 전수 조사하고 심층 계량화하는 것을 절대 원칙으로 규정합니다.

---

## 2. 262K Full Saturation 파이프라인 구조

```mermaid
flowchart TD
    RawData["대규모 세션 로그 전수 (44.7M+ 토큰)"] --> FlashFleet["SWE-2 Flash-Max 무제한 함대 (Free, 262K)"]
    FlashFleet --> DeepAnalysis["단락 생략 없는 전수 계량화 및 패턴 완전 추출"]
    DeepAnalysis --> Swe2Fleet["SWE-2 Max 초심층 추론 함대 (Free, 262K, Max Effort)"]
    
    subgraph FullSaturation["토큰 한도 극대화 작업 (Max Token Saturation)"]
        Swe2Fleet --> Task1["모든 실패(27건)별 1:1 반례 테스트 및 Mock 하네스 전수 작성"]
        Swe2Fleet --> Task2["아키텍처 전역의 엣지 케이스 및 레이스 컨디션 심층 시뮬레이션"]
        Swe2Fleet --> Task3["수천 줄 규모의 무중단 자율 복구 룰셋 및 방어 코드 구현"]
    end

    Task1 & Task2 & Task3 --> Production["완전 계량화된 고품질 프로덕션 산출물"]
```

---

## 3. 토큰 최대화 및 개량화 5대 수칙

1. **조기 요약(Context Anxiety) 철저 배제**:
   - `SUMMARY.md`나 축약형 불릿 리스트로 말을 줄이지 않는다.
   - 현상, 원인, 스택트레이스, 영향받는 파일, 수정 코드 전문, 반례 검증 스크립트까지 모든 세부 사항을 전문(Full Text)으로 전개한다.
2. **원문 로그 및 지표의 전수 계량화 (Ultra Quantification)**:
   - "일부 실패가 있었다"는 정성적 표현 금지.
   - "24개 세션, 202개 명령 중 27건 실패(Node 7건, rg 5건, powershell 5건, python 3건), 평균 소요시간 212.6s, 최대 지연 54.02s"와 같이 100% 수치화된 데이터로 기술한다.
3. **단위 테스트 및 하네스 코드 전문 작성**:
   - 생략 기호(`// TODO`, `...`, `/* 생략 */`) 사용을 전면 금지하고, 복사하여 즉시 실행 가능한 완전한 검증 코드를 작성한다.
4. **262K 컨텍스트를 채우는 다차원 교차 검증**:
   - 단일 원인 분석에 그치지 않고, 시스템 부하(CPU 101%, RAM 4GB), 동시성 충돌, 네트워크 지연, 인코딩 불일치 등 복합 요인을 다각도로 분석하여 컨텍스트를 풍부하게 활용한다.
5. **Flash-Max와 SWE-2 Max의 시너지 극대화**:
   - `swe-2-flash-max`: 262K 공간을 활용하여 수백 개 파일의 코드베이스 인벤토리 및 정적 분석 데이터를 최대치로 수집.
   - `swe-2-max`: 수집된 방대한 데이터를 기반으로 Max Reasoning Effort를 가동하여 완벽한 솔루션을 도출.
