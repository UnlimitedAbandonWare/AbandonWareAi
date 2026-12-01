---
{
  "sources": [
    {
      "path": "scripts/envboot/doctor.py",
      "sha12": "0bb3aae13ea8"
    },
    {
      "path": "configs/envboot.yaml",
      "sha12": "e3bcfad03e49"
    },
    {
      "path": "scripts/agent_preflight.py",
      "sha12": "bb5563210f83"
    },
    {
      "path": "scripts/test_envboot_doctor.py",
      "sha12": "b3aa791e5d1c"
    },
    {
      "path": "scripts/test_agent_preflight.py",
      "sha12": "079bbd453de9"
    },
    {
      "path": "scripts/agent_session_watch.py",
      "sha12": "905940cf6704"
    }
  ],
  "verified_at": "2026-10-11T04:23:29.307242+00:00",
  "owner_session": "envboot-completion-audit-20261011-dd939fbe",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {
    "envboot.inventory_count": 49,
    "envboot.python_minimum": "3.9"
  },
  "auto10Integration": {
    "checkedAtUtc": "2026-10-31T02:18:35.918824+00:00",
    "ownerSession": "sol-auto10-integration-r1-4f980105",
    "scope": "Only auto10 source entries, relevant preflight anchor, and appended installed-state section; earlier unrelated facts/dates retain historical scope",
    "sourceApplied": 5,
    "sourceRetainedIdentical": 2,
    "candidateEvidence": "scratch/sol-auto10-20261031/integration-r1/CANDIDATE-ACCEPTANCE.json",
    "installedEvidence": "scratch/sol-auto10-20261031/integration-r1/INSTALLED-ACCEPTANCE.json",
    "runtime": "NOT_RUN",
    "operationalServicesStarted": 0,
    "historicalProcedureFailure": "retained; product acceptance does not offset prior helper-view failure"
  }
}
---
# 환경 bootstrap 진입점

환경 상태 점검은 `scripts/envboot/doctor.py:408`의 CLI에서 시작한다.
`check`, `fix`, `report` 모두 `configs/envboot.yaml:1`의 필요 목록을 읽고
`scripts/envboot/doctor.py:382`의 collect를 사용한다. 목록의 JSON 형식은
YAML 1.2 부분집합이며 별도 YAML package 없이 bootstrap한다.

`scripts/agent_preflight.py:397`는 기존 결과에 WARN 모드 envboot subprocess
결과를 추가한다. 5초 timeout과 기존 return 계약을 보존한다. 없는 doctor와
실패한 doctor를 성공으로 합산하지 않는 회귀는 `scripts/test_agent_preflight.py:1`에 있다.

`scripts/envboot/doctor.py:48`는 요청 경로와 resolved root-relative 경로 모두에서
비밀 경로를 차단한다. `scripts/envboot/doctor.py:30`의 버전 명령 allowlist는
manifest를 임의 shell 실행기로 사용하지 못하게 한다. 모의 링크가 `.secrets`를
가리키거나 수리 폴더를 바꾸는 반례는 `scripts/test_envboot_doctor.py:249`에 있다.

`scripts/envboot/doctor.py:224`의 probe는 버전·파일 계약·환경 이름·loopback
HTTP·포트·TLS·lease/live-test 메타데이터를 구별한다. provider 자격 증명은
기본 NOT_RUN이며 이름 존재는 유효성의 증거가 아니다.
`scripts/envboot/doctor.py:140`의 명시적 credential opt-in은 기존 apikit HTTP/분류와
Process credential 이름만 재사용하며 제공자당 metadata GET 한 번에 제한된다.
OpenAI/Gemini 모델 목록과 Gateway credits만 지원하고 Gateway 게이트/ledger를 보존한다.
Naver/Brave는 쿼터를 사용하는 검색이므로 이 경로에서도 NOT_RUN이다.
401/403은 BLOCKER이고 ledger 오류로 덮어쓰지 않으며 dummy는 전송하지 않는다.
반례 회귀는 `scripts/test_envboot_doctor.py:184`와 `scripts/test_envboot_doctor.py:200`에 있다.
TCP 연결과 모델 목록도
서비스 인증이나 실제 생성의 증거가 아니다.

`scripts/envboot/doctor.py:362`의 fix는 var/envboot 생성과 명시적 bounded
uv tool 설치만 제공한다. 출력과 예산, 수동 복구 명령은
[환경 doctor 규칙](../agents-rules/DEMO1-ENV-BOOTSTRAP.md)에 있다.
제품 Java/resources, Caddy, 인증 정책을 변경하는 경로는 없다.

84개 관련 Python 테스트와 Java compile 관찰, 추가 규격/CI 감사는
[완료 감사 보고서](../codex/ENVBOOT_COMPLETION_AUDIT_20261011.md)에 있다.
초기 PC check/report/fast/TLS, 브라우저 보조 관찰,
외부 규격 확인과 미검증 항목은
[이번 작업의 증거](../../data/agent-handoff/codex-autonomy/codex-env-bootstrap-20261011/EVIDENCE.md)에 따로 기록한다.
이 페이지의 hash/line 검증은 제품 build/runtime 또는 provider 성공을 뜻하지 않는다.


## 2026-10-31 auto10 installed offline caller

`scripts/agent_preflight.py:319` accepts explicit offline-readonly collection and `scripts/agent_preflight.py:327` selects bus status. The installed `scripts/agent_session_watch.py:768` forwards --offline-readonly only for no-server diagnostics. The with-server selection retains the standard initialization request and debug status. Native installed-script tests used synthetic service/lease fixtures: start requests were 0/1 and seven failure fields plus goalSwitch skipped remained visible; actual operational services started were 0. No real session discovery or status/reclaim test was added. Source integration and native local CLI checks passed; application runtime/18180 remain NOT_RUN.
