---
{
  "sources": [
    {
      "path": "Start-RAG.bat",
      "sha12": "a390cb3c20f8"
    },
    {
      "path": "Verify-RAG.bat",
      "sha12": "47f419d31a32"
    },
    {
      "path": "main/java/com/example/lms/config/LangChainConfig.java",
      "sha12": "22f2eb0d43f1"
    },
    {
      "path": "main/java/com/example/lms/search/provider/HybridWebSearchProvider.java",
      "sha12": "da8337efa2ab"
    },
    {
      "path": "main/java/com/example/lms/service/NaverSearchService.java",
      "sha12": "3c415f212f61"
    },
    {
      "path": "main/java/com/example/lms/vector/EmbeddingFingerprint.java",
      "sha12": "7836a02ef63e"
    }
  ],
  "verified_at": "2026-10-11T14:11:43.671211+00:00",
  "owner_session": "repo-llm-wiki-doc-resume-20261011",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {},
  "previous_owner_session": "codex-graphrag-rerank-followup-02",
  "verification_scope": "Only changed LangChainConfig embedding selection and config-map ChatWorkflow settings/call boundaries were re-read; unrelated receipts remain historical. Product source change owner UNKNOWN; no runtime/provider/browser verification.",
  "source_change_owner": "UNKNOWN"
}
---
# 3질문 읽기량 비교

측정 대상은 실제로 읽은 선택적 소스 구간과 위키 index+해당 페이지의 Unicode 문자 수다. 대략 토큰은 chars/4로 계산한다. 전체 파일을 무작정 펼친 baseline이 아니다. source 탐색 비용, agent 호출 토큰, tokenizer 정확값, 지연과 blind LLM 정답률은 측정하지 않았다. 한국어 token 비율 차이로 이 값은 실제 토큰 비용과 다를 수 있다.

| 질문 | 소스 파일 수 | 소스 대략 토큰 | 위키 파일 수 | 위키 대략 토큰 | 답 근거 일치 |
|---|---:|---:|---:|---:|---|
| 임베딩 provider는 어디서 정해지나 | 3 | 2542 | 2 | 1364 | PASS (source-anchor cross-check) |
| 웹 검색이 0건일 때 무슨 일이 일어나나 | 4 | 2993 | 2 | 1301 | PASS (source-anchor cross-check) |
| 재시작 절차는 | 4 | 3766 | 2 | 1230 | PASS (source-anchor cross-check) |

- 임베딩 provider는 어디서 정해지나: LangChainConfig.embeddingModel → EmbeddingFingerprint.resolveProvider
- 웹 검색이 0건일 때 무슨 일이 일어나나: TRUE_ZERO일 때만 bounded 확장; 장애/비활성/starvation은 별도 분류
- 재시작 절차는: 기존 owned ForceRestart/DevWatch → Verify-RAG의 compile/served freshness 확인

답변 근거: embedding 선택은 `main/java/com/example/lms/config/LangChainConfig.java:216`, alias는 `main/java/com/example/lms/vector/EmbeddingFingerprint.java:74`; zero gate는 `main/java/com/example/lms/search/provider/HybridWebSearchProvider.java:395`, empty/starvation은 `main/java/com/example/lms/service/NaverSearchService.java:3783`; 재시작은 `Start-RAG.bat:20`, 검증은 `Verify-RAG.bat:28`이다. 각 위키 페이지가 같은 owner/분류/경계를 답하는지 소스 anchor로 확인했다.

측정 상세와 선택 구간은 작업대장 benchmark-measurement.json에 남겼다. 수치가 작아지지 않은 질문도 그대로 기록했다. 이 측정으로 실제 세션 전체의 비용 절감을 보증하지 않는다.

2026-10-11 외부 LangChainConfig 변경 뒤 provider locator/resolveProvider anchor를 다시 확인했다(`main/java/com/example/lms/config/LangChainConfig.java:216`, `main/java/com/example/lms/config/LangChainConfig.java:219`). 위 읽기량 숫자는 초기 측정의 historical 결과로 유지한다. 현재 소스의 읽기량 재측정은 NOT_RUN이며 위키 최신 hash를 새로운 절감 측정으로 세지 않는다.

2026-10-11 문서 후속: 현재 embedding switch에는 gateway 분기가 추가되어 있으며(`main/java/com/example/lms/config/LangChainConfig.java:240`), provider 결정 owner는 같은 embeddingModel → resolveProvider다. gateway 키/모델 검사는 `main/java/com/example/lms/config/LangChainConfig.java:243`, `main/java/com/example/lms/config/LangChainConfig.java:247`에서 확인했다. 초기 표의 임베딩 owner 답은 유지되지만 지원 provider 집합은 갱신된 embedding 페이지를 따른다. 초기 문자 수·근거 일치 PASS는 historical 측정이며 현재 tokenizer/비용/정답률 재측정 또는 provider 호출 PASS가 아니다. 제품 소스 변경 작성자는 UNKNOWN이다.

## 2026-10-23 scoped launcher source identity

Only the Start-RAG source hash above is refreshed for the reviewed BAT control-flow change. Current launcher calls are at Start-RAG.bat:31 and Start-RAG.bat:33; explicit browser values suppress the automatic default, ordinary /c retains human pause/browser intent, and failure logging precedes pause at Start-RAG.bat:40. Current SHA256: 5342e2df0c125f600c3e47030d4499947f45e5b70ffe22f584853a6f770eb264.

No reading-volume, token, latency, provider or live-runtime benchmark was rerun. All earlier quantitative results remain historical. The separate recorder/fixture contract results and full pins are in data/agent-handoff/codex-autonomy/bat-openbrowser-fix-r3-20261023-7af9c231/REPORT.md; those passes are not performance measurements. No unrelated source hash or old measurement was changed.

## 2026-10-23 launcher Boolean-guard source identity

Only the Start-RAG source hash is refreshed to a390cb3c20f8. Literal OpenBrowser Boolean syntax is explicitly rejected before the product executor; default/bare/headless behavior and the existing native command lines are preserved. This corrects the native File compatibility boundary described in the dated runtime-ops addendum. No benchmark quantity, tokenizer result, latency, provider result or live operation was remeasured. Evidence: data/agent-handoff/codex-autonomy/bat-browser-boolean-guard-r3-20261023-5c9e10ab/REPORT.md. Earlier measurements remain historical.
