#!/usr/bin/env python3
"""지시서 점검: R5/R6/R7/R9/R11/R13/R22 위반을 찾는다. 사용: brief_lint.py <file>"""
import re, sys, hashlib, os
p = sys.argv[1]; raw = open(p, 'rb').read(); t = raw.decode('utf-8')
name = os.path.basename(p)
m = re.match(r'PASTE_([A-Z]+)_(.+)_(\d{8})\.txt$', name)
agent = m.group(1) if m else '?'
errs, warns = [], []
if not m: errs.append('파일 이름이 PASTE_<AGENT>_<topic>_<yyyymmdd>.txt 형식이 아님')
lines = [l for l in t.splitlines() if l.strip()]
head = '\n'.join(lines[:3]); tail = '\n'.join(lines[-3:])
if '[ANTI-STOP]' not in head: errs.append('맨 위 [ANTI-STOP] 없음')
if '[ANTI-STOP]' not in tail: errs.append('맨 아래 [ANTI-STOP] 없음')
if 'Set-Location' not in t: errs.append('첫 명령 Set-Location 없음')
order = ['한 줄 목표', '확인된 사실', '공통 규칙', 'HOLD', 'ASK_ONCE', '절대 금지', 'Acceptance', '보고 형식']
_off=0; hl=[]
for _l in t.splitlines(True):
    hl.append((_off, re.sub(r'^[\s#\d.)]*', '', _l))); _off+=len(_l)
def hpos(k):
    for i, h in hl:
        if h.startswith(k): return i
    return -1
pos = [hpos(k) for k in order]
for k, i in zip(order, pos):
    if i < 0: errs.append(f'섹션 없음: {k}')
seen = [i for i in pos if i >= 0]
if seen != sorted(seen): errs.append('섹션 순서가 R7과 다름')
if not re.search(r'외부 API:', t[t.find('보고 형식'):] if '보고 형식' in t else ''): errs.append('보고 형식 첫 줄 `외부 API:` 없음')
if re.search(r'abandonware3', t, re.I): errs.append('옛 저장소 이름 언급(R5)')
if re.search(r'agent-prompts\\[^\s]*BRIEF\.txt', t) and '않' not in t: warns.append('agent-prompts BRIEF.txt 사본 언급(R6 폐기)')
if re.search(r'-Action\s+(acquire|release)', t): errs.append('source_edit_session -Action acquire/release는 없음(R7b)')
if re.search(r'해시가?\s*(시작|처음).{0,10}(끝|마지막).{0,6}같', t): errs.append('보호 파일 해시 동일 조건(R22: 쓴 횟수=0으로)')
if re.search(r'보호 (파일|대상)에 쓴 횟수', t) and not re.search(r'변경 금지\(보호 대상', t) and not re.search(r'보호 대상\(.{3,}\)에 쓴 횟수', t): errs.append('보호 범위가 열거되지 않음(R22b: 변경 금지(보호 대상) 줄에 열거하거나 Acceptance 괄호에 명시)')
for k in ['push', 'add -A', 'remote', '전체 테스트', 'PROTO_OPEN', '.env']:
    if k not in t: warns.append(f'금지 목록에 "{k}" 없음(R11)')
if not re.search(r'상한|cap', t, re.I): warns.append('라이브 호출 상한 없음(R13)')
if not re.search(r'401', t): warns.append('401/403/429 무재시도 문구 없음(R13)')
has_skill = bool(re.search(r'^@\S+', t, re.M))
if agent == 'DEVIN' and not t.lstrip().startswith('@'): errs.append('Devin 지시서 맨 위 @skill 줄 없음(R9)')
if agent != 'DEVIN' and has_skill: errs.append('Devin 외 지시서에 @skill 줄(R9)')
if agent == 'DEVIN':
    sk = re.findall(r'@([\w-]+)', t.splitlines()[0])
    if len(sk) != len(set(sk)): errs.append('@skill 중복')
if re.search(r'(sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,})', t): errs.append('비밀값처럼 보이는 문자열')
if re.search(r'dangerously|skip-permissions|full-access', t) and '금지' not in t: warns.append('skip-permissions/full-access 권장처럼 보임')
if '<' in t and re.search(r'<(파일 목록|THE ONE|file:line|무엇을)', t): warns.append('템플릿 자리표시자 남음')
print(f'{name}  {len(raw):,} B  sha12 {hashlib.sha256(raw).hexdigest()[:12]}  agent={agent}')
for e in errs: print('  ERR ', e)
for w in warns: print('  WARN', w)
print('  RESULT', 'FAIL' if errs else ('PASS(경고 있음)' if warns else 'PASS'))
sys.exit(1 if errs else 0)

