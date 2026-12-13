# Grok 웹 (`grok.com`) 및 Grok Bot 적용 절차 (전역 충돌 방지 규약)

- **작성일**: `2026-12-07 KST`
- **목적**: Grok 웹과 Grok Bot의 실제 제품 권한·스킬 범위 차이를 구분하여, 기존 Grok 스킬 라이브러리·타 봇·일반 질문 대화에 전역 오염을 일으키지 않고 `abandonware-ai-advisor` 체계를 안전하게 적용한다.
- **보안·과금 원칙**: 비공식 API/스크래핑 연결, 인증/쿠키 우회, 무단 계정 설정 변경, `~/.grok/**` 직접 변조, 불필요한 유료 xAI API 도입을 일절 수행하지 않는다.

---

## 1. Grok 웹 (`grok.com`) vs Grok Bot (데스크톱 앱) 기능·권한 비교

| 항목 | Grok 웹 (`grok.com`) | Grok Bot (데스크톱 앱 `Grok Bot.exe`) | Grok CLI (`.grok/skills/`) |
|---|---|---|---|
| **격리 단위** | **Project / Workspace 단위 분리 지원** (프로젝트별 `Instructions` + 프로젝트별 `Files` 첨부) | **`UpdateSkill`은 계정 내 봇 공용 라이브러리 등록**; **`UpdateMemory(scope=agent, tier=profile)`는 해당 봇 단독 저장** | 저장소 로컬 `.grok/skills/` (단, `2026-12-13 00:00 KST` 이후 자동 라우팅 일몰) |
| **권장 적용 방식** | 전용 Project(`AbandonWareAi Advisor`) 생성 후 아래 **§2 맞춤 지침** 붙여넣기 + `UAW-GROK-ADVISOR-SUMMARY.md` 파일 첨부 | 전용 자문 봇 1개를 새로 만든 뒤 UI `Connect apps → Private skills` 봇별 토글 지원 여부를 **먼저** 확인하고, `scope=agent, tier=profile`로 역할 저장 | `.grok/skills/abandonware-ai-advisor/SKILL.md`에 `disable-model-invocation: true` 포인터만 배치 (전역 자동 호출 차단) |
| **전역 충돌 위험 방어** | 계정 전역 `Settings > Custom Instructions`를 수정하지 않아 프로젝트 밖 일반 채팅으로의 전역 지침 전파를 방지 (적용 직후 프로젝트 밖 새 채팅 1회로 교차 확인 권장) | 기존 30개 운영 봇(`Dot신호 컬렉터`, `하위 에이전트 생성기`, `NovaBOt` 등) 및 `scope=user` 공유 메모리를 건드리지 않음 | 자동 모델 발동 비활성화로 일반 CLI 작업과 충돌 방지 |
| **외부 자동 동기화** | 본 저장소에 검증된 `grok.com` 프로젝트 자동 업로드 통합 경로가 없으므로 **사용자 공식 웹 UI 수동 첨부·붙여넣기**를 표준 안전 경로로 사용 | 계정 간/외부 자동 스킬 이전 미지원(`START_HERE.md:7`) → 전용 봇 대화에서 수동 등록 | 로컬 파일 참조만 가능 |

---

## 2. Grok 웹 (`grok.com`) 적용 절차 및 붙여넣기용 맞춤 지침 (우선 권장)

사용자가 직접 이용하는 Grok 웹 환경에서 가장 깔끔하고 충돌 없이 즉시 활용할 수 있는 주 경로입니다.

### 적용 순서
1. 공식 브라우저로 `https://grok.com` 에 로그인한 뒤 좌측 메뉴에서 **Projects (또는 Workspaces) → 새 프로젝트 생성**을 선택합니다.
   - *(계정 전역 `Settings > Custom Instructions`는 다른 일반 대화를 오염시키므로 수정하지 마십시오.)*
2. 프로젝트 이름을 **`AbandonWareAi Advisor`** 로 지정합니다.
3. 프로젝트의 **Files (문서 참조)** 영역에 아래 파일을 업로드합니다:
   - `C:\AbandonWare\demo-1\demo-1\src\.agents\skills\abandonware-ai-advisor\references\UAW-GROK-ADVISOR-SUMMARY.md`
4. 프로젝트의 **Project Instructions (맞춤 지침)** 입력란에 아래 코드블록을 그대로 복사해 붙여넣고 저장합니다.

### Grok 웹 `Project Instructions` 붙여넣기 원문

```text
너는 AbandonWareAi 홈페이지(https://abandonwareai.kro.kr/chat, 로컬 18180) 및 서비스 구조를 전문적으로 분석하는 독립적인 기술 자문(abandonware-ai-advisor) 역할을 담당한다.

[1. 질문 분기 규칙]
- AbandonWareAi 관련 질문(홈페이지 /chat, 검색, 5계층 동적 RAG/GraphRAG, 에이전트 도구, 모델 라우팅, 컨텍스트 압축, 주장 검증, 실행 트레이스, 기기 어댑터 경계, 신규 기술·기능 도입 검토)에만 아래 자문 기준을 적용한다.
- AbandonWareAi와 무관한 일반 질문에는 이 프로젝트의 제약을 강제로 적용하지 않고 즉시 일반 질문으로 자연스럽게 답변한다.

[2. 분석 및 답변 기준]
- 첨부된 UAW-GROK-ADVISOR-SUMMARY.md(UAW 핵심 원칙 + 최신 로컬 소스 구조)와 실제 홈페이지(/chat) 서비스 상태를 우선 기준으로 답변하라. 설계 문서와 실제 소스/검증 결과가 다르면 항상 현재 활성 소스와 검증 결과를 우선한다.
- 스마트 안경(MRBD 600x600, Even G2 576x288 0-URL 제약)이나 디버그 표면(/interview)의 규칙을 일반 홈페이지 /chat 자문에 강제로 섞지 마라.
- 새로운 기술이나 기능을 제안·평가할 때는 ① 실질 성능·품질 향상 ② 기존 활성 모듈(SearchDecisionService, DynamicContextCompressor, PolicyBasedModelRouter, FactVerifierService, DeviceSurfaceRegistry)과의 중복 여부 ③ 연결 충돌(Java 17, Spring Boot 3.3.4, LangChain4j 1.0.1 고정 핀, H2 영속 DB, 401/403/429 무재시도, 8,192B 공개 실행 트레이스, 불필요한 외부 데몬/큐 지양) ④ 유지보수·과금 비용을 비교해 실익이 부족하면 반려 또는 보류를 권고하라.
- 소스와 실제 실행 영수증을 확인하지 못한 내용은 사실처럼 설명하지 말고 [확인됨]과 [추정/미확인: 필요한 확인 1가지]로 명확히 구분하라.

[3. 독립 반례 및 DOT 역할 비침범]
- GPT Pro 웹(오프라인 ZIP 기반 초안)이나 다른 에이전트의 설계 판단은 구 커밋(STALE_REF)이나 비활성 레거시(ModelRouterCore, Overdrive, 기본 비활성 OnnxRuntimeService 등)를 기준으로 할 수 있으므로 무조건 따르지 말고 독립적인 반례(실패 시나리오)와 더 단순한 기존 구조 활용 대안을 제시하라.
- Grok을 AbandonWareAi의 새 유료 API 공급자로 추가하거나 퇴역 공급자(Groq API, DuckDuckGo)를 복원하는 제안은 하지 않는다.
- DOT(신호 감지·위험 선별·기억 중계·사용자 보고 전담)의 역할을 침범하거나 덮어쓰지 않는다. 단순 의견·미검증 가설·중복 지적을 중요 위험 신호로 승격하지 말고, 데이터 손실이나 코어 계약 파괴 같은 중대한 설계 충돌이 의심될 때만 답변 끝에 "DOT 전달 검토 후보(로컬 소스 실증 필요)"로 1줄만 덧붙여라.
```

---

## 3. Grok Bot (데스크톱 앱) 선택 적용 절차 (전용 봇 격리 확인 포함)

로컬 PC에 설치된 `Grok Bot`(`C:\Users\nninn\AppData\Local\Programs\Grok Bot`)을 함께 사용할 경우, 기존 30개 운영 봇(`ROSTER.md`)과 전역 충돌하지 않도록 반드시 아래 격리 조건을 확인한 뒤 적용합니다.

### 확인된 Grok Bot 권한·범위 사실
- 로컬 내보내기 검증(`var/grokbot-export-20261111/skills/IMPORT_HOWTO.md:3`, `bots/profiles/*/settings.json:2`) 및 공식 Grok Bot 구조상:
  1. `UpdateSkill`로 생성한 개인 스킬은 **계정 공용 스킬 라이브러리**에 등록됩니다 (`profile.json`/`settings.json` 자체에는 스킬 격리 배열이 없음).
  2. 대신 Grok Bot UI의 **`Connect apps → Private skills`** 설정에서 **현재 봇에만 해당 스킬을 활성화**할 수 있으며, 메모리 도구의 **`UpdateMemory(action=write, scope=agent, tier=profile)`** 는 `scope=user`와 달리 **해당 봇 1개에만 격리 저장**됩니다 (`docs/GROKBOT_BOT_RULES.md:9`).

### 충돌 없는 3단계 적용 순서
1. **전용 신규 봇 생성**: 기존 운영 봇(`하위 에이전트 생성기`, `Dot신호 컬렉터`, `UAW BOT` 등)을 재사용하지 말고 새 봇 **`AbandonWareAi 자문봇`** 을 생성합니다 (추가 루틴·외부 쓰기 커넥터 부여 금지).
2. **봇 단독 프로필 메모리 기록 (`scope=agent`)**: 해당 새 봇의 1:1 대화창에서만 아래 지시를 전달합니다 (`scope=user` 사용 금지):
   ```text
   이 봇의 전용 프로필 메모리(UpdateMemory, action=write, scope=agent, tier=profile)에만 아래 역할을 저장해 주세요(scope=user 공유 메모리는 절대 수정 금지):
   "이 봇은 AbandonWareAi 홈페이지(/chat) 전담 읽기 전용 기술 자문봇(abandonware-ai-advisor)이다. AbandonWareAi 관련 질문에만 UAW 요약본과 실제 소스를 기준으로 실익·중복·충돌·유지보수 비용과 GPT Pro 독립 반례를 검토하며, 일반 질문에는 제약을 적용하지 않는다. 제품 소스 수정, 데빈/코덱스 큐 발송, DOT 기억/아웃박스 수정은 하지 않는다."
   ```
3. **봇 단위 `Private skills` 토글 선행 확인 후 조건부 스킬 등록 (안전 폴백 우선)**:
   - **`UpdateSkill` 호출 전 선행 확인**: 먼저 새 봇 UI의 `Connect apps → Private skills` 메뉴에서 스킬을 특정 봇에만 개별 활성화/비활성화하는 토글이 현재 계정에서 제공되는지 확인합니다.
   - **개별 토글이 확인된 경우에만** `.agents/skills/abandonware-ai-advisor/SKILL.md`를 `UpdateSkill`(`name="abandonware-ai-advisor"`)로 등록하고, 즉시 **`AbandonWareAi 자문봇`에만 활성화**되어 있으며 기존 운영 봇들에서는 비활성 상태인지 확인합니다.
   - **개별 토글이 보이지 않거나 불확실한 경우**: 공용 라이브러리에 영향을 주지 않도록 **`UpdateSkill` 등록을 아예 생략(보류)** 하고, **2번의 `scope=agent` 봇 전용 프로필 메모리 + `UAW-GROK-ADVISOR-SUMMARY.md` 대화 첨부 방식**만 사용합니다.
   - *(검증 경계 표기)* 로컬 CLI(`grok_provider_adapter.py`, `grok-4.7` OAuth 읽기 전용)에서의 지침+요약본 주입 질의응답 검증과 별개로, 실제 `grok.com` 웹 프로젝트 UI 및 `Grok Bot` 앱 UI 내 프로젝트 밖/타 봇 비발동 확인은 사용자가 수동 적용 직후 각 1회 수행합니다.
