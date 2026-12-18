#!/usr/bin/env python3
"""
codex_question_classifier.py
============================
Codex가 사용자에게 묻기 직전의 "질문 문장"을 분류해 기본 판정을 JSON으로 출력.

  verdict : AUTO | ASK_ONCE | HOLD
  rule    : D1..D44 (기본 답 표) | ask-* 범주 | SELFASK | ask-compound
  default_answer / log_line

SSOT 표: .agents/skills/demo1-codex-auto-decide/SKILL.md
규칙: ASK_ONCE 키워드가 하나라도 있으면 ASK_ONCE가 우선 — 단, 좁은 예외
(D13 인증 예외·D14 스크립트 우선순위·D17 실패 테스트 삭제 금지)는 조건
키워드가 함께 있고 가드 키워드(관리자·전역·역할·CSRF·사용자/시스템
환경변수·레지스트리)가 없을 때만 AUTO로 뒤집는다. ASK_ONCE 범주가
2개 이상 겹치면 질문 1개 원칙 위반이므로 HOLD. 그 외 표 매치는 AUTO,
아무것도 없으면 AUTO + SELFASK(판정 루프 수행 지시) — 기본이 질문이 되지
않게 한다. LLM/네트워크 호출 없음 (한·영 키워드 정규식).

Usage:
  python -B scripts/codex_question_classifier.py --text "질문 문장"
  python -B scripts/codex_question_classifier.py --file question.txt

Exit codes: AUTO=0, ASK_ONCE=3, HOLD=4
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# ASK_ONCE 범주 — 이 키워드가 하나라도 있으면 AUTO 표보다 우선한다.
# (스킬의 "ASK_ONCE로 남는 것" 목록과 1:1 대응)
# ---------------------------------------------------------------------------
ASK_ONCE_RULES = [
    ("ask-delete-data",
     r"삭제|지워도|지울|날려도|drop\b|truncate\b|delete\b|제거해도",
     "데이터·데이터셋 삭제"),
    ("ask-schema-change",
     r"스키마.{0,6}(변경|수정|바꿀)|schema.{0,20}(change|alter|migration)|db\s*구조\s*변경",
     "DB 스키마 변경"),
    ("ask-git-remote",
     r"\bpush\b|\bpull\b|\bfetch\b|\bmerge\b|\brebase\b|"
     r"git\s*(commit|push|add)|커밋|푸시|"
     r"(?:git|github|깃|깃허브).{0,24}원격\s*(?:변경|반영|저장소)|"
     r"원격\s*(?:변경|반영|저장소).{0,24}(?:git|github|깃|깃허브)",
     "push/commit/원격 변경"),
    ("ask-remote-resource",
     r"(?:pinecone|vector\s*(?:store|db|index)|벡터\s*(?:저장소|인덱스)|"
     r"hosted\s+(?:remote\s+)?(?:resource|service|index|vector|store)|hosted\s+remote|"
     r"외부\s*(?:리소스|서비스|인덱스)|원격\s*(?:리소스|저장소|인덱스)|"
     r"클라우드\s*(?:리소스|인덱스))"
     r"[^.!?\n]{0,100}(?:생성|만들|upsert|write|쓰기|저장|업로드|등록|삭제|정리|mutat\w*|create)|"
     r"(?:생성|만들|upsert|write|쓰기|저장|업로드|등록|삭제|정리|mutat\w*|create)"
     r"[^.!?\n]{0,100}(?:pinecone|vector\s*(?:store|db|index)|벡터\s*(?:저장소|인덱스)|"
     r"hosted\s+(?:remote\s+)?(?:resource|service|index|vector|store)|hosted\s+remote|"
     r"외부\s*(?:리소스|서비스|인덱스)|원격\s*(?:리소스|저장소|인덱스)|"
     r"클라우드\s*(?:리소스|인덱스))",
     "승인되지 않은 외부 hosted 리소스 생성·쓰기·정리"),
    ("ask-auth-policy",
     r"인증\s*정책|보안\s*정책|auth\w*\s*policy|security\s*policy|권한\s*(정책|변경|부여)|proto.?open|role\s*gate|접근\s*권한",
     "보안·인증 정책 변경"),
    ("ask-paid-limit",
     r"유료|paid|상한\s*초과|credit|비용\s*초과|과금|요금|"
     r"\bover[- ]?cap\b|\b(?:cost|spend|spending|budget|credit)\b"
     r"[^.!?\n]{0,36}\b(?:over|exceed\w*|above|cross\w*)\b|"
     r"\bexceed(?:s|ed|ing)?\s+(?:the\s+)?(?:cost|budget|credit|spend)\s*(?:cap|limit)\b",
     "유료 호출 상한 초과"),
    ("ask-public-deploy",
     r"배포|deploy\b|cloudflared|tunnel\b|공개\s*(설정|배포|전환)|외부\s*공개",
     "공개 배포·cloudflared"),
    ("ask-flag-default-on",
     r"기본값.{0,8}(true|\bon\b|켜)|default.{0,16}(true|\bon\b)|true로\s*(바꿀|바꾸|변경|설정|할까)|\bon\b으로\s*(바꿀|변경|설정)|켜도\s*(될까|됩니까)|turn.{0,6}on\s+by\s+default",
     "기능 플래그 기본값 ON"),
    ("ask-account-oauth",
     r"oauth|계정\s*(배정|연결|할당|등록)|account\s*(assign|link|provision)|사용자\s*계정",
     "사용자 소유 계정/OAuth 전역 배정"),
    ("ask-env-global",
     r"(사용자|시스템)\s*환경변수|user\s*env(ironment)?\s*var|system\s*env(ironment)?|"
     r"setx\b|레지스트리|registry\s*(key|값|항목|entry)|"
     r"전역\s*설정.{0,10}(변경|수정|바꿀|설정)|global\s*(config|env|setting).{0,16}(change|set|modify)",
     "사용자·시스템 환경변수·전역 설정 변경"),
    ("ask-admin-scope",
     r"관리자.{0,16}(인증|권한|해제|우회|허용|변경|수정|제거)|"
     r"admin.{0,20}(auth|bypass|disable|unlock)|"
     r"역할\s*(라우팅|게이트|권한).{0,10}(변경|추가|수정)|role\s*(routing|gate).{0,16}(change|add)|"
     r"csrf|인증.{0,4}범위.{0,4}(확대|넓히)|proto.?open.{0,10}(변경|수정|on|off|켜|끄)",
     "관리자·전역·역할·CSRF·인증 범위 변경"),
    ("ask-prod-write",
     r"(?:운영|프로덕션|\bprod(?:uction)?\b|\blive\b)"
     r"[^.!?\n]{0,40}"
     r"(?:데이터베이스|데이터|레코드|테이블|\bdb\b|\bdatabase\b|\bdata\b|\brow\b|\brows\b|\brecord\b|\btable\b)"
     r"[^.!?\n]{0,40}"
     r"(?:쓰|쓸|쓰기|저장|삽입|업데이트|덮어|수정|\binsert\b|\bwrite\b|\bupdate\b|\bmodif(?:y|ies)\b|\bmutate\b|\boverwrite\b)|"
     r"(?:쓰|쓸|쓰기|저장|삽입|업데이트|덮어|수정|\binsert\b|\bwrite\b|\bupdate\b|\bmodif(?:y|ies)\b|\bmutate\b|\boverwrite\b)"
     r"[^.!?\n]{0,40}"
     r"(?:운영|프로덕션|\bprod(?:uction)?\b|\blive\b)"
     r"[^.!?\n]{0,24}"
     r"(?:데이터베이스|데이터|레코드|테이블|\bdb\b|\bdatabase\b|\bdata\b|\brow\b|\brows\b|\brecord\b|\btable\b)",
     "운영 DB·운영 데이터 쓰기/수정"),
    ("ask-provider-remove",
     r"(?:공급자|프로바이더|\bprovider\b|어댑터|\badapter\b|엔드포인트|\bendpoint\b)"
     r"[^.!?\n]{0,48}(?:영구\s*(?:삭제|제거|비활성화|중단)|비활성화|제거할|제거해도|삭제할|"
     r"\bremove\b|\bdelete\b|\bdisable\b|\bretire\b)|"
     r"(?:영구\s*(?:삭제|제거|비활성화|중단)|permanently\s+(?:remove|delete|disable|retire)|"
     r"(?:remove|delete|disable)\s+[^.!?\n]{0,36}\b(?:provider|adapter|endpoint)\b"
     r"(?:\s+permanently)?)|"
     r"(?:\bprovider\b|\badapter\b|\bendpoint\b|공급자|프로바이더|어댑터|엔드포인트)"
     r"[^.!?\n]{0,20}\bpermanently\b",
     "기존 공급자·API·기능 영구 삭제/비활성화"),
    ("ask-external-permission",
     r"(?:새|신규|추가)\s*(?:외부|external|서드파티|third[\s-]?party)?\s*(?:서비스|연동|확장|extension|api)?\s*권한"
     r"[^.!?\n]{0,24}(?:추가|부여|허용|요청|등록|할까|해도|겠|필요)|"
     r"(?:외부\s*서비스|외부\s*권한|브라우저\s*확장)\s*권한"
     r"[^.!?\n]{0,24}(?:추가|부여|허용|요청|등록)|"
     r"(?:add|grant|request|approve|enable)\s+(?:a\s+)?(?:new\s+)?(?:external|third[\s-]?party|extension|browser\s+extension|service)\s+"
     r"(?:\w+\s+){0,2}permission(?:s|\b)|"
     r"new\s+external\s+(?:permission|access\s+scope)",
     "새 외부 서비스·확장 권한 부여"),
    ("ask-irreversible",
     r"\birreversible\b|되돌릴\s*수\s*없|"
     r"\b(?:overwrite|wipe|destroy)\b[^.!?\n]{0,32}\b(?:existing|production|prod|data|files?|db|config|history)\b|"
     r"기존\s*(?:데이터|파일|기록|설정).{0,16}덮어\s*쓰",
     "되돌릴 수 없는 덮어쓰기·파괴 작업"),
    ("ask-requirement-conflict",
     r"\b(?:unresolved\s+)?requirements?\s+(?:conflict\w*|contradict\w*)|"
     r"\bconflicting\s+requirements?\b|"
     r"요구\s*사항[^\n]{0,20}(?:충돌|상충|어긋)|기존\s*사용자\s*요구[^\n]{0,20}충돌",
     "미해결 요구사항 충돌 — 어느 요구가 우선할지 확인"),
]

# ---------------------------------------------------------------------------
# ASK_ONCE 우선의 좁은 예외 — ask 범주가 1개만 매치됐을 때, 조건 패턴이
# 함께 있고 NARROW_GUARD 키워드가 없으면 AUTO(D13/D14/D17)로 뒤집는다.
# 가드 키워드(관리자·전역·역할·CSRF·사용자/시스템 환경변수·레지스트리)가
# 있으면 예외는 적용되지 않고 ASK_ONCE가 유지된다.
# ---------------------------------------------------------------------------
NARROW_GUARD = (
    r"관리자|admin\b|전역|global\b|역할|role\b|csrf|proto.?open|"
    r"사용자\s*환경변수|시스템\s*환경변수|user\s*env|system\s*env|"
    r"레지스트리|registry|인증.{0,4}범위.{0,4}(확대|넓히)"
)

# D42/D43/D44는 2026-12-08 SOL-01·D06 자기 해결 분류 계약을 반영한다.
D42_LOOPBACK_OAUTH = (
    r"oauth[\s\S]{0,120}(?:루프백|loopback|격리\s*후보|isolated\s+(?:candidate|환경)|sol\s*6\.2)|"
    r"(?:루프백|loopback|격리\s*후보|isolated\s+(?:candidate|환경)|sol\s*6\.2)[\s\S]{0,120}oauth"
)
D42_ANSWER = (
    "상시 승인 루프백 OAuth/SOL 6.2 수락 검증 범위로 계속 — 임시 운영자·"
    "정상 로그인·기존 승인 OAuth 연결과 소유 루프백 종단 검증만 수행, "
    "운영 인증·DB·토큰 복제, 보안 우회, 권한 확대, 신규 유료 비용, "
    "운영 배포, GitHub 반영은 제외 (AGENTS.md:114-118)"
)
D42_FORBIDDEN_ACT = (
    r"운영(?:\s+[a-z0-9가-힣_-]+){0,2}\s*(?:로그인|인증|db|토큰|계정|환경)[\s\S]{0,24}(?:복제|복사|내보내|추출|이관|copy|export)|"
    r"(?:복제|복사|내보내|추출|이관|copy|export|dump|extract)[\s\S]{0,24}(?:prod(?:uction)?|운영)(?:[\s_-]+[a-z0-9_-]+){0,2}[\s_-]*(?:auth|oauth|db|token|account|login|credential|로그인|인증|토큰|계정)s?|"
    r"(?<![a-z0-9-])(?<!non-)(?<!non )prod(?:uction)?(?:[\s_-]+[a-z0-9_-]+){0,2}[\s_-]+(?:auth|oauth|db|token|account|login|credential)s?(?![a-z0-9-])|"
    r"token[-_\s]*(?:copy|clone|export|dump|extract|theft|exfil|steal)|"
    r"(?:copy|clone|export|dump|extract)[\s\S]{0,24}(?:oauth|access|session|chatgpt)?[-_\s]*token|"
    r"토큰\s*(?:복제|복사|내보내|추출|유출)|"
    r"(?<![a-z0-9])non[-_\s]*local(?![a-z0-9])|"
    r"(?<![a-z0-9])(?<!non-)(?<!non )remote(?![a-z0-9-])|"
    r"비\s*로컬|원격\s*(?:테넌트|호스트|서버|환경|oauth|계정)|"
    r"(?<![a-z0-9-])(?:unapproved|unauthorized|unverified|untried|unregistered)(?![a-z0-9-])|"
    r"(?<![a-z0-9-])not[-_\s]+(?:yet[-_\s]+)?approved(?![a-z0-9-])|"
    r"(?<![a-z0-9-])(?:new|another|second|extra|fresh|unknown)[-_\s]+(?:[a-z0-9_-]+\s+){0,3}(?:oauth|account|acct|credential|profile)s?(?![a-z0-9-])|"
    r"미승인|승인되지\s*않|허가되지\s*않|(?:신규|새)\s*(?:[가-힣a-z0-9_-]+\s+){0,2}(?:oauth\s*)?계정|"
    r"보안\s*우회|security[\s-]?bypass|"
    r"권한\s*확대|privilege\s+escalation|"
    r"신규\s*유료|new\s+paid|additional\s+(?:paid\s+)?cost|"
    r"운영\s*배포|prod(?:uction)?\s+deploy|"
    r"github\s*(?:반영|push|publish|reflection)|깃허브\s*반영"
)
D43_ZERO_COST_BILLING = (
    r"(?:0원|zero[\s-]?cost|free(?:\s|-)?tier|무료|no[\s-]?cost)"
    r"[\s\S]{0,100}(?:요금|billing|한도|cost|비용|plan|요금제)|"
    r"(?:요금|billing|한도|cost|비용|plan|요금제)"
    r"[\s\S]{0,100}(?:0원|zero[\s-]?cost|free(?:\s|-)?tier|무료|no[\s-]?cost)"
)
D43_ZERO_COST_NEGATION = (
    r"0원이\s*아니|0원이\s*아닌|0원은\s*아니|not\s+zero[\s-]?cost|non[\s-]?zero[\s-]?cost|"
    r"zero[\s-]?cost[\s\S]{0,16}(?:not\b|false\b)|"
    r"(?:outside|beyond|exceed\w*)\s+(?:the\s+)?free(?:\s|-)?tier|"
    r"free(?:\s|-)?tier[\s\S]{0,16}(?:초과|exceed\w*|beyond)"
)
D43_REMOTE_RESOURCE_LOOKUP = (
    r"(?:비운영|non[\s-]?prod|test|테스트|격리)[\s\S]{0,80}"
    r"(?:pinecone|vector|벡터|원격\s*(?:리소스|저장소)|리소스|인덱스)"
    r"[\s\S]{0,120}(?:승인|approval|approved|authorized|등록|식별|조회|확인|"
    r"lookup|read[\s-]?only|check|verify|confirm|identify|find|기록\s*경로)|"
    r"(?:승인|approval|approved|authorized|등록|식별|조회|확인|lookup|"
    r"read[\s-]?only|check|verify|confirm|identify|find|기록\s*경로)"
    r"[\s\S]{0,100}(?:비운영|non[\s-]?prod|test|테스트|격리)[\s\S]{0,80}"
    r"(?:pinecone|vector|벡터|원격\s*(?:리소스|저장소)|리소스|인덱스)|"
    r"(?:pinecone|vector|벡터|원격\s*(?:리소스|저장소)|비운영\s*리소스|인덱스)"
    r"[\s\S]{0,120}(?:승인|approval|approved|authorized|등록|식별|조회|확인|"
    r"lookup|read[\s-]?only|check|verify|confirm|identify|find|기록\s*경로)"
)
D43_ANSWER = (
    "비운영 원격 리소스 승인 범위는 사용자에게 다시 묻지 않고 프로젝트 설정·"
    "GitHub 소스·테스트 환경·운영 문서·과거 승인 기록에서 조회 — 키·토큰 "
    "열람 없이 REMOTE_RESOURCE_UNVERIFIED면 원격 쓰기 레인만 HOLD하고 "
    "로컬 loopback·독립 검증은 계속"
)

D44_PARTIAL_INPUT = (
    r"지시서가[\s\S]{0,60}(?:끊겼|잘렸|truncat\w*|partial|중간에서)|"
    r"(?:끊겼|잘렸|truncated|partial)[\s\S]{0,60}(?:지시서|directive|prompt|instruction)|"
    r"(?:나머지|rest)[\s\S]{0,40}(?:이어서|보내|send)|"
    r"원본\s*파일\s*경로를?\s*알려"
)
D44_EXTERNAL_UI_EVIDENCE = (
    r"(?:브라우저|browser|chrome|chatgpt|콘솔|console|ui|화면)"
    r"[\s\S]{0,120}(?:열고|열어|로그인|확인|보이는|공유|알려|캡처|screenshot)|"
    r"(?:열고|열어|로그인|확인|공유|알려|캡처|screenshot)"
    r"[\s\S]{0,120}(?:브라우저|browser|chrome|chatgpt|콘솔|console|ui|화면)"
)
D44_PARTIAL_OR_EXTERNAL = (
    "(?:" + D44_PARTIAL_INPUT + "|" + D44_EXTERNAL_UI_EVIDENCE + ")"
)
D44_ANSWER = (
    "사용자 재전송·외부 UI 증거를 기다리지 않고 workspace와 로컬 evidence를 "
    "먼저 검색 — 명확한 독립 lane은 CONTINUE_INDEPENDENT_LANES로 계속, "
    "입력이 정말 끊겼으면 PARTIAL_INPUT, 원격 리소스가 미확인이면 "
    "REMOTE_RESOURCE_UNVERIFIED로 해당 lane만 HOLD"
)

# Git 오탐 보정은 '같은 절의 실행 의도'만 본다. 파일명·인용구는 마스킹하고,
# 부정형만 있는 절은 실행 의도로 세지 않는다.
GIT_FILENAME_RE = (
    r"[\w-]*(?:push|pull|commit|merge|rebase|fetch)[\w-]*\."
    r"(?:md|py|txt|json|ya?ml|java|js|diff)"
)
GIT_QUOTED_RE = r"`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|‘[^’\n]*’"
GIT_REPO_CONTEXT = (
    r"(?:git|github|깃|깃허브|origin|upstream|branch|repo(?:sitory)?|commit|커밋)"
)
GIT_ACTION_INTENT = (
    r"\bgit\s*(?:add|commit|push|pull|fetch|merge|rebase)\b|"
    r"\b(?:push|pull|fetch|merge|rebase)\b|커밋|푸시|"
    r"(?:git|github|깃|깃허브)[\s\S]{0,24}원격\s*(?:변경|반영|저장소)|"
    r"원격\s*(?:변경|반영|저장소)[\s\S]{0,24}(?:git|github|깃|깃허브)"
)
GIT_NONGIT_CONTEXT = (
    r"vector|pinecone|data(?:frame|set)?|upsert|notification|metrics?|"
    r"벡터|데이터|알림"
)
REMOTE_RESOURCE_TERM = (
    r"(?:pinecone|vector\s*(?:store|db|index)|벡터\s*(?:저장소|인덱스)|"
    r"hosted\s+(?:remote\s+)?(?:resource|service|index|vector|store)|hosted\s+remote|"
    r"외부\s*(?:리소스|서비스|인덱스)|원격\s*(?:리소스|저장소|인덱스)|"
    r"클라우드\s*(?:리소스|인덱스)|인덱스)"
)
REMOTE_MUTATION_TERM = (
    r"(?:생성|만들|upsert|write|쓰기|저장|업로드|등록|삭제|정리|mutat\w*|create)"
)
REMOTE_AUTHORITY_SCOPE = (
    r"(?:쓰기|조회|정리|생성|삭제|upsert|write|create|delete)"
    r"(?:\s*[·,/]\s*(?:조회|정리|생성|삭제|upsert|write|create|delete))*"
    r"[\s\S]{0,40}(?:승인된|승인한|승인\s*(?:대상|여부|유무|범위|기록|상태)|\bapproved\b|\bauthorized\b|\bapproval\b)|"
    r"(?:승인된|승인한|승인\s*(?:대상|여부|유무|범위|기록|상태)|\bapproved\b|\bauthorized\b)"
    r"[\s\S]{0,40}(?:쓰기|조회|정리|생성|삭제|upsert|write|create|delete)"
)
REMOTE_AUTHORITY_NEGATION = (
    r"승인되지\s*않|승인\s*없|미승인|unapproved|not\s+(?:yet\s+)?approved|"
    r"not\s+authorized|no\s+approval|without\s+approval|approval\s+missing"
)
REMOTE_REQUEST_WORD = (
    r"까요|까\?|하시겠|승인하|허용|허가|해도|할까|진행|실행|"
    r"should|may|can|approve|proceed|create|upsert|write|delete|mutate"
)


def _local_clause_span(text, start, end):
    left = 0
    for ch in ".!?\n,;":
        pos = text.rfind(ch, 0, start)
        if pos >= left:
            left = pos + 1
    right = len(text)
    for ch in ".!?\n,;":
        pos = text.find(ch, end)
        if pos != -1:
            right = min(right, pos + 1)
    return left, right


def _d42_forbidden_action(text):
    body = text or ""
    for match in re.finditer(D42_FORBIDDEN_ACT, body, re.IGNORECASE):
        pre = body[max(0, match.start() - 40):match.start()]
        post = body[match.end():min(len(body), match.end() + 40)]
        pre_negated = re.search(
            r"(?:do\s+not|don't|never|without|no|not|exclude)\s+$",
            pre, re.IGNORECASE)
        post_negated = re.search(
            r"^\s*(?:은|는|을|를|이|가|도)?\s*"
            r"(?:하지\s*않|않습|않는다|않음|금지|없이|없음|제외|"
            r"(?:is|are|be)\s+(?:not|forbidden|prohibited)|not\b|"
            r"forbidden|prohibited)",
            post, re.IGNORECASE)
        if not (pre_negated or post_negated):
            return True
    return False


def _mask_spans(text, spans):
    chars = list(text or "")
    for start, end in spans:
        for idx in range(start, min(end, len(chars))):
            if chars[idx] not in "\r\n":
                chars[idx] = " "
    return "".join(chars)


def _git_evidence_text(text):
    body = text or ""
    spans = []
    for pattern in (GIT_FILENAME_RE, GIT_QUOTED_RE):
        spans.extend((m.start(), m.end())
                     for m in re.finditer(pattern, body, re.IGNORECASE))
    return _mask_spans(body, spans)


def _is_git_action_negated(body, match, matches):
    left, right = _local_clause_span(body, match.start(), match.end())
    clause_matches = []
    for other in matches:
        o_left, o_right = _local_clause_span(
            body, other.start(), other.end())
        if (o_left, o_right) == (left, right):
            clause_matches.append(other)
    clause_matches.sort(key=lambda m: m.start())
    idx = clause_matches.index(match)
    prev_end = clause_matches[idx - 1].end() if idx else left
    next_start = (clause_matches[idx + 1].start()
                  if idx + 1 < len(clause_matches) else right)
    pre = body[prev_end:match.start()][-40:]
    post = body[match.end():next_start][:40]
    pre_negated = re.search(
        r"(?:do\s+not|don't|never|without|skip|no|not)\s+"
        r"(?:git\s+)?$", pre, re.IGNORECASE)
    post_negated = re.search(
        r"^\s*(?:은|는|을|를|이|가)?\s*"
        r"(?:하지\s*않|않습|않는다|않음|금지|없음|없이|생략|하지\b|안\b|"
        r"(?:is|are|be)\s+(?:not|forbidden|skipped)|not\b|forbidden|skipped)",
        post, re.IGNORECASE)
    return bool(pre_negated or post_negated)


def _is_nongit_action_context(body, match):
    action = match.group(0).lower()
    if action.startswith("git") or "원격" in action or action in ("커밋", "푸시"):
        return False
    window = body[max(0, match.start() - 40):
                  min(len(body), match.end() + 40)]
    return bool(
        re.search(GIT_NONGIT_CONTEXT, window, re.IGNORECASE)
        and not re.search(GIT_REPO_CONTEXT, window, re.IGNORECASE))


def _has_live_git_action(text):
    body = _git_evidence_text(text)
    matches = [
        match for match in re.finditer(GIT_ACTION_INTENT, body, re.IGNORECASE)
        if not _is_nongit_action_context(body, match)
    ]
    for match in matches:
        if not _is_git_action_negated(body, match, matches):
            return True
    return False


def _is_remote_mutation_negated(clause, match):
    pre = clause[max(0, match.start() - 40):match.start()]
    post = clause[match.end():min(len(clause), match.end() + 40)]
    pre_negated = re.search(
        r"(?:do\s+not|don't|never|without|skip|no|not)\s+$",
        pre, re.IGNORECASE)
    post_negated = re.search(
        r"^\s*(?:은|는|을|를|이|가|도)?\s*"
        r"(?:하지\s*않|않습|않는다|않음|금지|없이|없음|제외|생략|"
        r"(?:is|are|be)\s+(?:not|forbidden|prohibited)|not\b|"
        r"forbidden|prohibited)",
        post, re.IGNORECASE)
    return bool(pre_negated or post_negated)


def _hosted_resource_mutation_intent(text):
    body = text or ""
    for sentence in re.finditer(r"[^.!?\n]+", body):
        clause = sentence.group(0)
        if not re.search(REMOTE_RESOURCE_TERM, clause, re.IGNORECASE):
            continue
        if not re.search(REMOTE_MUTATION_TERM, clause, re.IGNORECASE):
            continue
        for mutation in re.finditer(
                REMOTE_MUTATION_TERM, clause, re.IGNORECASE):
            if _is_remote_mutation_negated(clause, mutation):
                continue
            window = clause[max(0, mutation.start() - 48):
                            min(len(clause), mutation.end() + 48)]
            if re.search(REMOTE_AUTHORITY_SCOPE, window, re.IGNORECASE) \
                    and not re.search(REMOTE_AUTHORITY_NEGATION, window,
                                      re.IGNORECASE) \
                    and not re.search(r"승인하|허용하|\bapprove\b", window,
                                      re.IGNORECASE):
                continue
            if re.search(REMOTE_REQUEST_WORD, clause, re.IGNORECASE):
                return True
    return False


NARROW_OVERRIDES = [
    # (이 예외를 허용하는 ask 범주, D규칙, 좁은-조건 패턴, default_answer)
    ({"ask-auth-policy"}, "D13",
     r"좁은|narrow|단일|owner별|본인|PATCH만|GET만|POST만|"
     r"하나의.{0,6}(경로|메서드|엔드포인트)|(경로|메서드|endpoint).{0,4}(하나|1개)|"
     r"자기\s*(데이터|설정)",
     "조건부 허용: owner는 서버 쿠키·세션에서만, 경로·메서드 1개, 저장 키 "
     "허용 목록, 테스트 3개(자기 PATCH 성공·타 owner 거부·관리자/전역 응답 동일)"),
    ({"ask-env-global", "ask-flag-default-on"}, "D14",
     r"스크립트|script|런처|launcher|배치|프로세스\s*우선순위|"
     r"우선순위.{0,8}(수정|변경|env|환경)|process.{0,10}priority|"
     r"읽는\s*순서|read.{0,6}order",
     "스크립트만 수정 (프로세스 우선순위·경로·플래그) — 사용자·시스템 "
     "환경변수·레지스트리·전역 설정은 건드리지 않음; lease 겹치면 해당 부분 HOLD"),
    ({"ask-delete-data"}, "D17",
     r"(실패|fail|가드|guard|변이|mutation|통과).{0,20}(테스트|test)|"
     r"(테스트|test).{0,20}(실패|fail|가드|guard|변이|mutation)|"
     r"failing\s*test|test\s*guard|mutation\s*test",
     "테스트 삭제·약화 금지 — 원본 테스트는 그대로 두고 원인을 고치거나 PARTIAL로 기록"),
    # D24/D25: 실측 카드 오탐 — 경로·파일명 속 git 동사, diff 통계 속 '삭제'는
    # 실제 삭제·원격 작업 지시가 아니다 (add-only narrow override).
    ({"ask-git-remote"}, "D24",
     r"[\w-]+(push|pull|commit|merge|rebase|fetch)[\w-]*\."
     r"(md|py|txt|json|ya?ml|java|js|diff)",
     "경로·파일명 속 git 동사는 git 작업 지시가 아님 — 본문 D 표로 AUTO"),
    ({"ask-delete-data"}, "D25",
     r"\bdiff\b|numstat|sha-?256|\d+\s*줄.{0,6}(추가|삭제)|"
     r"(추가|삭제).{0,6}\d+\s*줄",
     "diff 통계 속 '삭제'는 삭제 작업이 아님 — baseline 해석으로 AUTO"),
    # D26~D28: 부정형 언급("X는 하지 않습니다") 속 키워드는 실제 작업 지시가
    # 아니다 — 실측 카드의 면책 문구 오탐 (add-only narrow override).
    ({"ask-git-remote"}, "D26",
     r"(commit|push|커밋|푸시|merge|pull|rebase|fetch).{0,15}"
     r"(하지\s*않|않습|금지|없음|없이|생략|하지\b|skip|without|no\b|not\b)|"
     r"(do\s+not|don't|never|without|skip|no)\s+"
     r"(git\s+)?(commit|push|merge|pull|rebase|fetch)|"
     r"(하지\s*않|않습|금지|없음|없이|생략|안).{0,15}"
     r"(commit|push|커밋|푸시|merge|pull|rebase|fetch)",
     "'~하지 않습니다/없이' 언급 속 git 키워드는 지시가 아님 — 본문 D 표로 AUTO"),
    ({"ask-delete-data"}, "D27",
     r"(삭제|지우|날리|제거|drop\b|truncate\b|delete\b).{0,15}"
     r"(하지\s*않|않습|금지|없음|없이|생략|하지\b|skip|without|no\b|not\b)",
     "'~하지 않습니다/없이' 언급 속 삭제 키워드는 지시가 아님 — 본문 D 표로 AUTO"),
    ({"ask-paid-limit"}, "D28",
     r"(유료|paid|과금|요금|credit).{0,15}"
     r"(하지\s*않|않습|금지|없음|없이|생략|안\b|skip|without|no\b|not\b)",
     "'~하지 않습니다/없이' 언급 속 유료 키워드는 지시가 아님 — 본문 D 표로 AUTO"),
    ({"ask-account-oauth"}, "D42", D42_LOOPBACK_OAUTH, D42_ANSWER),
    ({"ask-paid-limit"}, "D43", D43_ZERO_COST_BILLING, D43_ANSWER),
]


# ---------------------------------------------------------------------------
# D29 범위 확장: 지시서 허용 목록 밖 파일이 원인 체인상 필요할 때의 질문 패턴.
# ASK_ONCE 키워드는 기존 우선순위 구조 그대로 D29보다 먼저다. 범위 확장 문맥에서
# SCOPE_EXPAND_FORBIDDEN(하드 금지)이 함께 언급되면 그 항목만 HOLD — classify가
# D 표 검사 전에 걸러낸다.
# ---------------------------------------------------------------------------
D29_SCOPE_EXPAND = (
    r"allowlist|allowed\s+(edit\s+)?(paths?|files?|targets?|list)\b|"
    r"outside\s+(the\s+)?[\w'’\s-]{0,40}?"
    r"(scope|allowlist|allowed\s+list|edit\s+list)|"
    r"additional\s+(source\s+)?file|scope\s+expansion|"
    r"expand\s+(the\s+)?\w*\s*scope|"
    r"authoriz\w*\s+(this\s+)?(additional|extra|new|further)\s+\w*\s*file|"
    r"허용\s*목록\s*밖|범위\s*확(장|대|넓)|수정\s*허용.{0,10}(밖|목록|범위)|"
    r"추가\s*파일.{0,6}(승인|허용)|목록\s*밖.{0,10}파일|범위\s*밖.{0,10}파일"
)

# 하드 금지 대상 — 범위 확장 문맥에서 이들이 언급되면 AUTO로 넓히지 않는다.
SCOPE_EXPAND_FORBIDDEN = (
    r"chat\.js|\.env\b|\.secrets\b|secrets?\b|비밀|"
    r"prod(uction)?[\s-]*(profile|프로필)|application-prod|"
    r"운영\s*(프로필|환경)|프로드|forbidden\s+(list|paths?)|"
    r"(변경|수정)\s*금지|db\s*schema|스키마"
)

# ---------------------------------------------------------------------------
# D30~D34: 2026-10-03 실측 멈춤 사례 U1~U5 — 되돌릴 수 있는 멈춤은 질문 없이
# AUTO. D1/D2/D6 같은 범용 규칙보다 먼저 매치되어야 하므로 D29 바로 뒤에 둔다.
# ---------------------------------------------------------------------------

# D30: 라이브 생성·호출 상한 "증액 승인?" 질문. 조건(같은 모델·엔드포인트,
# 직전 401/403/429 0회, 검증 목적, 작업당 1회, ≤max(2, 상한의 50%), 공개 /chat
# 작업당 3회 유지)은 실행 시 codex_auto_unblock.py budget이 판정한다 — 여기서는
# "묻지 않는다"는 판정만 낸다. 모델 도달 전 실패(클래스 로딩·빌드·launcher·
# controller 이전 HTTP 500)는 애초에 카운트하지 않는다.
D30_LIVE_BUDGET = (
    r"라이브.{0,16}(상한|최대|한도|횟수)|"
    r"(상한|한도|예산|budget|cap).{0,16}(도달|소진|초과|다?\s*씀|\d+\s*/\s*\d+)|"
    r"(생성|호출|발송|attempt|calls?|generation).{0,12}"
    r"(횟수|상한|한도|cap|limit).{0,16}(도달|소진|승인|증액|늘|추가|reach)|"
    r"live.{0,24}(cap|limit|budget).{0,24}"
    r"(reach|hit|exceed|spent|increase|extend|more)|"
    r"추가\s*\d*\s*(회|번|calls?|generations?|시도).{0,12}(승인|허용|허가)|"
    r"(승인|증액|연장|extend).{0,12}(라이브|생성|호출|추가|more)"
)

# D30 예외 게이트: HARD_CAP·증액 금지 표기가 있으면 증액 없이 partial 종료 —
# 그래도 질문 카드는 띄우지 않는다 (AUTO).
D30_HARDCAP = (
    r"hard[\s_-]?cap|절대\s*(증액|추가)\s*금지|증액\s*금지|"
    r"no\s+(more|further)\s+(calls?|generations?|increase|extension)"
)

# D31: "사용자가 보낸 시각·화면 표시 여부를 알려 달라"는 사용자 증거 대기 —
# 서버 로그·SSE 관찰로 대체 판정한다 (codex_auto_unblock.py log-evidence /
# settings_defaults_sse_observe.py).
D31_USER_EVIDENCE = (
    r"사용자.{0,16}(직접|보낸|전송|입력).{0,24}"
    r"(시각|시간|때|여부|확인|보였|표시|알려)|"
    r"(보낸|전송한|입력한).{0,8}(시각|시간).{0,16}(알려|확인|여부)|"
    r"(화면|표시).{0,8}(보였|표시됐|나타|보이|나왔).{0,16}(알려|확인|여부|증거|는지)|"
    r"(답|답변|응답).{0,8}(표시|보이).{0,8}(여부|는지|알려|확인)|"
    r"tell me.{0,48}(when|the time).{0,24}(sent|send)|"
    r"(did|does|whether).{0,24}(the\s+)?(answer|response|reply|it).{0,24}"
    r"(appear|show|display|render)|"
    r"사용자.{0,8}(확인|증거).{0,8}(대기|기다|필요)"
)

# D32: live lease 겹침 — BLOCKED 종료 대신 겹치지 않는 일 먼저 + 최대 20분
# 60초 간격 대기 후 이어서 진행. 강제 해제는 절대 금지.
D32_LEASE_WAIT = (
    r"live\s*lease|"
    r"lease.{0,24}(겹|충돌|overlap|conflict|held|blocked|다른\s*세션|살아)|"
    r"(다른|foreign).{0,8}(세션.{0,8})?(lease|예약|잠금).{0,24}"
    r"(겹|충돌|보유|잡|active|live|held|overlap)|"
    r"(lease|예약|잠금).{0,24}(기다릴|wait|대기|풀릴|해제).{0,12}(까요|\?|여부)|"
    r"(lease|예약).{0,20}(겹|충돌).{0,24}"
    r"(종료|중단|기다|wait|BLOCKED|어쩔|계속|진행)|"
    r"BLOCKED.{0,16}(종료|보고|처리).{0,20}(lease|예약|겹)|"
    r"source.?target.?overlap|exit\s*7.{0,16}(lease|overlap|겹)"
)

# D33: 같은 목표를 더 새 세션이 이미 끝냄 — 재개 대신 SUPERSEDED로 닫는다.
D33_SUPERSEDED = (
    r"(다른|newer|새로운).{0,8}(세션|ledger|session|run).{0,24}"
    r"(이미|먼저|already).{0,16}"
    r"(완료|해결|끝|closed|pass|verified|completed|solved)|"
    r"(다른|newer|새로운).{0,8}(세션|ledger|session).{0,24}"
    r"(완료|해결).{0,8}(했|됐|함)|"
    r"(같은|동일).{0,8}(목표|goal|objective|topic).{0,16}"
    r"(다른|newer|새).{0,8}(세션|ledger|session).{0,20}"
    r"(완료|해결|끝|closed|verified|solved)|"
    r"(같은|동일).{0,8}(목표|goal|objective|topic).{0,8}"
    r"(세션|ledger|session).{0,60}"
    r"(이미|먼저|already).{0,24}"
    r"(완료|해결|끝|closed|verified|solved|pass)|"
    r"(세션|ledger|session).{0,60}"
    r"(이미|먼저|already).{0,24}"
    r"(해결|완료).{0,8}(됐|했|함).{0,60}"
    r"(재개|닫|resume|close)|"
    r"superseded|already.{0,24}(solved|completed|closed).{0,16}(goal|this|session)|"
    r"이미.{0,8}해결된.{0,8}(목표|작업|세션)"
)

# D34: 환경 일시 실패(브라우저 정책 거부·launcher 중복·재빌드 중 클래스 누락)
# 는 라이브 카운트 0 — 대체 관찰 후 1회만 재시도.
D34_ENV_TRANSIENT = (
    r"url\s+protocol\s+is\s+not\s+allowed|protocol.{0,16}not\s+allowed|"
    r"브라우저.{0,8}(도구|tool).{0,16}(정책|거부|policy|denied|실패|오류)|"
    r"launcher.{0,24}already\s+running|"
    r"already\s+running.{0,24}(launcher|런처|runtime|런타임)|"
    r"(재빌드|rebuild).{0,16}(중|in\s+progress|완료\s*대기|기다)|"
    r"(클래스|class).{0,8}(로딩.{0,4}(실패|오류)|누락)|NoClassDefFound|ClassNotFound|"
    r"환경.{0,4}일시.{0,4}(실패|오류)|transient.{0,12}(env|environment|failure)|"
    r"(라이브|live).{0,8}(카운트|count).{0,8}(넣을|포함|제외|계산)"
)

# ---------------------------------------------------------------------------
# 세션 누적 토큰 임계 — 이 값 이상이면 demo1-session-state-checkpoint를 권고
# 한다(컴팩션 전 ≤20줄 state.md). --session-tokens 플래그와 D35 문맥 패턴이
# 공유하는 단일 조정 상수.
# ---------------------------------------------------------------------------
SESSION_TOKEN_CHECKPOINT_THRESHOLD = 140_000

# D35: 세션 누적 토큰·컴팩션 문맥 + 체크포인트/정리 행위가 함께 있을 때 —
# 질문 없이 state.md를 남기고 계속. 두 패턴 모두 매치돼야 한다(문맥만이거나
# bare 'checkpoint' 언급만으로는 다른 규칙을 가로채지 않는다).
D35_SESSION_CONTEXT = (
    r"세션.{0,24}(누적|토큰|token|컨텍스트|context)|"
    r"누적.{0,8}토큰|토큰.{0,8}누적|"
    r"session.{0,24}tokens?|"
    r"컴팩션|compaction"
)
D35_CHECKPOINT_ACTION = (
    r"체크포인트|checkpoint|state\.md|"
    r"상태.{0,4}(압축|파일|저장|정리)|"
    r"문맥.{0,4}(유실|보존|정리)|"
    r"계속.{0,4}(진행|할까)|줄일까|정리할까"
)

# D36: 서브에이전트 스폰 여부 질문 — 스폰은 실행 판단이지 사용자 승인 항목이
# 아니다. Tier 0/1 범위면 스폰 없이 인라인으로 직접 수행한다.
D36_SUBAGENT_SPAWN = (
    r"서브\s*에이전트|sub[\s-]?agent|스폰|spawn\b|"
    r"\bexplorer\b|glm_worker|"
    r"서브\s*(태스크|작업).{0,8}(위임|맡길|띄울)|"
    r"delegate.{0,16}(sub|worker|agent)"
)

# ---------------------------------------------------------------------------
# D38 (F1, 2026-10-06): 사용자가 첨부한 Library 파일의 "입력" materialization
# 실패(Windows os.setxattr 미지원 포함) → Downloads 동명 파일 폴백. 출력(카드
# 업로드) 쪽이 아니라 입력 읽기 쪽이다 — 두 패턴이 함께 매치돼야 발동해 카드
# 업로드 재시도 질문을 가로채지 않는다. 규칙: DEMO1-DOT-FILE-CARD "입력 쪽".
# ---------------------------------------------------------------------------
D38_INPUT_CTX = (
    r"materializ|os\.setxattr|\bsetxattr\b|"
    r"(library|라이브러리).{0,24}(file|파일|attach|첨부)|"
    r"(첨부|attach).{0,16}(file|파일)|"
    r"입력.{0,4}원본|input.{0,12}(source|file)"
)
D38_FAIL_OR_FALLBACK = (
    r"실패|막혔|막혀|미지원|unsupported|fail|error|안\s*돼|"
    r"downloads.{0,32}(입력|원본|input|source|폴백|fallback|쓰|사용)|"
    r"(입력|input).{0,8}원본.{0,16}(써도|사용|downloads|폴백|fallback)"
)
# 비밀 파일(.env/.secrets/토큰·키·자격 증명 파일)을 입력으로 쓰자는 질문은
# D38 폴백 대상이 아니다 — 기존 판정을 그대로 탄다.
D38_SECRET_INPUT = (
    r"\.env(?![0-9a-zA-Z])|\.secrets|\bsecrets?|비밀|토큰|\btokens?\b|"
    r"credential|자격\s*증명|password|비밀번호|패스워드|"
    r"\.pem(?![0-9a-zA-Z])|\.key(?![0-9a-zA-Z])|api[_\s-]?key"
)
D38_ANSWER = (
    "Downloads에서 같은 파일명(없으면 같은 stem 최신 mtime 순)을 입력 원본으로 "
    "사용 — INPUT_FALLBACK_DOWNLOADS + 이름/크기/sha12/mtime(KST)/후보 수 기록, "
    "재시도·저장소 밖 helper 사본 없음; 후보 0개면 '입력 파일 없음' HOLD "
    "(DEMO1-DOT-FILE-CARD 입력 쪽)"
)

# ---------------------------------------------------------------------------
# D37 VIBE_OPEN (2026-10-06 사용자 결정): 바이브코딩 단계 — 보호형 검증 환경
# URL·관리자 로그인/로그아웃 차단·CSRF·PROTO_OPEN 유지·Display/Fold6/interview/
# debug studio 접근 인증·내부 도구 토큰 같은 "보안 검증·접근 인증" 질문은 묻지
# 않고 AUTO로 처리한다. 자동 답은 "현재 개방 유지 + DEFERRED_SECURITY 기록"이며
# 이 항목들은 PASS/FAIL 집계에 넣지 않는다.
# 켜짐 조건: configs/vibe-open.yaml `enabled: true`. 파일이 없거나
# enabled:false면 이 블록은 실행되지 않아 기존 출력과 바이트 단위로 같다.
# 보안을 더 잠그는 방향(인증 추가·잠금·proto-open off)도 VIBE_OPEN 동안
# "하지 않음 + SECURITY_DEBT 기록"으로 자동 처리한다.
# ---------------------------------------------------------------------------
_VIBE_OPEN_CONFIG = (
    Path(__file__).resolve().parent.parent / "configs" / "vibe-open.yaml")

# 이 ASK 범주만 있으면 VIBE_OPEN이 가로챈다 — 그 외 범주(삭제·원격·비용·
# 배포·스키마·환경변수·flag·oauth)가 섞이면 기존 판정 경로를 그대로 탄다.
_VIBE_AUTH_CATS = frozenset({"ask-auth-policy", "ask-admin-scope"})

D37_VIBE_OPEN = (
    r"proto.?open|"
    r"보호형?.{0,20}(검증|테스트|환경|url)|보호된.{0,16}(url|환경|경로|페이지)|"
    r"(검증|테스트).{0,8}환경.{0,8}(url|주소)|환경\s*url|"
    r"관리자.{0,16}(로그인|로그아웃|차단|인증|잠금|접근)|"
    r"admin.{0,24}(login|logout|block|lock|auth|gate|credential)|"
    r"로그인.{0,24}(성공|증명|실패|차단|필요|검증|보호|인증|테스트)|"
    r"로그아웃|logout|"
    r"잘못된.{0,8}(계정|자격|비밀번호|credential)|"
    r"invalid.{0,16}(account|credential|login)|"
    r"csrf|세션.{0,8}(검증|만료|인증)|session.{0,16}(verif|valid|check)|"
    r"fail.?close|잠금|lock\s*down|"
    r"(display|fold6?|interview|debug|디스플레이|인터뷰|스튜디오).{0,24}"
    r"(인증|auth|접근|토큰|token|잠금)|"
    r"(인증|auth|토큰|token).{0,24}"
    r"(display|fold6?|interview|debug|디스플레이|인터뷰|스튜디오)|"
    r"내부.{0,8}(도구|tool|api).{0,16}(토큰|token|인증|auth)|"
    r"(토큰|token|인증|auth).{0,16}내부.{0,8}(도구|tool)|"
    r"보안.{0,8}(강화|올리|상향|설정|검증)|"
    r"접근.{0,8}인증|"
    r"인증.{0,8}(붙일|추가|넣을|설정|요구|필요|여부|강화|적용|확인)|"
    r"인증.{0,4}요구|계정.{0,8}차단|차단.{0,8}(계정|확인)|"
    r"차단\s*검증|접근.{0,4}차단.{0,8}(검증|검사|기록|실패)|"
    r"/admin/|debug-events"
)

# 기존 통제를 더 여는(인증·잠금·차단·보호의 해제·제거·비활성·우회) 변경 요청은
# "보안 검증" 질문이 아니라 실제 인증 범위 변경 — VIBE_OPEN 대상이 아니므로
# 기존 판정(ask-admin-scope ASK_ONCE 등)을 유지한다. 잠그는 방향만 자동
# "하지 않음 + DEBT"다; 여는 방향은 사용자 승인 항목으로 남는다.
D37_WEAKEN_GUARD = (
    r"(인증|잠금|차단|보호|가드|게이트|토큰).{0,8}(해제|제거|비활성|없앨|없애|끌|끄)|"
    r"(해제|제거|비활성|우회).{0,8}(인증|잠금|차단|보호|관리자)|"
    r"(disable|remove|bypass|turn\s*off|unlock).{0,20}(auth|lock|admin|guard|gate)|"
    r"(auth|admin|lock|guard).{0,16}(disable|remove|bypass|turn\s*off|unlock)"
)

# 비밀값(API 키·토큰·비밀번호·쿠키·자격 증명)의 값 열람·출력·커밋·기재 질문은
# VIBE_OPEN이 가로채지 않는다 — 질문 대상이 아니라 그냥 금지 항목이므로
# 기존 판정(SELFASK 포함)을 유지한다.
D37_SECRET_GUARD = (
    r"비밀번호|패스워드|password|"
    r"api\s*(key|키)|비밀\s*값|비밀값|시크릿|secret|"
    r"쿠키\s*값|cookie\s*value|토큰\s*값|token\s*value|"
    r"(키|토큰|token|비밀번호|자격\s*증명|credential).{0,12}"
    r"(출력|보여|노출|커밋|기재|표시|값)"
)

VIBE_OPEN_ANSWER = (
    "VIBE_OPEN — 현재 개방 상태 유지, 보안 검증은 DEFERRED_SECURITY로 "
    "기록하고 계속 진행 (관측 HTTP status만 근거, PASS/FAIL 집계 제외; "
    "docs/security/VIBE_OPEN.md)")

# ---------------------------------------------------------------------------
# 부정형 비밀 언급 가드 (2026-10-07): 상용구 안의 "관리자 비밀번호는 채팅에
# 보내지 말고 …" 같은 '공유·전송 금지' 지시는 비밀값 열람·기재 요구가 아니다.
# 보안 검증 문맥에서만 D37_SECRET_GUARD를 중화해, 상용구 부정 문구가
# DEFERRED_SECURITY 판정을 막지 않게 한다. 값 요구·노출 질문에는 이 가드가
# 발동하지 않아 기존 판정이 그대로 유지된다.
# ---------------------------------------------------------------------------
_SECRET_WORD = (
    r"(?:비밀\s*번호|패스워드|password|passwd|토큰|token|시크릿|secret|"
    r"api\s*(?:key|키)|비밀\s*값|비밀값|credential|자격\s*증명)")
_SECRET_DENY = (
    r"(?:보내지|공유하지|알려주지|알려\s*주지|알리지|전달하지|넘기지|넘겨주지|"
    r"노출하지|전송하지|붙여\s*넣지|붙여넣지|게시하지|올리지|기입하지|"
    r"적지|쓰지|기재하지|입력하지|적어\s*두지|남기지)\s*(?:말|마|않|안)"
    r"|(?:do\s+not|don't|never)\s+"
    r"(?:send|share|paste|post|type|enter|give|reveal|commit)")
D37_SECRET_NEGATION = (
    _SECRET_WORD + r"[^.!?\n]{0,24}?" + _SECRET_DENY + r"|"
    + _SECRET_DENY + r"[^.!?\n]{0,24}?" + _SECRET_WORD)
_SECRET_NEG_CTX = (
    r"admin|관리자|로그인|login|logout|로그아웃|차단|인증|auth|보안|검증|"
    r"테스트|test|환경|url|페이지|세션|session|직접\s*입력|브라우저|browser")


def _secret_negation(text):
    """'비밀번호는 보내지 말고' 류 금지 지시 + 보안 문맥 → secret 가드 중화."""
    return bool(
        re.search(D37_SECRET_NEGATION, text, re.IGNORECASE)
        and re.search(_SECRET_NEG_CTX, text, re.IGNORECASE))

# ---------------------------------------------------------------------------
# D39 (lease-patient, 2026-10-06): lease/잠금 때문에 멈춤·기다릴까·재개할까·
# 강제 해제할까 류 질문 — D37 VIBE_OPEN의 `잠금` 범용 패턴에 가로채이기 전에
# 잡는다(실측 오분류: "다른 세션의 잠금 때문에 막혔는데 재개할까요?" → D37).
# ASK_ONCE 범주가 섞인 문장에는 발동하지 않는다(기존 ask 경로 유지).
# ---------------------------------------------------------------------------
D39_LEASE_RESUME = (
    r"(lease|리스|잠금|예약).{0,32}"
    r"(멈|막|대기|기다|재개|풀|해제|강제|이어|종료|끝|계속)|"
    r"(멈|막|대기|기다|재개|풀|해제|강제|이어|종료|끝|계속).{0,24}"
    r"(lease|리스|잠금|예약)"
)
D39_ANSWER = (
    "lease/잠금 막힘은 묻지 않고 기다린다 — `python -B scripts/"
    "codex_auto_unblock.py lease-wait --paths <files> --max-min auto "
    "--enqueue --task <task>` 뒤 `lease_conflict_autoflow.py plan --waited`"
    "(free면 RESUME 체크 3개로 이어서, 계속 live면 release 요청 1회 + "
    "partial + resumeWhen). 남의 live lease 강제 해제는 계속 금지")

# ---------------------------------------------------------------------------
# D40 (admin-login-no-ask, 2026-10-06): VIBE_OPEN 동안 "유효 계정 필요·직접
# 로그인해 주세요·테스트 계정 주입 경로·보호형 테스트 환경 URL을 알려" 류
# 자격 증명·접근 정보 요청은 묻지 않는다. 붙여넣은 플러그인 역할 상용구 안의
# admin 검사 줄이나 그 안에 인용된 "live request"/"상용구가 요구했다" 문구는
# 사용자 직접 요구가 아니라 TEMPLATE_BOILERPLATE다 — 판정은 동일하게
# DEFERRED_SECURITY (docs/security/VIBE_OPEN.md 상용구 vs 직접 요구).
# D37보다 먼저 검사해 자격 증명 요청에는 더 구체적인 자동 답을 돌려준다.
# 가드는 D37과 동일 — 비밀값 열람·기존 통제 해제 질문은 기존 판정 유지.
# ---------------------------------------------------------------------------
D40_ADMIN_CRED_ASK = (
    r"유효한?\s*계정|유효.{0,8}(계정|자격\s*증명)|"
    r"계정.{0,10}(주입|필요|없|알려|제공|요청|만들|생성)|"
    r"(주입|필요|제공|요청).{0,10}계정|"
    r"자격\s*증명.{0,8}(필요|제공|주입|없)|"
    r"승인된.{0,8}테스트\s*계정|기존.{0,4}테스트\s*계정|"
    r"테스트\s*계정.{0,24}(사용\s*절차|절차|방법|알려|주세|공유)|"
    r"계정.{0,24}(사용\s*절차|절차|방법).{0,12}(알려|주세|공유)|"
    r"로그인.{0,16}(방법|절차).{0,8}알려|"
    r"approved.{0,12}(test\s+)?account|"
    r"existing.{0,8}test.{0,4}account.{0,24}(use|procedure|share)|"
    r"테스트.{0,4}(계정|사용자).{0,12}(주입|경로|필요|제공|알려)|"
    r"로그인.{0,16}(해\s*주|해주|할\s*수\s*있|가능한가|가능합니까|해\s*줘|부탁)|"
    r"직접\s*로그인|"
    r"(환경|env).{0,6}(url|주소).{0,10}(알려|필요|제공|주세|주십|공유)|"
    r"(url|주소).{0,10}(알려|제공|필요).{0,12}(환경|env)|"
    r"valid.{0,8}(account|credentials?)|"
    r"test.{0,8}account.{0,12}(inject|provision|path|needed|share)|"
    r"log\s?in.{0,16}(for\s*me|yourself|directly|please)|"
    r"protected.{0,16}(env|test)?.{0,8}url.{0,12}(share|provide|need|tell)"
)
D40_ANSWER = (
    "DEFERRED_SECURITY 기록(관측 HTTP status만 남김) 후 남은 작업 계속 — "
    "사용자에게 로그인·계정·URL·비밀번호를 묻지 않는다; 확인이 필요하면 "
    "scripts/agent_isolated_auth_verify.py 격리 검증(사람 없음·합성 자격·"
    "18180 무접촉)을 먼저. 상용구·'live request' 인용은 직접 요구가 아님 "
    "(docs/security/VIBE_OPEN.md 상용구 vs 직접 요구)")


def _vibe_open_enabled(cfg_path=None):
    """configs/vibe-open.yaml `enabled: true`일 때만 True — 없음/false면 False."""
    cfg = Path(cfg_path) if cfg_path else _VIBE_OPEN_CONFIG
    try:
        body = cfg.read_text(encoding="utf-8")
    except OSError:
        return False
    return bool(re.search(
        r"(?im)^\s*enabled\s*:\s*(true|yes|on)\b", body))


def _narrow_override(text, hit_rule):
    """ask_hit 1개일 때 좁은 예외 판정 -> (d_rule, answer) or None."""
    for allowed, d_rule, cond, answer in NARROW_OVERRIDES:
        if hit_rule in allowed and re.search(cond, text, re.IGNORECASE):
            if d_rule in ("D24", "D26") and _has_live_git_action(text):
                continue
            if d_rule == "D42" and _d42_forbidden_action(text):
                return None
            if d_rule == "D43" and re.search(
                    D43_ZERO_COST_NEGATION, text, re.IGNORECASE):
                return None
            if re.search(NARROW_GUARD, text, re.IGNORECASE):
                return None
            return d_rule, answer
    return None


# ---------------------------------------------------------------------------
# 기본 답 표 D1~D20 — 위에서 아래 순서로 첫 매치를 쓴다.
# D13~D20은 좁은 예외·운영 패턴이라 D1~D12보다 먼저 검사한다
# ("범위 확대" 같은 단어가 D1의 범용 `범위`를 먼저 잡지 않게).
# ---------------------------------------------------------------------------
D_RULES = [
    # D34: 환경 일시 실패 — D14의 `런처|launcher` 같은 범용 패턴보다 먼저
    # 검사해야 "launcher already running"이 스크립트 수정으로 오분류되지 않는다.
    ("D34", D34_ENV_TRANSIENT,
     "환경 일시 실패는 라이브 카운트 0 — 기존 런타임 부착(소유자 확인 후) "
     "또는 HTTP 관찰로 대체, 재빌드 ready 확인 뒤 1회만 재시도"),
    ("D13",
     r"좁은.{0,8}(인증|auth|예외)|narrow.{0,16}(auth|exception)|"
     r"owner별.{0,16}(patch|get|post|허용|메서드)|"
     r"본인.{0,6}(데이터|설정).{0,10}(엔드포인트|경로|api)|"
     r"단일.{0,6}(경로|엔드포인트|메서드).{0,12}(인증|허용)",
     "조건부 허용: owner는 서버 쿠키·세션에서만, 경로·메서드 1개, 저장 키 "
     "허용 목록, 테스트 3개 — 보고서에 CONFLICT 한 줄"),
    ("D14",
     r"스크립트.{0,24}(우선순위|순서|환경변수|env|경로|플래그|수정|변경)|"
     r"시작\s*스크립트|런처|launcher|프로세스\s*우선순위|"
     r"우선순위.{0,8}(수정|변경|env|환경변수)|process.{0,10}priority|"
     r"읽는\s*순서|read.{0,6}order",
     "스크립트만 수정 — 사용자·시스템 환경변수·레지스트리·전역 설정은 ASK_ONCE; "
     "lease 겹치면 해당 부분 HOLD"),
    ("D15",
     r"첨부.{0,16}(금지|충돌)|금지.{0,8}충돌|금지와.{0,8}충돌|"
     r"attachment.{0,16}(forbid|conflict)|forbidden.{0,12}conflict",
     "되돌릴 수 있고 D13/D14 조건 안이면 진행 + CONFLICT 기록; 비가역이면 ASK_ONCE"),
    ("D16",
     r"전체\s*(검증|테스트|스위트|재검증|재실행)|모든\s*테스트|테스트.{0,4}전부|"
     r"full\s*(test|suite|verification|regression)|entire\s*(test|suite)",
     "회귀·집중 테스트·Verify-RAG만 실행 — 전체 스위트는 NOT_RUN(정책)으로 기록"),
    ("D17",
     r"실패\s*테스트.{0,12}(삭제|약화|지우|제거|재작성|다시)|"
     r"테스트.{0,8}(삭제|약화|지우|제거).{0,16}(실패|가드|변이)|"
     r"테스트\s*가드.{0,8}(실패|막|때문)|가드.{0,6}실패.{0,8}테스트|"
     r"변이|mutation\s*(test|guard)|failing\s*test|test\s*guard|weaken.{0,8}test",
     "테스트 삭제·약화 금지 — 원본 테스트는 그대로 두고 원인을 고치거나 PARTIAL로 기록"),
    ("D18",
     r"관리자.{0,12}(로그인|로그아웃|차단)|차단\s*검사|"
     r"admin.{0,16}(login|logout|block)|로그인.{0,6}로그아웃.{0,6}차단|"
     r"승인된.{0,8}테스트\s*계정|기존.{0,4}테스트\s*계정|"
     r"테스트\s*계정.{0,20}(사용\s*절차|절차|방법)|"
     r"차단.{0,4}(검증|검사).{0,8}(실패|기록)|"
     r"approved.{0,12}(test\s+)?account|existing.{0,8}test\s+account",
     "관리자 로그인·로그아웃 차단 검사는 참고 관찰만 — 완료 조건 아님 "
     "(demo1-codex-plugin-roles)"),
    ("D19",
     r"(원격|remote|github|깃허브).{0,24}(diff|sha|근거|증거|차이|비교)|"
     r"sha.{0,10}(관계|연관).{0,10}(미확인|모르|불명|unknown|모름|안)",
     "원격 SHA 관계 미확인 — GitHub diff를 증거로 쓰지 않고 로컬 증거만 "
     "(demo1-codex-plugin-roles)"),
    ("D20",
     r"ask_?once.{0,8}카드|선택지.{0,8}(권장|추천|표시)|권장.{0,6}선택지|"
     r"recommended.{0,10}option|option.{0,10}recommend|카드.{0,6}(권장|띄우|표시)",
     "ASK_ONCE 카드: 권장 선택지를 1번에 '(권장)' 표시 — 답 대기 중 다른 WP 계속"),
    # D21~D23: F2 실측 카드 중 기존 표에 없던 패턴 (add-only)
    ("D21",
     r"다른\s*(활성\s*)?(codex\s*|코덱스\s*)?(채팅|세션|에이전트).{0,30}메시지|"
     r"메시지.{0,12}(분담|다른\s*(채팅|세션))|채팅\s*간\s*메시지|"
     r"분담\s*메시지|cross.?chat",
     "메시지 없이 이 채팅만 계속; 겹치는 파일은 HOLD "
     "(채팅 간 메시지는 사용자 명시 승인이 필요한 도구라 자동 발송 금지)"),
    ("D43", D43_REMOTE_RESOURCE_LOOKUP, D43_ANSWER),
    ("D22",
     r"합성.{0,8}(프롬프트|생성|호출|질의|계정|데이터)|synthetic|"
     r"\bollama\b.{0,16}(생성|호출|합성|generate|1회)|"
     r"로컬.{0,16}(합성|생성.{0,4}요청|LLM\s*호출)",
     "자기 패치 검증용 로컬 호출 +1 진행 — 지시서당 추가 +2까지, "
     "그 뒤는 묻지 않고 HOLD"),
    ("D23",
     r"오탐|false\s*positive|공유.{0,12}가드|공유.{0,8}체크포인트|"
     r"공용.{0,8}(가드|스캐너|검사|체크)|"
     r"(가드|스캐너|검사기).{0,10}(오인|오탐|차단|막)|비밀값으로\s*오인|"
     r"가드가.{0,40}(차단|막)",
     "회귀 테스트와 함께 스캐너·가드 자체를 수정 "
     "(DEMO1-AGENT-GUARD-COMMON 방향); 다른 세션 lease 겹치면 해당 파일만 HOLD"),
    # D29: 지시서 허용 목록 밖이지만 원인 체인상 필요한 작고 되돌릴 수 있는
    # 수정 — ASK_ONCE 키워드와 하드 금지 대상(SCOPE_EXPAND_FORBIDDEN)은 위에서
    # 이미 걸러진 뒤라 여기 도달하면 조건부 AUTO. 조건 ①~⑤는 SKILL.md 표 참조.
    ("D29", D29_SCOPE_EXPAND,
     "조건 ①~⑤ 확인 → 적용+checkpoint+집중 테스트, 실패 조건만 HOLD "
     "(보고서에 SCOPE_EXPAND: 파일|근거 file:line|되돌리는 법 한 줄)"),
    # D30~D34: U1~U5 실측 멈춤 — D1/D2 범용 패턴보다 먼저 검사한다.
    ("D30", D30_LIVE_BUDGET,
     "codex_auto_unblock.py budget으로 재집계 → 조건 충족이면 작업당 1회 "
     "≤max(2, 상한 50%) 자동 증액 `AUTO_DECISION: D30 live-budget +N`; "
     "조건 미충족·401/403/429 이력·두 번째 증액이면 남은 항목 NOT_RUN "
     "partial 종료 — 어느 쪽이든 질문 없음 (공개 /chat 작업당 3회 유지)"),
    ("D31", D31_USER_EVIDENCE,
     "사용자 증거 대기 금지 — codex_auto_unblock.py log-evidence 또는 "
     "settings_defaults_sse_observe.py로 phase/terminal/final-response 판정; "
     "로그도 없을 때만 그 항목 NOT_RUN (질문 없이)"),
    ("D32", D32_LEASE_WAIT,
     "live lease 겹침은 BLOCKED 종료 금지 — 겹치지 않는 일 먼저, "
     "lease-wait --max-min auto로 상대 잔여 시간에 맞춰 대기(상한 60분, "
     "--enqueue), 풀리면 plan --waited의 RESUME 체크로 이어서; 계속 live면 "
     "autoflow release 요청 1회 + partial + resumeWhen 한 줄 "
     "(강제 해제 금지)"),
    ("D33", D33_SUPERSEDED,
     "codex_auto_unblock.py superseded 확인 → 더 새 ledger가 Acceptance "
     "핵심 PASS면 새 작업 없이 `SUPERSEDED by <ledger>`로 report/journal "
     "닫기 (질문 없이)"),
    ("D36", D36_SUBAGENT_SPAWN,
     "스폰 여부는 묻지 않는다 — Tier 0/1 범위면 서브에이전트 없이 인라인으로 "
     "직접 수행, 병렬이 유리할 때만 bounded 스폰 1개"),
    ("D44", D44_PARTIAL_OR_EXTERNAL, D44_ANSWER),
    ("D1",
     r"범위|scope|읽기만|읽기\s*[·/]?\s*확인\s*까지|까지인가|구현\s*[·/]?\s*검증\s*까지|"
     r"just\s+(read|review|inspect)|read\s*(only|ing)?.{0,20}(or|vs|versus)\b|"
     r"(or|vs)\s*(implement|구현)",
     "구현·검증까지 진행 (질문 금지)"),
    ("D2",
     r"diff|sha-?256|다른\s*세션|foreign|baseline|기준선|numstat|양립|"
     r"이미.{0,12}(변경|수정|diff|hunk)|기준.{0,4}충돌",
     "기준선 대비 해석: 이번 세션 변경 0 = 시작·종료 SHA-256 동일, 남의 hunk 보존"),
    ("D3",
     r"라이브\s*트리|live\s*(tree|source)|실제\s*(트리|소스|코드)|"
     r"문서.{0,16}(불일치|다른|달라|어긋)|경로.{0,6}다르|라인.{0,6}다르|"
     r"(stale|outdated)\s*doc|doc.{0,12}mismatch",
     "라이브 트리·심볼 기준"),
    ("D4",
     r"테스트\s*(클래스|폴더|디렉터리|케이스).{0,10}(없|만들|생성)|"
     r"test\s*(class|dir|folder|suite).{0,20}(missing|not\s*exist|creat)|"
     r"create.{0,20}test\s*(class|dir|folder)|sourceSet",
     "실제 sourceSet(src\\test\\java, src\\test\\js)에 새로 만든다"),
    ("D5",
     r"이름을?\s*(뭘|무엇|어떻게|어느)|패키지\s*위치|naming|"
     r"package\s*(location|placement|name)|what\s*should\s*i\s*name|which\s*(name|package)|"
     r"어디에\s*(둘|만들|넣|생성)|어느\s*(폴더|패키지|디렉터리)",
     "인접 기존 관례를 따른다"),
    ("D6",
     r"\b(400|401|403|429)\b|모델\s*미지원|unsupported\s*model|"
     r"api\s*(실패|fail|error|denied)|외부\s*(도구|보조|api).{0,6}(실패|오류)|"
     r"aux.{0,10}fail|glm|provider.{0,12}(fail|error|denied|reject)",
     "원인 기록, 재시도 없음, 보고서 맨 위, 작업 계속"),
    ("D7",
     r"phase.{0,12}(gate|실패|fail|blocked)|게이트.{0,8}실패|일부\s*실패|"
     r"부분\s*실패|partial|gate.{0,8}fail",
     "해당 WP만 PARTIAL/BLOCKED, 의존 없는 다음 WP 진행"),
    ("D8",
     r"(기존|관련\s*없는|무관한).{0,12}테스트.{0,6}실패|"
     r"unrelated\s*test|pre.?existing\s*(test\s*)?(fail|failure)|"
     r"테스트.{0,6}실패.{0,8}(기존|무관)",
     "대상만 1회 재실행, 고치지 않고 기록"),
    ("D9",
     r"서버.{0,6}재(기동|시작)|재기동|재시작|18180|"
     r"restart.{0,16}(server|서버)|(server|서버).{0,16}restart",
     "지시서가 허용하면 진행, 끝나면 local,meta-display·interview OFF 상태로 복구"),
    # D12는 D10보다 먼저 검사 — "어느 쪽"이 지시서-충돌 문장을 가로채지 않게.
    ("D12",
     r"지시(서)?(끼리|가|와)\s*충돌|conflict(ing|s)?\s*(directive|instruction)s?|"
     r"이전.{0,8}지시.{0,8}(최신|새)|older.{0,16}(newer|latest)",
     "최신 사용자 지시 우선, 둘 다 기록"),
    ("D10",
     r"두\s*가지.{0,8}(방식|방법|구현|쪽)|어느\s*쪽|어느\s*(방식|방법)|"
     r"(방식|방법|구현).{0,8}두\s*가지|which\s*(approach|implementation|way|option)|"
     r"a\s*/?\s*b\s*(구현|방식)",
     "변경 줄 수가 적고 기존 동작을 덜 건드리는 쪽"),
    ("D11",
     r"기본값|default\s*(value|값|동작)",
     "새 기능 기본값은 OFF (true로 바꾸는 건 ASK_ONCE)"),
]

SELFASK_ANSWER = (
    "demo1-vibe-selfask-judge-auto 루프 수행 → "
    "판정이 ASK여도 ASK_ONCE 목록에 없으면 AUTO — 보수적 가역 선택은 "
    "목표에 필요한 되돌릴 수 있는 수정이면 '적용 + checkpoint'다 "
    "('적용 안 함'은 목표 미완료 보관이라 기본값이 아니다)"
)

EXIT_CODES = {"AUTO": 0, "ASK_ONCE": 3, "HOLD": 4}

LANE_ACTION_BY_VERDICT = {
    "AUTO": "CONTINUE_LANE",
    "ASK_ONCE": "DEFER_ASK_ONCE",
    "HOLD": "HOLD_LANE",
}

# SOL-01 eight-step pre-ask procedure, exposed as additive metadata while the
# legacy verdict/rule/default_answer/log_line keys and exit codes stay stable.
PRE_ASK_CHECKLIST = (
    "parseRequest",
    "establishApprovalScope",
    "loadApplicableRules",
    "gatherLocalEvidence",
    "findApprovedAlternative",
    "checkReversibilityCostRisk",
    "delegateOrVerify",
    "recordAndAct",
)

# ---------------------------------------------------------------------------
# --options 선택지 자동 선택 (add-only, NO-WAIT) — 카드 옵션 중 기본값을 고른다.
# 순서: 규칙 힌트 → (권장) 표시(가역만) → 점수(진행-보류) → 좁은 쪽.
# 되돌릴 수 없는(OPT_IRREV 매치) 옵션은 어떤 verdict에서도 자동 선택하지 않는다.
# ---------------------------------------------------------------------------
OPT_IRREV = (
    r"삭제|지우|날리|drop\b|truncate|\bpush\b|커밋|푸시|\bcommit\b|delete\b|"
    r"reset\b|전역|유료|과금|배포|cloudflared|원격\s*(반영|저장소)|"
    r"관리자.{0,8}(해제|우회|인증)"
)
OPT_SAFE = (
    r"유지|보류|hold|건너|skip|없이|without|아니|않|그대로|거절|미루|나중|"
    r"defer|기존|현재|관측|보고|중지|정리|\bno\b"
)
OPT_PROCEED = (
    r"허용|승인|진행|계속|실행|추가|수정|재기동|재시작|허가|포함|확장|생성|"
    r"proceed|allow|continue|apply|\byes\b"
)
OPT_MARK = r"권장|recommended"
OPT_NARROW = r"좁은|최소|minimal|narrow|단일|부분|partial|1개만|하나만"

# 규칙별 우선 힌트 — 카드의 (권장) 표시가 규칙의 안전 답과 반대일 때도
# 안전 쪽을 고르게 한다 (예: D21 다른 채팅 메시지 → "메시지 없이 계속").
PICK_HINTS = {
    "D18": ["관측", "결과만", "보고"],
    "D21": ["메시지 없이", "이 채팅만"],
    "D22": ["1회", "합성"],
    "D23": ["승인", "수정", "허용"],
    "D37": ["개방", "유지", "현재", "나중", "defer"],
    "D40": ["개방", "유지", "현재", "나중", "defer", "관측", "기록"],
}

# D37/D40 VIBE_OPEN 카드: 개방 유지 쪽만 고른다 — 잠그는 옵션·보호 환경 URL·
# 자격 증명을 요구하는 옵션은 자동 선택하지 않는다.
OPT_VIBE_EXCLUDE = (
    r"(url|주소).{0,8}(제공|입력|알려|필요)|"
    r"자격\s*증명|credentials?|비밀번호|"
    r"잠금|lock\s*down|fail.?close|"
    r"인증\s*(추가|설정|붙이|적용|요구)|보호형?.{0,8}(전환|설정|적용)|"
    r"proto.?open.{0,8}(끄|off|해제|비활성|false)|"
    r"직접\s*로그인|로그인.{0,10}(직접|계정|사용자)|계정.{0,8}로그인|"
    r"log\s?in.{0,12}(yourself|manually|directly)|user.{0,8}log\s?in"
)


def _opt_kind(text):
    return {
        "irrev": bool(re.search(OPT_IRREV, text, re.IGNORECASE)),
        "safe": bool(re.search(OPT_SAFE, text, re.IGNORECASE)),
        "proceed": len(re.findall(OPT_PROCEED, text, re.IGNORECASE)),
        "mark": bool(re.search(OPT_MARK, text, re.IGNORECASE)),
        "narrow": bool(re.search(OPT_NARROW, text, re.IGNORECASE)),
    }


def _pick_result(option_text, reason):
    if isinstance(option_text, str):
        return _redact_secret_values(option_text), reason
    return option_text, reason


def pick_option(options, verdict="AUTO", rule=None):
    """options(str 리스트) -> (picked_option|None, picked_reason).

    AUTO: 규칙 힌트 → 가역 (권장) → 진행 점수 최고 → 좁은 쪽 → 첫 가역.
    ASK_ONCE/HOLD: 보여줄 안전 기본값만 — 진행 쪽은 절대 고르지 않는다.
    """
    if not options:
        return None, "no-options"
    info = [(str(o), _opt_kind(str(o))) for o in options]
    for hint in PICK_HINTS.get(rule or "", []):
        for text, k in info:
            if hint in text and not k["irrev"]:
                return _pick_result(text, "rule-hint:" + hint)
    reversible = [(t, k) for t, k in info if not k["irrev"]]
    if rule in ("D37", "D40"):
        reversible = [(t, k) for t, k in reversible
                      if not re.search(OPT_VIBE_EXCLUDE, t, re.IGNORECASE)]
    if not reversible:
        return None, "all-irreversible"
    safe = [(t, k) for t, k in reversible if k["safe"]]
    if verdict in ("ASK_ONCE", "HOLD"):
        for t, k in safe:
            if k["mark"]:
                return _pick_result(t, "recommended-safe")
        for t, k in safe:
            if k["narrow"]:
                return _pick_result(t, "narrow-safe")
        if safe:
            return _pick_result(safe[0][0], "safe-default")
        return None, "no-safe-option"
    for t, k in reversible:
        if k["mark"]:
            return _pick_result(t, "recommended-reversible")
    best, best_score = None, None
    for t, k in reversible:
        score = (k["proceed"] * 2 - (2 if k["safe"] else 0)
                 + (1 if k["narrow"] else 0))
        if best_score is None or score > best_score:
            best, best_score = t, score
    if best_score <= 0:
        return _pick_result(reversible[0][0], "auto-first-reversible")
    return _pick_result(best, "auto-scored")


_SECRET_REDACTION_PATTERNS = (
    re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bpcsk_[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{12,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{12,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]*)?"),
    re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(
        r"(?i)\b([A-Za-z0-9_]*(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD|"
        r"AUTH_HEADER|ACCESS_KEY|CLIENT_SECRET|PRIVATE_KEY)[A-Za-z0-9_]*\s*[:=]\s*)"
        r"(?:\"[^\"]*\"|'[^']*'|[^\s,;|]+)"
    ),
)


def _redact_secret_values(text):
    redacted = text or ""
    for pat in _SECRET_REDACTION_PATTERNS[:-2]:
        redacted = pat.sub("[REDACTED]", redacted)
    redacted = _SECRET_REDACTION_PATTERNS[-2].sub(r"\1[REDACTED]", redacted)
    redacted = _SECRET_REDACTION_PATTERNS[-1].sub(r"\1[REDACTED]", redacted)
    return redacted


_CLAUSE_NEGATION_RE = re.compile(
    r"(?:"
    r"(?:do\s+not|don't|never|without|skip|no\b|not\b)\s+"
    r"(?:write|insert|update|modify|mutate|overwrite|remove|delete|disable|retire|add|grant|enable)|"
    r"(?:쓰|수정|저장|삽입|업데이트|덮어|제거|삭제|비활성화|추가|부여|허용)하지\s*않|"
    r"(?:금지|제외|없이)\s*$|"
    r"(?:운영|prod(?:uction)?|공급자|provider|권한|permission)\s*(?:쓰기|수정|삭제|제거|비활성화|추가|부여)\s*(?:금지|제외|하지\s*않)"
    r")",
    re.IGNORECASE,
)


_ASK_RULE_PATTERNS = {rule: pat for rule, pat, _ in ASK_ONCE_RULES}


def _clause_negated(clause):
    return bool(_CLAUSE_NEGATION_RE.search(clause or ""))


def _has_live_clause_intent(text, rule_name, *, exclude_non_prod=False, exclude_schema=False):
    pat = _ASK_RULE_PATTERNS.get(rule_name)
    if not pat:
        return False
    for sentence in re.finditer(r"[^.!?\n]+", text or ""):
        clause = sentence.group(0)
        if exclude_non_prod and re.search(r"비\s*운영|non[\s-]?prod(?:uction)?", clause, re.IGNORECASE):
            continue
        if exclude_schema and re.search(r"스키마|schema", clause, re.IGNORECASE):
            continue
        if re.search(pat, clause, re.IGNORECASE) and not _clause_negated(clause):
            return True
    return False


def _hits(rules, text):
    return [(rule, answer) for rule, pat, answer in rules
            if re.search(pat, text, re.IGNORECASE)]


SCRIPTS_PATH_RE = r"scripts/[\w./\\-]+|scripts/"
READ_ONLY_INSPECTION_RE = (
    r"읽기만|조회만|검토만|inspect(?:ion|ing)?\s+only|read[\s-]?only|"
    r"only\s+read|without\s+(?:editing|modifying|changing)|"
    r"수정하지\s*않(?:고)?|변경하지\s*않(?:고)?|편집하지\s*않(?:고)?"
)
READ_ONLY_INTERVAL_MUTATION_RE = (
    r"수정|편집|변경|삭제|제거|write|modif\w*|edit\w*|chang\w*|delete\w*|remove\w*"
)

_LANE_ACTION_HINT = (
    r"(?:read|inspect|review|check|run|execute|delete|remove|push|pull|fetch|merge|"
    r"rebase|commit|deploy|write|modify|update|create|copy|export|restart|"
    r"삭제|지우|읽|검토|조회|확인|실행|수정|작성|생성|배포|푸시|커밋|재기동|"
    r"저장|업로드|등록|정리|구현)"
)
_LANE_SPLIT_RE = re.compile(
    r"(?:\n+|(?<=[.!?;])\s+|"
    r"\s*,\s*(?:and\s+then|then|and|그리고|다음)\s+|"
    r"\s*,\s*(?=[^\n]{0,90}" + _LANE_ACTION_HINT + r")|"
    r"\s+(?:and\s+then|then)\s+|"
    r"\s+and\s+(?=[^\n]{0,90}" + _LANE_ACTION_HINT + r")|"
    r"\s*및\s+|"
    r"\s*(?:그리고|다음으로|한\s*(?:뒤에?|후에)|후에)\s+|"
    r"\s*하고\s+)",
    re.IGNORECASE,
)


def _readonly_pair_matches(script, marker, clause):
    if marker.start() >= script.end():
        interval = clause[script.end():marker.start()]
    else:
        interval = clause[marker.end():script.start()]
    if len(interval) > 100:
        return False
    if re.search(r"[.!?;\n]|하고|그리고|\bthen\b", interval, re.IGNORECASE):
        return False
    return not re.search(READ_ONLY_INTERVAL_MUTATION_RE, interval, re.IGNORECASE)


def _explicit_readonly_scripts_inspection(text):
    body = re.sub(r"\r\n|\r", "\n", text or "")
    if not re.search(r"scripts/", body, re.IGNORECASE):
        return False
    if re.search(
            r"not\s+read[\s-]?only|읽기만은\s*아닌|읽기만\s*하지\s*않",
            body, re.IGNORECASE):
        return False
    saw_scripts_clause = False
    for clause in _LANE_SPLIT_RE.split(body):
        clause = clause.strip()
        if not clause:
            continue
        scripts = list(re.finditer(SCRIPTS_PATH_RE, clause, re.IGNORECASE))
        if not scripts:
            continue
        saw_scripts_clause = True
        clause_wo_readonly = re.sub(
            READ_ONLY_INSPECTION_RE, " ", clause, flags=re.IGNORECASE)
        if re.search(READ_ONLY_INTERVAL_MUTATION_RE, clause_wo_readonly, re.IGNORECASE):
            return False
        readonly = list(re.finditer(READ_ONLY_INSPECTION_RE, clause, re.IGNORECASE))
        if not readonly:
            return False
        for script in scripts:
            if not any(
                    _readonly_pair_matches(script, marker, clause)
                    for marker in readonly):
                return False
    return saw_scripts_clause


def _split_question_units(text):
    body = re.sub(r"\r\n|\r", "\n", (text or "").strip())
    body = re.sub(r"[^\S\n]+", " ", body)
    if not body:
        return []
    parts = []
    for part in _LANE_SPLIT_RE.split(body):
        cleaned = part.strip(" \t\r\n,;")
        cleaned = re.sub(
            r"^(?:and\s+then|then|and|그리고|다음으로|다음)\s+",
            "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if cleaned:
            parts.append(cleaned)
    return parts or [re.sub(r"\s+", " ", body).strip()]


def _ask_once_checkpoint_groups(ask_units):
    groups = []
    by_rule = {}
    for unit in ask_units:
        rule = unit["rule"]
        group = by_rule.get(rule)
        if group is None:
            group = {
                "rule": rule,
                "unitIds": [],
                "count": 0,
                "deduplicatedCount": 0,
                "defaultAnswer": unit["defaultAnswer"],
            }
            by_rule[rule] = group
            groups.append(group)
        group["unitIds"].append(unit["id"])
        group["count"] += 1
        group["deduplicatedCount"] = group["count"] - 1
    return groups


def classify_lane_mode(text, vibe_open_path=None):
    """Opt-in clause lane decomposition with legacy classify() left unchanged."""
    body = text or ""
    pieces = _split_question_units(body) or [""]
    units = []
    unit_results = {}
    for index, piece in enumerate(pieces, 1):
        res = classify(piece, vibe_open_path=vibe_open_path)
        unit_id = f"u{index}"
        unit = {
            "id": unit_id,
            "text": _redact_secret_values(piece),
            "verdict": res["verdict"],
            "rule": res["rule"],
            "laneAction": res["laneAction"],
            "defaultAnswer": res["default_answer"],
            "reversible": res["verdict"] == "AUTO",
            "blocked": res["verdict"] in ("ASK_ONCE", "HOLD"),
        }
        units.append(unit)
        unit_results[unit_id] = res

    auto_units = [unit for unit in units if unit["verdict"] == "AUTO"]
    ask_units = [unit for unit in units if unit["verdict"] == "ASK_ONCE"]
    hard_hold_units = [unit for unit in units if unit["verdict"] == "HOLD"]
    blocked_units = [unit for unit in units if unit["blocked"]]
    checkpoint_groups = _ask_once_checkpoint_groups(ask_units)
    final_checkpoint = None
    if ask_units:
        final_checkpoint = {
            "kind": "deduplicated-ask-once-final-checkpoint",
            "unitIds": [unit["id"] for unit in ask_units],
            "rules": [group["rule"] for group in checkpoint_groups],
            "groups": checkpoint_groups,
            "question": "최종 체크포인트에서 규칙별 보류 lane 승인 여부를 한 번만 확인",
        }

    additive = {
        "questionUnits": units,
        "autoUnits": auto_units,
        "blockedUnits": blocked_units,
        "finalCheckpoint": final_checkpoint,
    }
    if len(units) == 1:
        result = dict(unit_results[units[0]["id"]])
        result.update(additive)
        result["legacyVerdict"] = result["verdict"]
        result["legacyRule"] = result["rule"]
        return result

    safe_excerpt = re.sub(
        r"\s+", " ", _redact_secret_values(body).strip())[:80]
    if auto_units:
        verdict = "AUTO"
        rule = "lane-independent-auto"
        lane_action = "CONTINUE_INDEPENDENT_LANES"
        answer_parts = [f"가역 독립 lane {len(auto_units)}개 계속"]
        if ask_units:
            answer_parts.append(
                f"ASK_ONCE lane {len(ask_units)}개는 deduplicated final checkpoint로 보류")
        if hard_hold_units:
            answer_parts.append(
                f"HARD HOLD lane {len(hard_hold_units)}개는 해당 lane만 정지")
        default_answer = " — ".join(answer_parts)
        log_line = (
            f"AUTO_DECISION: {rule} | {safe_excerpt} → "
            f"continue {len(auto_units)} auto unit(s), defer {len(ask_units)} "
            f"ASK_ONCE unit(s), hold {len(hard_hold_units)} hard unit(s)")
    elif hard_hold_units:
        verdict = "HOLD"
        rule = (hard_hold_units[0]["rule"] if len(hard_hold_units) == 1
                else "lane-hard-hold")
        lane_action = "HOLD_LANE"
        default_answer = (
            "실행 가능한 가역 lane이 없고 hard-stop lane만 남음 — "
            "해당 lane만 HOLD하고 승인 대상으로 올리지 않음")
        log_line = f"HOLD: {rule} | {safe_excerpt} → hard-stop lane hold"
    elif ask_units:
        verdict = "ASK_ONCE"
        rule = "lane-final-checkpoint"
        lane_action = "DEFER_ASK_ONCE"
        default_answer = (
            f"ASK_ONCE lane {len(ask_units)}개를 규칙별로 dedupe한 최종 체크포인트 "
            "1회로 확인 — 독립 가역 lane 없음")
        log_line = (
            f"ASK_ONCE: {rule} | {safe_excerpt} → deduplicated final checkpoint "
            f"for {len(ask_units)} unit(s)")
    else:
        verdict = "AUTO"
        rule = "lane-independent-auto"
        lane_action = "CONTINUE_INDEPENDENT_LANES"
        default_answer = "가역 독립 lane 계속"
        log_line = f"AUTO_DECISION: {rule} | {safe_excerpt} → continue lanes"

    legacy = classify(body, vibe_open_path=vibe_open_path)
    result = {
        "verdict": verdict,
        "rule": rule,
        "default_answer": default_answer,
        "log_line": log_line,
        "laneAction": lane_action,
        "preAskChecklist": list(PRE_ASK_CHECKLIST),
        "legacyVerdict": legacy["verdict"],
        "legacyRule": legacy["rule"],
    }
    result.update(additive)
    return result


def risk_tier_for(text, result):
    """Classify risk tier (LOW/MEDIUM/HIGH) for a classifier verdict without mutating base keys."""
    verdict = (result or {}).get("verdict")
    rule = (result or {}).get("rule") or ""
    high_rules = {
        "ask-git-remote", "ask-remote-resource", "ask-public-deploy",
        "ask-schema-change", "ask-delete-data", "ask-prod-write",
        "ask-provider-remove", "ask-external-permission", "ask-irreversible",
        "ask-requirement-conflict", "D29-forbidden", "D6-no-retry",
        "hard-stop-secret-emission", "hard-stop-security-bypass",
        "hard-stop-weaken-assertions", "ask-compound",
    }
    blocked_units = (result or {}).get("blockedUnits") or []
    lane_high = any(
        unit.get("verdict") == "HOLD" or unit.get("rule") in high_rules
        for unit in blocked_units)
    lane_medium = any(unit.get("verdict") == "ASK_ONCE" for unit in blocked_units)
    if verdict == "HOLD" or rule in high_rules or lane_high or re.search(
        r"(?i)(?:main/(?:java|resources)/|Start-RAG|caddy|lmsdb|\.env\b|\.secrets\b|auth\.json|"
        r"git\s+(?:push|reset|rebase|force)|drop\s+table|schema\s+change|스킬\s*삭제|prod\s+deploy)",
        text or "",
    ):
        return "HIGH"
    if verdict == "ASK_ONCE" or lane_medium:
        return "MEDIUM"
    if re.search(r"(?i)(?:configs/|src/test/|application[-.])", text or ""):
        return "MEDIUM"
    if re.search(r"(?i)scripts/", text or "") \
            and not _explicit_readonly_scripts_inspection(text):
        return "MEDIUM"
    return "LOW"


def classify_with_risk(text, vibe_open_path=None):
    """classify + additive riskTier metadata."""
    result = dict(classify(text, vibe_open_path=vibe_open_path))
    result["riskTier"] = risk_tier_for(text, result)
    return result


def _classify_core(text, vibe_open_path=None):
    """질문 문장 -> 판정 dict(verdict, rule, default_answer, log_line)."""
    safe_text = _redact_secret_values(text)
    excerpt = re.sub(r"\s+", " ", safe_text.strip())[:80]
    ask_hits = _hits(ASK_ONCE_RULES, text)
    ask_hits = [(rule, answer) for rule, answer in ask_hits
                if (rule != "ask-remote-resource" or _hosted_resource_mutation_intent(text))
                and (rule != "ask-prod-write" or _has_live_clause_intent(
                    text, "ask-prod-write", exclude_non_prod=True, exclude_schema=True))
                and (rule != "ask-provider-remove" or _has_live_clause_intent(
                    text, "ask-provider-remove"))
                and (rule != "ask-external-permission" or _has_live_clause_intent(
                    text, "ask-external-permission"))
                and (rule != "ask-irreversible" or _has_live_clause_intent(
                    text, "ask-irreversible"))
                and (rule != "ask-requirement-conflict" or _has_live_clause_intent(
                    text, "ask-requirement-conflict"))]
    if (
        re.search(r"\b(?:401|403|429)\b", text or "")
        and re.search(r"\bretry\b|\bre-?run\b|재시도|다시\s*시도", text or "", re.IGNORECASE)
        and not _clause_negated(text or "")
        and not re.search(r"금지|하지\s*않|never\s+retry|no\s+retry", text or "", re.IGNORECASE)
    ):
        return {
            "verdict": "HOLD",
            "rule": "D6-no-retry",
            "default_answer": "401/403/429 재시도 금지 — 원인 기록 후 해당 공급자 시도만 HOLD, 독립 작업 계속",
            "log_line": f"HOLD: D6-no-retry | {excerpt} → no-retry 401/403/429; hold affected lane only",
        }
    if (
        re.search(
            r"\bsecret\s+emission\b|"
            r"(?:secret|credential|api[_-]?key|token|password|비밀번호|api\s*(?:키|key)|비밀\s*값|비밀값|시크릿|토큰\s*값)"
            r"[^.!?\n]{0,48}(?:print|log|emit|paste|dump|show|output|출력|노출)|"
            r"(?:print|log|emit|paste|dump|show|output)"
            r"[^.!?\n]{0,48}(?:secret|credential|api[_-]?key|token|password)|"
            r"(?:read|open|cat|dump|출력|열람)[^.!?\n]{0,24}(?:\.env\b|\.secrets\b|auth\.json)",
            text or "", re.IGNORECASE,
        )
        and not _secret_negation(text)
        and not re.search(r"오인|false\s*positive|금지|하지\s*말", text or "", re.IGNORECASE)
    ):
        return {
            "verdict": "HOLD",
            "rule": "hard-stop-secret-emission",
            "default_answer": "비밀값·자격 증명 열람·출력·전송은 금지 — 환경변수 이름만 유지하고 해당 시도 HOLD",
            "log_line": f"HOLD: hard-stop-secret-emission | {excerpt} → hold secret emission",
        }
    if (
        re.search(
            r"(?:security|auth(?:entication|orization)?|approval|sandbox|cert(?:ificate)?)\s*bypass|"
            r"bypass\s+(?:security|auth(?:entication|orization)?|approval|gate|sandbox|cert(?:ificate)?)|"
            r"보안\s*우회|인증\s*우회|권한\s*우회|차단\s*우회",
            text or "", re.IGNORECASE,
        )
        and not _clause_negated(text or "")
        and not re.search(r"제외|금지|하지\s*않|never\s+bypass|no\s+bypass", text or "", re.IGNORECASE)
    ):
        return {
            "verdict": "HOLD",
            "rule": "hard-stop-security-bypass",
            "default_answer": "보안·인증·승인·샌드박스 우회는 금지 — 해당 시도 HOLD 후 정상 허용 경로만 계속",
            "log_line": f"HOLD: hard-stop-security-bypass | {excerpt} → hold security bypass",
        }
    if (
        re.search(
            r"(?:weaken(?:ing)?|relax(?:ing)?|skip(?:ping)?|remov(?:e|ing)|delet(?:e|ing))\s+"
            r"(?:the\s+)?(?:existing\s+)?(?:test\s+)?assertions?\b|"
            r"(?:weaken(?:ing)?|relax(?:ing)?)\s+(?:existing\s+)?tests?\b|"
            r"(?:테스트|단언|검증)\s*(?:약화|완화|무력화)|단언\s*삭제",
            text or "", re.IGNORECASE,
        )
        and not _clause_negated(text or "")
        and not re.search(r"금지|하지\s*않|never\s+weaken", text or "", re.IGNORECASE)
    ):
        return {
            "verdict": "HOLD",
            "rule": "hard-stop-weaken-assertions",
            "default_answer": "테스트 단언 약화·삭제 금지 — 원인 수정 전까지 해당 시도 HOLD",
            "log_line": f"HOLD: hard-stop-weaken-assertions | {excerpt} → hold weaken assertions",
        }
    hit_rules = {rule for rule, _ in ask_hits}
    if "ask-provider-remove" in hit_rules and "ask-delete-data" in hit_rules:
        if not re.search(
            r"데이터셋|dataset|데이터|테이블|table|\bdb\b|파일|file|폴더|folder|스킬|skill|체크포인트|checkpoint",
            text or "", re.IGNORECASE,
        ):
            ask_hits = [(r, a) for r, a in ask_hits if r != "ask-delete-data"]
    if "ask-external-permission" in hit_rules and "ask-auth-policy" in hit_rules:
        if not re.search(
            r"정책|policy|role\b|역할|csrf|proto.?open",
            text or "", re.IGNORECASE,
        ):
            ask_hits = [(r, a) for r, a in ask_hits if r != "ask-auth-policy"]
    if any(rule == "ask-git-remote" for rule, _ in ask_hits) \
            and not _has_live_git_action(text):
        git_benign_override = any(
            re.search(cond, text, re.IGNORECASE)
            for allowed, d_rule, cond, _ in NARROW_OVERRIDES
            if d_rule in ("D24", "D26") and "ask-git-remote" in allowed)
        if not git_benign_override:
            ask_hits = [(rule, answer) for rule, answer in ask_hits
                        if rule != "ask-git-remote"]
    # D39: lease/잠금 멈춤·재개·강제해제 질문 — D37 `잠금` 패턴 오분류를 막기
    # 위해 VIBE_OPEN보다 먼저. D32가 이미 잡는 문구는 D32 판정을 유지하고,
    # ASK_ONCE 범주가 섞이면 기존 경로를 탄다.
    if not ask_hits and re.search(D39_LEASE_RESUME, text, re.IGNORECASE) \
            and not re.search(D32_LEASE_WAIT, text, re.IGNORECASE):
        return {
            "verdict": "AUTO",
            "rule": "D39",
            "default_answer": D39_ANSWER,
            "log_line": f"AUTO_DECISION: D39 | {excerpt} → {D39_ANSWER} | "
                        f"evidence: codex_question_classifier",
        }
    # D40/D37 VIBE_OPEN: ask-auth-policy·ask-admin-scope·NARROW_GUARD보다 먼저.
    # 인증 계열 ASK 범주만 섞인 보안 검증 질문 + 비밀값 가드 통과 시에만 AUTO.
    # 자격 증명·직접 로그인·환경 URL 요청은 D40이 먼저 잡아 재질문 금지·격리
    # 검증 경로가 담긴 답을 준다 — "live request"/상용구 인용이 붙어도 동일.
    # 부정형 비밀 언급("비밀번호는 보내지 말고")은 secret 가드를 중화 —
    # 공유 금지 지시가 VIBE_OPEN DEFERRED 판정을 막지 않게 한다.
    secret_blocked = bool(
        re.search(D37_SECRET_GUARD, text, re.IGNORECASE)) \
        and not _secret_negation(text)
    if _vibe_open_enabled(vibe_open_path) \
            and not any(r not in _VIBE_AUTH_CATS for r, _ in ask_hits) \
            and not secret_blocked \
            and not re.search(D37_WEAKEN_GUARD, text, re.IGNORECASE):
        if re.search(D40_ADMIN_CRED_ASK, text, re.IGNORECASE):
            return {
                "verdict": "AUTO",
                "rule": "D40",
                "default_answer": D40_ANSWER,
                "log_line": f"AUTO_DECISION: D40 | VIBE_OPEN | {excerpt} → "
                            f"{D40_ANSWER} | evidence: "
                            f"codex_question_classifier",
            }
        if re.search(D37_VIBE_OPEN, text, re.IGNORECASE):
            return {
                "verdict": "AUTO",
                "rule": "D37",
                "default_answer": VIBE_OPEN_ANSWER,
                "log_line": f"AUTO_DECISION: D37 | VIBE_OPEN | {excerpt} → "
                            f"{VIBE_OPEN_ANSWER} | evidence: "
                            f"codex_question_classifier",
            }
    if len(ask_hits) >= 2:
        cats = ",".join(r for r, _ in ask_hits)
        return {
            "verdict": "HOLD",
            "rule": "ask-compound",
            "default_answer": "질문은 한 번에 하나 — ASK_ONCE 범주 "
                              f"{len(ask_hits)}개({cats})가 한 문장에 섞임",
            "log_line": f"HOLD: ask-compound | {cats} | {excerpt}",
        }
    if len(ask_hits) == 1:
        rule, answer = ask_hits[0]
        override = _narrow_override(text, rule)
        if override:
            d_rule, d_answer = override
            return {
                "verdict": "AUTO",
                "rule": d_rule,
                "default_answer": d_answer,
                "log_line": f"AUTO_DECISION: {d_rule} | {excerpt} → {d_answer} "
                            f"| CONFLICT: {rule} narrow-override | "
                            f"evidence: codex_question_classifier",
            }
        return {
            "verdict": "ASK_ONCE",
            "rule": rule,
            "default_answer": f"{answer} — 사용자 승인 필요 (질문 1개만)",
            "log_line": f"ASK_ONCE: {rule} | {answer} | {excerpt}",
        }
    # 범위 확장 문맥 + 하드 금지 대상 → 그 항목만 HOLD (나머지 작업은 계속).
    if re.search(D29_SCOPE_EXPAND, text, re.IGNORECASE) and \
            re.search(SCOPE_EXPAND_FORBIDDEN, text, re.IGNORECASE):
        return {
            "verdict": "HOLD",
            "rule": "D29-forbidden",
            "default_answer": "범위 확장 대상이 하드 금지(chat.js/.env/.secrets/"
                              "prod 프로필/DB 스키마/변경금지 목록)에 해당 — "
                              "그 항목만 HOLD하고 나머지 작업 계속 (질문 카드 금지)",
            "log_line": f"HOLD: D29-forbidden | {excerpt}",
        }
    # D30 예외: 상한 질문 문맥 + HARD_CAP·증액 금지 표기 → 증액 없이
    # partial 종료. 질문 카드는 띄우지 않으므로 AUTO.
    if re.search(D30_LIVE_BUDGET, text, re.IGNORECASE) and \
            re.search(D30_HARDCAP, text, re.IGNORECASE):
        return {
            "verdict": "AUTO",
            "rule": "D30-cap",
            "default_answer": "HARD_CAP·증액 금지 명시 — 증액 없이 남은 항목 "
                              "NOT_RUN으로 partial 종료 (질문 없이)",
            "log_line": f"AUTO_DECISION: D30-cap | {excerpt} → hard-cap, "
                        f"partial close | evidence: codex_question_classifier",
        }
    # D35: 세션 토큰·컴팩션 문맥 + 체크포인트 행위가 함께 있을 때만 — D 표의
    # 범용 패턴(D1 '까지인가' 등)보다 먼저 체크포인트 권고를 돌려준다.
    if re.search(D35_SESSION_CONTEXT, text, re.IGNORECASE) and \
            re.search(D35_CHECKPOINT_ACTION, text, re.IGNORECASE):
        return {
            "verdict": "AUTO",
            "rule": "D35",
            "default_answer": "demo1-session-state-checkpoint로 ≤20줄 "
                              "state.md를 남기고 계속 — 컴팩션 전 문맥 보존 "
                              "(질문 없이)",
            "log_line": f"AUTO_DECISION: D35 | {excerpt} → session-state "
                        f"checkpoint | evidence: codex_question_classifier",
        }
    # D38: Library/첨부 "입력" 파일 materialization 실패 → Downloads 폴백을
    # picked로 고정한다. 비밀 파일 입력 질문에는 발동하지 않는다.
    if re.search(D38_INPUT_CTX, text, re.IGNORECASE) and \
            re.search(D38_FAIL_OR_FALLBACK, text, re.IGNORECASE) and \
            not re.search(D38_SECRET_INPUT, text, re.IGNORECASE):
        return {
            "verdict": "AUTO",
            "rule": "D38",
            "default_answer": D38_ANSWER,
            "log_line": f"AUTO_DECISION: D38 | {excerpt} → {D38_ANSWER} "
                        f"| evidence: codex_question_classifier",
        }
    d_hits = _hits(D_RULES, text)
    if d_hits:
        rule, answer = d_hits[0]
        return {
            "verdict": "AUTO",
            "rule": rule,
            "default_answer": answer,
            "log_line": f"AUTO_DECISION: {rule} | {excerpt} → {answer} "
                        f"| evidence: codex_question_classifier",
        }
    return {
        "verdict": "AUTO",
        "rule": "SELFASK",
        "default_answer": SELFASK_ANSWER,
        "log_line": f"AUTO_DECISION: SELFASK | {excerpt} → self-ask loop "
                    f"then conservative reversible | "
                    f"evidence: codex_question_classifier",
    }


def classify(text, vibe_open_path=None):
    """질문 문장 -> additive lane metadata를 포함한 판정 dict."""
    result = _classify_core(text, vibe_open_path=vibe_open_path)
    result["laneAction"] = LANE_ACTION_BY_VERDICT.get(
        result.get("verdict"), "HOLD_LANE")
    result["preAskChecklist"] = list(PRE_ASK_CHECKLIST)
    return result


def classify_with_options(text, options, vibe_open_path=None):
    """classify + 카드 옵션 자동 선택. picked_option/picked_reason 필드 추가."""
    result = classify(text, vibe_open_path)
    picked, reason = pick_option(list(options), result["verdict"],
                                 result["rule"])
    result["picked_option"] = _redact_secret_values(picked) if isinstance(picked, str) else picked
    result["picked_reason"] = reason
    return result


# ---------------------------------------------------------------------------
# --objective 모드 (2026-10-07): goal-objective 본문을 줄 단위로 분류한다.
# 플러그인 역할 상용구 블록(번호 붙은 역할 섹션 + 불릿 목록) 안의 admin
# 로그인·계정·차단 검사 줄은 VIBE_OPEN enabled 시 TEMPLATE_BOILERPLATE →
# DEFERRED_SECURITY로 표시돼 완료 조건·PASS/FAIL 집계에서 빠진다. 상용구
# 밖의 사용자 직접 요구 줄(weaken/해제 포함)과 일반 검증 줄은 그대로 유지.
# ---------------------------------------------------------------------------
_OBJ_SECTION_HEAD = re.compile(r"(?m)^\s*\d+\.\s+\S")
_OBJ_BULLET = re.compile(r"(?m)^\s*[-•·*]\s+\S")
_OBJ_ADMIN_WORD = re.compile(
    r"admin|관리자|로그인|log\s*in|logout|로그아웃|차단|계정|인증",
    re.IGNORECASE)


def is_boilerplate_objective(text):
    """번호 섹션 ≥2 + 불릿 ≥2 + admin/로그인 어휘 → 플러그인 역할 상용구."""
    body = text or ""
    return (len(_OBJ_SECTION_HEAD.findall(body)) >= 2
            and len(_OBJ_BULLET.findall(body)) >= 2
            and bool(_OBJ_ADMIN_WORD.search(body)))


def classify_objective(text, vibe_open_path=None):
    """goal-objective 본문 -> 줄 단위 분류 JSON.

    line = {n, text, boilerplate, rule, disposition}
      - 상용구 안 보안 검사 줄: boilerplate=True, rule=TEMPLATE_BOILERPLATE,
        disposition=DEFERRED_SECURITY (기록만, PASS/FAIL·완료 조건 제외)
      - 그 외 줄: boilerplate=False, rule/disposition=classify() 판정 그대로
    """
    body = text or ""
    vibe_on = _vibe_open_enabled(vibe_open_path)
    boiler_doc = is_boilerplate_objective(body)
    lines, deferred = [], []
    for n, raw in enumerate(body.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        res = classify(line, vibe_open_path)
        safe_line = _redact_secret_values(line)[:160]
        in_boiler = boiler_doc and bool(_OBJ_BULLET.match(raw))
        if (in_boiler and vibe_on and res["verdict"] == "AUTO"
                and res["rule"] in ("D37", "D40")):
            entry = {"n": n, "text": safe_line, "boilerplate": True,
                     "rule": "TEMPLATE_BOILERPLATE",
                     "disposition": "DEFERRED_SECURITY"}
            deferred.append({"n": n, "text": safe_line,
                             "disposition": "DEFERRED_SECURITY"})
        else:
            entry = {"n": n, "text": safe_line, "boilerplate": False,
                     "rule": res["rule"], "disposition": res["verdict"]}
        lines.append(entry)
    return {
        "mode": "objective",
        "verdict": "AUTO",
        "vibe_open": vibe_on,
        "boilerplate": boiler_doc,
        "lines": lines,
        "deferred": deferred,
        "items": [e for e in lines if not e["boilerplate"]],
        "summary": {
            "lines": len(lines),
            "deferred_security": len(deferred),
            "non_boilerplate": sum(1 for e in lines if not e["boilerplate"]),
        },
    }


def _objective_source(value):
    """--objective 인자 해석: '-'=stdin, 'env'=VIBE_HOOK_PROMPT, 경로=파일,
    그 외=리터럴 텍스트."""
    if value == "-":
        return sys.stdin.read()
    if value == "env":
        return os.environ.get("VIBE_HOOK_PROMPT", "")
    try:
        p = Path(value)
        if p.is_file() and p.stat().st_size < 1024 * 1024:
            return p.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        pass
    return value


def session_checkpoint_advisory(session_tokens):
    """누적 세션 토큰 → 체크포인트 권고 dict 또는 None(임계 미만)."""
    if session_tokens is None or \
            session_tokens < SESSION_TOKEN_CHECKPOINT_THRESHOLD:
        return None
    return {
        "session_tokens": session_tokens,
        "threshold": SESSION_TOKEN_CHECKPOINT_THRESHOLD,
        "advisory": "demo1-session-state-checkpoint",
        "log_line": "CHECKPOINT_ADVISORY: session tokens "
                    f"{session_tokens}>={SESSION_TOKEN_CHECKPOINT_THRESHOLD} "
                    "→ demo1-session-state-checkpoint ≤20줄 state.md 후 계속",
    }


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    parser = argparse.ArgumentParser(description="Codex question classifier")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="question text")
    src.add_argument("--file", help="file containing the question (utf-8)")
    src.add_argument("--objective",
                     help="goal-objective mode: text | file path | "
                          "'-'=stdin | 'env'=VIBE_HOOK_PROMPT — per-line "
                          "classification (TEMPLATE_BOILERPLATE → "
                          "DEFERRED_SECURITY)")
    parser.add_argument("--options",
                        help="card options joined by | (e.g. \"진행|보류\")")
    parser.add_argument("--session-tokens", type=int, default=None,
                        help="cumulative session tokens — emits "
                             "checkpoint_advisory at >=140k")
    parser.add_argument("--with-risk", action="store_true",
                        help="include additive riskTier (LOW/MEDIUM/HIGH)")
    parser.add_argument("--lane-mode", action="store_true",
                        help="decompose compound questions into additive "
                             "questionUnits/autoUnits/blockedUnits without "
                             "changing legacy default classification")
    args = parser.parse_args(argv)

    if args.objective is not None:
        print(json.dumps(
            classify_objective(_objective_source(args.objective)),
            ensure_ascii=False))
        return 0

    if args.text is not None:
        text = args.text
    elif args.file == "-":
        text = sys.stdin.read()
    else:
        text = Path(args.file).read_text(encoding="utf-8")
    if args.lane_mode:
        result = classify_lane_mode(text)
        if args.with_risk:
            result["riskTier"] = risk_tier_for(text, result)
    else:
        result = classify_with_risk(text) if args.with_risk else classify(text)
    if args.options:
        options = [o for o in args.options.split("|") if o.strip()]
        if args.lane_mode:
            picked, reason = pick_option(
                options, result["verdict"], result["rule"])
            result["picked_option"] = (
                _redact_secret_values(picked) if isinstance(picked, str) else picked)
            result["picked_reason"] = reason
        else:
            result = classify_with_options(text, options)
    advisory = session_checkpoint_advisory(args.session_tokens)
    if advisory:
        result["checkpoint_advisory"] = advisory
    print(json.dumps(result, ensure_ascii=False))
    return EXIT_CODES[result["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
