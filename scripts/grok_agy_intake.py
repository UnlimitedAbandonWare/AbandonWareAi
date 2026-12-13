#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""grok_agy_intake: Grok CLI user input -> Devin briefs (stdlib only).

Port of toolkit-targeter/adapters/agy_intake.py from Antigravity transcripts to
Grok CLI session history.

Signal  : ~/.grok/sessions/<percent-encoded-cwd>/<session-uuid>/chat_history.jsonl
          lines with type="user" AND a numeric prompt_index. content is a list of
          {"type":"text","text":"<user_query>...</user_query>"} items (or a plain
          string). Synthetic turns (synthetic_reason set, e.g. system_reminder,
          and the injected user_info block which has no prompt_index) are skipped.
          summary.json carries {"info": {"id", "cwd"}, "created_at"}.
          Watermark = (session_id, prompt_index).
Skips   : sessions whose decoded cwd has a grok-telegram / grok-work / work path
          component (grok-telegram/work sessions are not Devin intake surfaces).
Flow    : new input -> grace window (default 6 min) -> if the grok session itself
          already called Devin (assistant tool_calls matching DEVIN_CALL_RE)
          mark grok-handled and skip -> else dedupe by text hash (6h window),
          split (headings / numbered / bullets / size) into <=6 file-disjoint
          sub-briefs, write PASTE_DEVIN_grok-NN-*.txt ("상태: QUEUED #6xx",
          owner: grok) into Downloads (the dispatcher inbox).
Safety  : sub-brief write scope = its own result folder + (only) repo files the
          user's text names explicitly; no named file -> research/proposal-only.
          Never writes without --live. Bootstraps at "now" (existing history is
          never replayed; a session first seen after bootstrap only replays if
          the session itself was created after bootstrap). Add-only.
CLI     : --once [--live] [--dry-run] [--status] [--selftest] [--bootstrap]
          --sessions-dir --outbox --repo --ledger --no-kick  (+ test overrides
          --runs --briefs-copy --grace-min --quiet-sec --kick-state --kick-cmd --quiet)
"""
import argparse, hashlib, json, os, re, subprocess, sys, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote, unquote

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
KST = timezone(timedelta(hours=9))
HOME = Path.home()

D_SESSIONS = str(HOME / ".grok" / "sessions")
D_OUTBOX = str(HOME / "Downloads")
D_REPO = str(REPO_ROOT)
D_RUNS = str(HOME / "grokbot-tools" / "devin-dispatch" / "runs")
D_STATE = HOME / "grokbot-tools" / "toolkit-targeter" / "state"
D_LEDGER = str(D_STATE / "grok-intake.json")
D_COPY = str(D_STATE / "grok-briefs")
D_KICK_STATE = str(D_STATE / "grok-kick.json")
KICK_DISABLE_FILE = D_STATE / "GROK_NO_KICK"   # create this file (or set GROK_NO_KICK=1, or pass --no-kick) to disable the kick
LOGS = Path(os.environ.get("GROK_AGY_INTAKE_LOG_DIR") or (D_STATE / "grok-intake-logs"))

OUTSTANDING_CAP = 999  # grok-owned briefs waiting+running; mirrors dispatch.config.json maxConcurrent=999
QUEUE_BASE = 600       # QUEUED #600..889 (drains before tt fan-out #900+)
WAIT_EXPIRE_H = 3      # a queued brief the dispatcher never started stops counting after this
GRACE_MIN = 6          # wait for the grok session to delegate by itself before we do
QUIET_SEC = 90         # chat_history must have been quiet this long (session not mid-turn)
STALE_HOURS = 6        # never launch a pending input later than this
DEDUP_HOURS = 6        # same normalized text inside this window is deduped
CTX_MAX_PRIOR = 3      # prior user inputs of the same session attached to short inputs
CTX_SHORT_CHARS = 60
MIN_SPLIT_CHARS = 300
SPLIT_CHARS = 1800
CHUNK_CHARS = 1200
MAX_PER_BATCH = 6
MAX_WRITE_PATHS = 8
MAX_AGE_H = 72         # ignore sessions whose chat_history is older than this
KICK_DEBOUNCE_SEC = 60
KICK_TASK = "DevinDispatchWatch"

PRIVATE_INPUT = re.compile(
    r"(?i)\b(?:bearer\s+\S+|(?:[\w-]*(?:api[_-]?key|password|secret|token))[\s]*[:=]\s*\S+|"
    r"sk-[a-z0-9_-]{16,}|gh[pousr]_[a-z0-9]{20,})|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
URL_RE = re.compile(r"https?://\S+")
IMPERATIVE_RE = re.compile(r"(해\s*줘|해\s*봐|해\s*뵈|해\s*라|해\s*주세요|하세요|해\s*줄래|해\s*줘요|부탁|만들어|고쳐|돌려|진행|바꿔|넣어|지워|붙여|ㄱㄱ|해\s*보자|하자|해야|[가-힣]해[.!~\s]*$|\b(fix|run|build|test|add|remove|delete|update|check)\b)", re.I)
ACTION_RE = re.compile(r"(삭제|설치|실행|배포|빌드|커밋|롤백|복구|테스트|개선|개량|수정|구현|최적화|리팩|점검|탐사|탐침|분석|추가|정리|설정|검증|작성|적용|제거|해결|보완|강화|구축|개발|조사|확인|생성|"
                       r"\bfix\b|implement|refactor|optimi[sz]e|\breview\b|investigate|\bbuild\b|\bcreate\b|\badd\b)", re.I)
QUESTION_RE = re.compile(r"(\?\s*$|(냐|나요|니까|까요|인가|할까|있어|돼|되나|어때)\s*[.]?$)")
DEVIN_CALL_RE = re.compile(r"PASTE_DEVIN|devin_dispatch|devin-go|devin_pool|agent-pool|devin\.(exe|cmd)|devin-run", re.I)
PATH_RE = re.compile(r"[A-Za-z0-9_:.\\/\-]+\.(?:java|py|ps1|psm1|js|ts|tsx|jsx|html|css|md|json|ya?ml|kts?|sql|properties|xml|txt|cs|sh|bat)\b")
DENY_RE = re.compile(r"(^|[\\/])(\.env[^\\/]*|chat\.js|auth\.json|uaw\.txt|agents\.md|gemini\.md|__patch_drop__|\.git|agent-queue|agent-handoff)([\\/]|$)"
                     r"|secret|token|credential|keystore|\.pem$|\.key$", re.I)
SKIP_DIRS = {".git", ".gradle", "build", "node_modules", "var", "data", "__patch_drop__", "dist", "out", ".idea", "__pycache__"}
SKIP_CWD_RE = re.compile(r"(?i)(?:^|[\\/])(?:grok-telegram|grok-work|work)(?:[\\/]|$)")
HEAD_RE = re.compile(r"^\s{0,3}#{1,4}\s+\S")
NUM_RE = re.compile(r"^\s{0,3}(?:\d{1,2}[.)]|[\u2460-\u2473]|[\uac00-\ud7a3][.)]|\(\d{1,2}\))\s+\S")
BUL_RE = re.compile(r"^[-*•]\s+\S")

SKILLS = ("@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-agy-devin-vibe-harmony "
          "@demo1-core-request-router @demo1-evidence-debugging @safe-source-edit @compile-verify-smoke "
          "@demo1-silent-failure-breaker @demo1-uaw-error-breaker @demo1-admin-powershell-relay @SKILL.md")


# ------------------------------------------------------------------ utils
def ts_kst(dt=None):
    return (dt or datetime.now(KST)).astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")

def log_event(**kw):
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        kw = {"ts": ts_kst(), "src": "grok_agy_intake", **kw}
        with open(LOGS / ("targeter-%s.jsonl" % datetime.now().strftime("%Y%m%d")), "a", encoding="utf-8") as f:
            f.write(json.dumps(kw, ensure_ascii=False) + "\n")
    except Exception:
        pass

QUIET = False

def say(tag, msg):
    line = "[%s] %s" % (tag, msg)
    if QUIET:
        try:
            LOGS.mkdir(parents=True, exist_ok=True)
            with open(LOGS / ("grok-intake-%s.log" % datetime.now().strftime("%Y%m%d")), "a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (ts_kst(), line))
        except Exception:
            pass
        return
    try:
        print(line)
    except Exception:
        pass

def load_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except Exception:
        return default

def save_json_atomic(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)

def write_bom(p, text):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8-sig", newline="\r\n")

def norm_hash(text):
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().lower().encode("utf-8")).hexdigest()[:16]

def parse_utc(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None

def slugify(text):
    words = re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", text)
    s = "-".join(w.lower() for w in words[:3])[:28]
    return s or "task"

def encode_cwd(cwd):
    return quote(cwd, safe="")

def decode_cwd(name):
    try:
        return unquote(name)
    except Exception:
        return name


# ------------------------------------------------------------------ chat_history
def read_events(p):
    out = []
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    out.append(json.loads(ln))
                except Exception:
                    pass
    except OSError:
        pass
    return out

def _content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return ""

def _unwrap_user_query(text):
    t = text.strip()
    m = re.search(r"<user_query>\s*(.*?)\s*</user_query>", t, re.S | re.I)
    if m:
        return m.group(1)
    if re.match(r"(?i)^\s*<user_query>", t):
        return re.sub(r"(?i)^\s*<user_query>", "", t).strip()
    return re.sub(r"<([A-Za-z_]+)>.*?</\1>", "", t, flags=re.S).strip()

def user_inputs(events):
    """explicit user turns: type=user, numeric prompt_index, not synthetic."""
    res = []
    for pos, o in enumerate(events):
        if o.get("type") != "user" or o.get("synthetic_reason"):
            continue
        pi = o.get("prompt_index")
        if not isinstance(pi, int) or isinstance(pi, bool) or pi < 0:
            continue
        res.append({"pos": pos, "step": pi, "text": _unwrap_user_query(_content_text(o.get("content")))})
    return res

def grok_delegated(events, pos, next_pos):
    """did the grok session itself call Devin between this user input and the next?"""
    for o in events[pos + 1: next_pos]:
        if o.get("type") != "assistant":
            continue
        tc = o.get("tool_calls")
        if tc and DEVIN_CALL_RE.search(json.dumps(tc, ensure_ascii=False)):
            return True
    return False


_CHIT = {"mtime": None, "re": None, "words": 0}
_KEEP_RE = re.compile(r"[^0-9A-Za-zㄱ-ㆎ가-힣]")
_BUILTIN_CHIT = ["ㅎㅇ", "안녕", "고마워", "감사", "ㅇㅋ", "오케이", "넵", "응", "굿", "좋아", "ok", "thanks", "lol", "hi"]
CHITCHAT_FILE = HERE / "grok_chitchat.json"

def _chitchat_words():
    try:
        mt = CHITCHAT_FILE.stat().st_mtime
    except OSError:
        mt = -1
    if _CHIT["mtime"] != mt:
        words = _BUILTIN_CHIT
        try:
            words = json.loads(CHITCHAT_FILE.read_text(encoding="utf-8-sig")).get("words", words)
        except Exception:
            pass
        ws = sorted({_KEEP_RE.sub("", str(w)).lower() for w in words if _KEEP_RE.sub("", str(w))}, key=len, reverse=True)
        _CHIT["re"] = re.compile("|".join(re.escape(w) for w in ws)) if ws else None
        _CHIT["mtime"] = mt
        _CHIT["words"] = len(ws)
    return _CHIT["re"]

def is_chitchat(text):
    """True only when nothing but greetings/acks/thanks/laughs/fillers is left (whitelist), or the text is empty."""
    s = _KEEP_RE.sub("", URL_RE.sub("", text)).lower()
    if not s:
        return True
    if re.fullmatch(r"[ㄱ-ㆎ]+", s) and not re.fullmatch(r"ㄱ+", s):
        return True                                  # jamo-only (ㅋㅋㅋ ㅎㅎ ㅇㅇ ㅠㅠ) ; ㄱㄱ = "go" is NOT chit-chat
    rx = _chitchat_words()
    rest = rx.sub("", s) if rx else s
    return re.sub(r"[ㅋㅎㅠㅜㅇ]+", "", rest) == ""      # leftover laugh/cry jamo next to whitelist words is still chit-chat

def classify(text):
    t = text.strip()
    low = t.lower()
    if "[no-devin]" in low or "[no-auto]" in low:
        return False, "opt-out"
    if "PASTE_DEVIN_grok-" in t or t.startswith("[GROK-AUTO]"):
        return False, "self-generated"
    s = re.sub(r"\s+", " ", URL_RE.sub("", t)).strip()
    if is_chitchat(t):
        return False, "chit-chat"
    if IMPERATIVE_RE.search(s):
        return True, "imperative"
    if ACTION_RE.search(s) and not QUESTION_RE.search(s):
        return True, "action"
    return False, "no-action/question-only"

def grok_classify(text):
    if PRIVATE_INPUT.search(text):
        return False, "private-input"
    return classify(text)


# ------------------------------------------------------------------ splitter
def _merge_to_limit(groups, limit):
    groups = list(groups)
    while len(groups) > limit and len(groups) > 1:
        best = min(range(len(groups) - 1), key=lambda i: len(groups[i]) + len(groups[i + 1]))
        groups[best:best + 2] = [groups[best] + "\n\n" + groups[best + 1]]
    return groups

def split_text(text, limit=MAX_PER_BATCH):
    """returns (mode, shared_preamble, [section texts]) with len(sections) <= limit"""
    text = text.strip()
    lines = text.splitlines()
    if len(text) >= MIN_SPLIT_CHARS:
        for name, rx in (("heading", HEAD_RE), ("numbered", NUM_RE), ("bullet", BUL_RE)):
            idx = [i for i, l in enumerate(lines) if rx.match(l)]
            if len(idx) < 2:
                continue
            pre = "\n".join(lines[:idx[0]]).strip()
            secs = ["\n".join(lines[a:b]).strip() for a, b in zip(idx, idx[1:] + [len(lines)])]
            fixed = []
            for s in secs:
                if fixed and len(s) < 40:
                    fixed[-1] += "\n" + s
                else:
                    fixed.append(s)
            if len(fixed) >= 2 and sum(len(s) for s in fixed) / len(fixed) >= 60:
                return name, pre, _merge_to_limit(fixed, limit)
    if len(text) > SPLIT_CHARS:
        paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
        chunks, cur = [], ""
        for p in paras:
            if cur and len(cur) + len(p) > CHUNK_CHARS:
                chunks.append(cur.strip())
                cur = ""
            cur += p + "\n\n"
        if cur.strip():
            chunks.append(cur.strip())
        if len(chunks) >= 2:
            return "size", "", _merge_to_limit(chunks, limit)
    return "single", "", [text]


# ------------------------------------------------------------------ path scope
class RepoIndex:
    def __init__(self, repo):
        self.repo = Path(repo)
        self._idx = None

    def _build(self):
        self._idx = {}
        for root, dirs, files in os.walk(self.repo):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                self._idx.setdefault(f.lower(), []).append(os.path.join(root, f))

    def resolve(self, cand):
        """-> (relpath or None, reason)"""
        c = cand.strip().strip(".,;:()[]'\"`")
        if not c:
            return None, "empty"
        p = Path(c)
        full = None
        if p.is_absolute():
            full = p
        elif re.search(r"[\\/]", c):
            full = self.repo / c.replace("/", os.sep)
        else:
            if self._idx is None:
                self._build()
            hits = self._idx.get(c.lower(), [])
            if len(hits) != 1:
                return None, "bare-name-%s" % ("missing" if not hits else "ambiguous")
            full = Path(hits[0])
        try:
            full = full.resolve()
            rel = full.relative_to(self.repo.resolve())
        except Exception:
            return None, "outside-repo"
        if not full.is_file():
            return None, "not-a-file"
        rels = str(rel).replace("\\", "/")
        if DENY_RE.search(rels):
            return None, "protected"
        return rels, "ok"

def extract_paths(section, ri):
    seen, res, rejected = set(), [], []
    for m in PATH_RE.finditer(section):
        rel, why = ri.resolve(m.group(0))
        if rel and rel.lower() not in seen:
            seen.add(rel.lower())
            res.append(rel)
        elif not rel and why not in ("empty",):
            rejected.append("%s(%s)" % (m.group(0)[:50], why))
    return res, rejected


# ------------------------------------------------------------------ capacity
def outstanding(L, runs_dir, now_ts):
    """grok-owned briefs waiting for a run slot + running. Mutates ledger finals (caller saves)."""
    try:
        names = os.listdir(runs_dir)
    except OSError:
        names = []
    waiting = running = 0
    for name, b in L["briefs"].items():
        if b.get("final"):
            continue
        base = name[:-4] if name.lower().endswith(".txt") else name
        rds = [d for d in names if ("_" + base + "_") in d]
        if not rds:
            if now_ts - b.get("at_ts", now_ts) > WAIT_EXPIRE_H * 3600:
                b["final"] = "expired-never-started"
            else:
                waiting += 1
            continue
        done = any(os.path.exists(os.path.join(runs_dir, d, "verdict.txt")) or
                   os.path.exists(os.path.join(runs_dir, d, "exit_code.txt")) for d in rds)
        if done:
            b["final"] = "ran"
        else:
            running += 1
    return waiting, running


# ------------------------------------------------------------------ brief
def build_brief(*, name, n_queue, batch, i, N, mode, sid, step, at_kst, section, pre, request_md,
                repo, write_paths, read_paths, rejected, ctx=()):
    out_dir = "data/agent-handoff/grok-auto/%s/%02d" % (batch, i)
    out_files = ["%s/result.md" % out_dir, "%s/result.json" % out_dir]
    scope = out_files + list(write_paths)
    first = re.sub(r"\s+", " ", section.strip().splitlines()[0] if section.strip() else "")
    first = (re.sub(r"^[#\s\-*\d.)]+", "", first) or first)[:160]
    research = not write_paths
    L = []
    L.append(SKILLS)
    L.append("[ANTI-STOP] 끝까지 멈추지 말고 지시된 범위를 수행하고 검증하세요.")
    L.append("")
    L.append("# %s" % name[:-4])
    L.append("- 상태: QUEUED #%d" % n_queue)
    L.append("owner: grok")
    L.append("출처: Grok CLI 세션 사용자 입력 자동 트리거 | session %s prompt_index %s | %s KST | batch %s | 분할 %d/%d (%s)%s" %
             (sid[:8], step, at_kst, batch, i, N, mode, " | RESEARCH-ONLY(파일 미지정)" if research else ""))
    L.append("- Project Root: %s" % repo)
    L.append("Set-Location %s" % repo)
    L.append("외부 API: 0회 (실호출 0)")
    L.append("EFFORT: max (managed Devin primary; resolved by the dispatcher)")
    L.append("ledger: %s" % out_dir.replace("/", "\\") + "\\")
    L.append("")
    L.append("## 0. 한 줄 목표")
    L.append(first)
    L.append("")
    L.append("- 수정 허용: " + ", ".join(scope))
    L.append("- read-only: 위 허용 경로 외 모든 파일 (file-disjoint: 같은 batch 의 다른 sub-brief 와 경로가 겹치지 않음)" +
             ((" | 참고 읽기 전용 경로: " + ", ".join(read_paths)) if read_paths else ""))
    L.append("")
    L.append("## 사용자 요청 원문 (섹션 %d/%d)" % (i, N))
    L.append(section.strip())
    if ctx and len(re.sub(r"\s+", "", section)) < CTX_SHORT_CHARS:
        L.append("")
        L.append("## 대화 맥락 (같은 Grok 세션의 직전 사용자 입력, 참고용 -- 현재 요청이 짧아 지시어가 모호할 수 있음)")
        for k, c in enumerate(ctx, 1):
            L.append("- 직전 입력 %d: %s" % (k, c))
    if pre:
        L.append("")
        L.append("## 공통 맥락 (원문 머리말)")
        L.append(pre)
    if N > 1:
        L.append("")
        L.append("전체 원문(읽기 전용 참고): %s -- 형제 브리프 %d개가 나머지 섹션을 맡는다. 다른 섹션 범위는 건드리지 말 것." % (request_md, N - 1))
    L.append("")
    L.append("## 작업 단계")
    if research:
        L.append("D1: 요청 범위를 읽기 전용으로 조사(file:line 근거, 현재 상태, 원인/위험). 파일을 수정하지 말 것 (RESEARCH-ONLY: 수정할 파일이 원문에 명시되지 않음).")
        L.append("D2: %s/result.md 에 (a) 결론 (b) 근거 file:line (c) 수정이 필요하면 '다음 단계 제안: 파일 경로 + 변경 요지' 를 기록, result.json 에 {status, evidence[], proposed_files[]} 기록." % out_dir)
    else:
        L.append("D1: 허용 파일의 문제 원인을 확인하고 최소 단위로 수정한다 (추가 의존성/프레임워크 금지).")
        L.append("D2: 포커스 검증(해당 테스트/컴파일, RED -> GREEN) 수행. 전체 테스트 스위트(:test) 금지.")
        L.append("D3: %s/result.md + result.json 에 변경 요약과 증거(명령+exit code)를 기록." % out_dir)
    L.append("D4: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 단일 라인 보고 후 종료 (STATUS: DONE|PARTIAL|HOLD|FAILED).")
    if rejected:
        L.append("")
        L.append("(자동 범위 판정에서 제외된 경로: %s -- 필요하면 result.md 에 '제안'으로만 기록)" % ", ".join(rejected[:6]))
    L.append("")
    L.append("## 수용 조건 (Acceptance)")
    L.append("- A1: 허용 경로 안에서만 변경 (그 외 파일 무변경, 타 에이전트 lease 파일 수정 금지)")
    L.append("- A2: 미실행 항목은 NOT_RUN 으로 기록 (NOT_RUN 이 있으면 완료가 아님). Exit 0 은 DONE 이 아니다 -- 증거로 판정.")
    L.append("- A3: result.md / result.json 이 위 폴더에 존재")
    L.append("")
    L.append("## 절대 금지")
    L.append("- git push/commit/add -A/reset/stash 금지. .env/.secrets/토큰 열람·출력 금지. 외부 유료 API 실호출 금지. 401/403/429 재시도 금지.")
    L.append("- chat.js 수정 금지. 프로세스 kill/서버 재시작 금지. 같은 오류 2회 반복 시 방향 전환 후 ESCALATE 기록.")
    L.append("")
    L.append("[ANTI-STOP] 작업을 완료하고 보고서를 작성한 뒤 종료하세요.")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ dispatcher kick
def kick_dispatcher(a, n_written):
    """Wake the existing DevinDispatchWatch task right after briefs were written. Never spawns devin_dispatch.ps1
    itself, so the dispatcher keeps its own lock / maxConcurrent / RAM / file-disjoint / dedupe checks.
    Debounced to 1 kick per KICK_DEBOUNCE_SEC (state file). Returns a short status string."""
    if n_written <= 0:
        return "no-briefs"
    if a.no_kick or os.environ.get("GROK_NO_KICK") == "1" or KICK_DISABLE_FILE.exists():
        return "disabled"
    custom = a.kick_cmd
    if not custom and a.outbox != D_OUTBOX:
        return "skipped(non-default-outbox)"       # tests / alternate outboxes never wake the real dispatcher
    sp = Path(a.kick_state)
    st = load_json(sp, {})
    now = time.time()
    if now - float(st.get("last_kick_ts", 0)) < KICK_DEBOUNCE_SEC:
        return "debounced(%.0fs<%ds)" % (now - float(st.get("last_kick_ts", 0)), KICK_DEBOUNCE_SEC)
    if custom:
        argv = json.loads(custom)
    else:
        q = subprocess.run(["schtasks", "/Query", "/TN", KICK_TASK, "/FO", "CSV", "/NH"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if q.returncode != 0:
            return "task-missing(rc=%s)" % q.returncode
        if re.search(r"Running|실행 중", q.stdout):
            st.update({"last_kick_ts": now, "last_kick_at": ts_kst(), "last_result": "already-running"})
            save_json_atomic(sp, st)
            return "already-running(no 2nd start)"
        argv = ["schtasks", "/Run", "/TN", KICK_TASK]
    st.update({"last_kick_ts": now, "last_kick_at": ts_kst()})
    save_json_atomic(sp, st)                         # state BEFORE the action (crash cannot double-kick)
    r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    st["last_result"] = "rc=%s" % r.returncode
    save_json_atomic(sp, st)
    return "kicked(rc=%s)" % r.returncode


# ------------------------------------------------------------------ session scan
def scan_sessions(sessions_dir, max_age_h=MAX_AGE_H):
    """-> [{sid, cwd, path, mtime, ctime, created_ts}] for sessions with a fresh chat_history.
    grok-telegram/work sessions are skipped by decoded cwd."""
    now = time.time()
    res = []
    try:
        cwd_dirs = os.listdir(sessions_dir)
    except OSError:
        return res
    for enc in cwd_dirs:
        base = os.path.join(sessions_dir, enc)
        if not os.path.isdir(base):
            continue
        cwd = decode_cwd(enc)
        if SKIP_CWD_RE.search(cwd):
            continue
        try:
            sids = os.listdir(base)
        except OSError:
            continue
        for sid in sids:
            chat = os.path.join(base, sid, "chat_history.jsonl")
            try:
                st = os.stat(chat)
            except OSError:
                continue
            if now - st.st_mtime > max_age_h * 3600:
                continue
            summary = load_json(os.path.join(base, sid, "summary.json"), {})
            info = summary.get("info") if isinstance(summary, dict) else None
            real_sid = str(info.get("id")) if isinstance(info, dict) and info.get("id") else sid
            real_cwd = str(info.get("cwd")) if isinstance(info, dict) and info.get("cwd") else cwd
            if SKIP_CWD_RE.search(real_cwd):
                continue
            created = parse_utc(summary.get("created_at")) if isinstance(summary, dict) else None
            res.append({"sid": real_sid, "dir": sid, "cwd": real_cwd, "path": chat,
                        "mtime": st.st_mtime, "ctime": st.st_ctime,
                        "created_ts": created.timestamp() if created else None})
    return res


def acquire_lock(lock):
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        if lock.exists() and time.time() - lock.stat().st_mtime > 300:
            lock.unlink()
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except (FileExistsError, PermissionError, OSError):
        return False

def new_ledger():
    return {"v": 1, "src": "grok", "bootstrapped_at": None, "seq": 0,
            "sessions": {}, "pending": {}, "decisions": {}, "hashes": {}, "briefs": {}}


# ------------------------------------------------------------------ main loop
def run_once(a):
    sessions_dir, outbox, repo, runs = a.sessions_dir, a.outbox, a.repo, a.runs
    live = a.live and not a.dry_run
    now_ts = time.time()
    ledger_p = Path(a.ledger)
    L = load_json(ledger_p, None)
    fresh = L is None or not L.get("bootstrapped_at")
    if L is None:
        L = new_ledger()
    for k, v in new_ledger().items():
        L.setdefault(k, v)
    sessions = scan_sessions(sessions_dir)
    say("SCAN", "%d sessions (<= %dh, grok-telegram/work skipped) under %s" % (len(sessions), MAX_AGE_H, sessions_dir))

    # ---- bootstrap: record the current watermark, enqueue nothing
    if fresh or a.bootstrap:
        n = 0
        for s in sessions:
            ui = user_inputs(read_events(s["path"]))
            L["sessions"][s["sid"]] = {"seen": max([u["step"] for u in ui], default=-1),
                                       "mtime": s["mtime"], "cwd": s["cwd"]}
            n += 1
        L["bootstrapped_at"] = ts_kst()
        L["bootstrap_ts"] = now_ts
        if live:
            save_json_atomic(ledger_p, L)
        say("BOOTSTRAP", "%s: watermark set for %d sessions; no briefs created (history is never replayed)" %
            ("written" if live else "dry-run", n))
        if a.outbox == D_OUTBOX:
            log_event(event="bootstrap", sessions=n, live=live)
        return 0

    # ---- 1) register new user inputs
    boot_ts = float(L.get("bootstrap_ts") or 0)
    for s in sessions:
        sid = s["sid"]
        st = L["sessions"].get(sid)
        if (st and abs(st.get("mtime", 0) - s["mtime"]) < 1e-6
                and not any(k.startswith(sid + ":") for k in L["pending"])):
            continue
        ev = read_events(s["path"])
        ui = user_inputs(ev)
        seen = st["seen"] if st else -1
        if st is None:
            # session first seen after bootstrap: replay only if the session itself is new
            # (summary created_at / chat file creation time after the bootstrap watermark)
            created = s["created_ts"] if s["created_ts"] is not None else s["ctime"]
            if created is None or created <= boot_ts:
                seen = max([u["step"] for u in ui], default=-1)   # old session revived: no replay
        for u in ui:
            if u["step"] <= seen:
                continue
            key = "%s:%d" % (sid, u["step"])
            ok, why = grok_classify(u["text"])
            if not ok:
                L["decisions"][key] = {"status": "skip", "reason": why, "at": ts_kst()}
                say("SKIP", "%s %s (%s)" % (sid[:8], u["step"], why))
                continue
            prior = [re.sub(r"\s+", " ", x["text"]).strip()[:300] for x in ui if x["step"] < u["step"]][-CTX_MAX_PRIOR:]
            L["pending"][key] = {"sid": sid, "step": u["step"], "ctx": prior,
                                 "at_ts": s["mtime"], "text": u["text"], "why": why, "reg": ts_kst()}
            say("NEW", "%s prompt_index %s (%s)" % (sid[:8], u["step"], why))
        L["sessions"][sid] = {"seen": max([u["step"] for u in ui], default=seen),
                              "mtime": s["mtime"], "cwd": s["cwd"]}

    # ---- 2) evaluate pending
    smap = {s["sid"]: s for s in sessions}
    ri = RepoIndex(repo)
    waiting, running = outstanding(L, runs, now_ts)
    budget = OUTSTANDING_CAP - waiting - running
    say("CAP", "grok outstanding: waiting=%d running=%d cap=%d budget=%d" % (waiting, running, OUTSTANDING_CAP, budget))
    created = []
    for key in sorted(L["pending"], key=lambda k: L["pending"][k]["at_ts"]):
        pe = L["pending"][key]
        age = now_ts - pe["at_ts"]
        if age > STALE_HOURS * 3600:
            L["decisions"][key] = {"status": "stale", "at": ts_kst()}
            L["pending"].pop(key)
            say("STALE", key)
            continue
        if age < a.grace_min * 60:
            say("WAIT", "%s grace %.1f/%d min" % (key[:13], age / 60, a.grace_min))
            continue
        s = smap.get(pe["sid"])
        if s and now_ts - s["mtime"] < a.quiet_sec:
            say("WAIT", "%s session still active (%.0fs since last write)" % (key[:13], now_ts - s["mtime"]))
            continue
        ev = read_events(s["path"]) if s else []
        ui = user_inputs(ev)
        pos = next((u["pos"] for u in ui if u["step"] == pe["step"]), None)
        if pos is None:
            L["decisions"][key] = {"status": "gone", "at": ts_kst()}
            L["pending"].pop(key)
            say("GONE", key)
            continue
        nxt = min([u["pos"] for u in ui if u["step"] > pe["step"]], default=len(ev))
        if grok_delegated(ev, pos, nxt):
            L["decisions"][key] = {"status": "grok-handled", "at": ts_kst()}
            L["pending"].pop(key)
            say("HANDLED", "%s grok already called Devin itself -> no auto brief" % key[:13])
            continue
        h = norm_hash(pe["text"])
        he = L["hashes"].get(h)
        if he and now_ts - float(he.get("ts", 0)) <= DEDUP_HOURS * 3600:
            L["decisions"][key] = {"status": "dup", "of": he.get("key"), "at": ts_kst()}
            L["pending"].pop(key)
            say("DEDUPED", "%s same text as %s" % (key[:13], he.get("key")))
            continue
        allocation = min(MAX_PER_BATCH, budget)
        if allocation <= 0:
            say("DEFER", "%s no grok Devin budget (cap %d); stays pending" % (key[:13], OUTSTANDING_CAP))
            continue
        mode, pre, secs = split_text(pe["text"], limit=allocation)
        at_dt = datetime.fromtimestamp(pe["at_ts"], KST)
        batch = "grok-" + datetime.now(KST).strftime("%Y%m%d-%H%M%S") + "-" + pe["sid"][:4]
        # file-disjoint scope: a path belongs to the first section naming it
        claimed, plans = set(), []
        for si, sec in enumerate(secs, 1):
            paths, rej = extract_paths(sec, ri)
            mine = [x for x in paths if x.lower() not in claimed][:MAX_WRITE_PATHS]
            ro = [x for x in paths if x.lower() in claimed]
            claimed.update(x.lower() for x in mine)
            plans.append((sec, mine, ro, rej))
        copy_dir = Path(a.briefs_copy) / batch
        request_md = str(copy_dir / "request.md")
        names = []
        say("PLAN", "%s -> %d brief(s) mode=%s batch=%s" % (key[:13], len(plans), mode, batch))
        L["hashes"][h] = {"key": key, "ts": now_ts}
        for si, (sec, mine, ro, rej) in enumerate(plans, 1):
            name = "PASTE_DEVIN_grok-%02d-%s_%s-%s.txt" % (si, slugify(sec), batch[5:20], pe["sid"][:4])
            _k = 2
            while name in L["briefs"] or (Path(outbox) / name).exists():
                name = "%s-x%d.txt" % (name[:-4], _k)
                _k += 1
            tracked = L["briefs"].get(name)
            if tracked:
                n_queue = tracked["queue"]
            else:
                L["seq"] += 1
                n_queue = QUEUE_BASE + (L["seq"] % 290)
            body = build_brief(name=name, n_queue=n_queue, batch=batch, i=si, N=len(plans), mode=mode,
                               sid=pe["sid"], step=pe["step"], at_kst=ts_kst(at_dt), section=sec, pre=pre,
                               request_md=request_md, repo=repo, write_paths=mine, read_paths=ro,
                               rejected=rej, ctx=pe.get("ctx", []))
            say("BRIEF", "%s #%d write=%s ro=%s%s" % (name, n_queue, mine or "[output-only]", ro, " rejected=" + str(rej) if rej else ""))
            names.append(name)
            created.append(name)
            if not tracked:
                budget -= 1
            L["briefs"][name] = {"at": ts_kst(), "at_ts": now_ts, "batch": batch, "key": key, "queue": n_queue, "write": mine}
            if live:
                save_json_atomic(ledger_p, L)          # ledger BEFORE the brief exists
                copy_dir.mkdir(parents=True, exist_ok=True)
                if si == 1:
                    write_bom(request_md, "# Grok CLI 입력 (session %s prompt_index %s, %s KST)\n\n%s\n" %
                              (pe["sid"], pe["step"], ts_kst(at_dt), pe["text"]))
                write_bom(copy_dir / name, body)
                target = Path(outbox) / name
                staged = target.with_suffix(".pending")
                write_bom(staged, body)
                staged.rename(target)
        L["decisions"][key] = {"status": "queued", "mode": mode, "briefs": names, "at": ts_kst()}
        L["pending"].pop(key)
        if a.outbox == D_OUTBOX:
            log_event(event="queued", key=key, mode=mode, briefs=names, live=live, outbox=outbox)

    # trim
    if len(L["decisions"]) > 600:
        for k in list(L["decisions"])[: len(L["decisions"]) - 500]:
            L["decisions"].pop(k, None)
    if len(L["hashes"]) > 3000:
        for k in list(L["hashes"])[: len(L["hashes"]) - 2500]:
            L["hashes"].pop(k, None)
    if live:
        save_json_atomic(ledger_p, L)
    kick = "dry-run" if not live else kick_dispatcher(a, len(created))
    if live and created:
        say("KICK", kick)
        if a.outbox == D_OUTBOX:
            log_event(event="kick", result=kick, briefs=len(created))
    say("DONE", "new_briefs=%d pending=%d live=%s kick=%s" % (len(created), len(L["pending"]), live, kick))
    return 0


def selftest(a):
    bad = 0
    def chk(ok, msg):
        nonlocal bad
        print("[%s] %s" % ("OK" if ok else "FAIL", msg))
        bad += 0 if ok else 1
    chk(os.path.isdir(a.sessions_dir), "sessions dir %s" % a.sessions_dir)
    chk(os.path.isdir(a.outbox), "outbox dir %s" % a.outbox)
    chk(os.path.isdir(a.repo), "repo %s" % a.repo)
    sessions = scan_sessions(a.sessions_dir)
    chk(len(sessions) > 0, "sessions <=%dh (grok-telegram/work skipped): %d" % (MAX_AGE_H, len(sessions)))
    older = scan_sessions(a.sessions_dir, max_age_h=24 * 3650)
    n = sum(len(user_inputs(read_events(s["path"]))) for s in older[:40])
    chk(n > 0, "prompt_index parse works (%d inputs in first %d sessions, any age)" % (n, min(40, len(older))))
    chk(classify("그거 헤르메스로 쓸수 있냐?")[0] is False, "classify: question/chit-chat skipped")
    chk(classify("데빈 활용해서 그록 세션의 프롬프트 분류 로직 개선 해줘봐")[0] is True, "classify: real request accepted")
    chk(grok_classify("fix it. api_key=sk-abcdef1234567890")[0] is False, "classify: private input filtered")
    chk(user_inputs([{"type": "user", "prompt_index": 0,
                      "content": [{"type": "text", "text": "<user_query>\nhi\n</user_query>"}]},
                     {"type": "user", "content": [{"type": "text", "text": "no index"}]},
                     {"type": "user", "prompt_index": 1, "synthetic_reason": "system_reminder",
                      "content": "synthetic"}])[0]["step"] == 0, "user_inputs: prompt_index + synthetic skip")
    m, _, s = split_text("# A\n" + "a" * 200 + "\n# B\n" + "b" * 200)
    chk(m == "heading" and len(s) == 2, "split heading -> 2")
    Path(a.ledger).parent.mkdir(parents=True, exist_ok=True)
    chk(True, "ledger path %s (%s)" % (a.ledger, "exists" if Path(a.ledger).exists() else "will bootstrap on first --live tick"))
    return 1 if bad else 0

def status(a):
    L = load_json(a.ledger, None)
    if not L:
        print("no ledger yet (first --once --live tick bootstraps the watermark)")
        return 0
    w, r = outstanding(L, a.runs, time.time())
    report = {"bootstrapped_at": L.get("bootstrapped_at"), "sessions": len(L["sessions"]), "pending": list(L["pending"]),
              "briefs": len(L["briefs"]), "waiting": w, "running": r, "cap": OUTSTANDING_CAP,
              "last_decisions": list(L["decisions"].items())[-8:]}
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0

def main(argv=None):
    ap = argparse.ArgumentParser(description="Grok CLI session input -> Devin briefs")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--live", action="store_true", help="write ledger + briefs (without it: plan only)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--bootstrap", action="store_true", help="(re)set the watermark to now, enqueue nothing")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--sessions-dir", default=D_SESSIONS)
    ap.add_argument("--outbox", default=D_OUTBOX)
    ap.add_argument("--repo", default=D_REPO)
    ap.add_argument("--runs", default=D_RUNS)
    ap.add_argument("--ledger")
    ap.add_argument("--briefs-copy", default=D_COPY)
    ap.add_argument("--quiet", action="store_true", help="no stdout; append to grok-intake-logs\\grok-intake-YYYYMMDD.log (scheduled task)")
    ap.add_argument("--no-kick", action="store_true", help="do not wake DevinDispatchWatch after writing briefs")
    ap.add_argument("--kick-cmd", default="", help="JSON argv replacing schtasks /Run (tests only)")
    ap.add_argument("--kick-state", default=D_KICK_STATE)
    ap.add_argument("--grace-min", type=float, default=GRACE_MIN)
    ap.add_argument("--quiet-sec", type=float, default=QUIET_SEC)
    a = ap.parse_args(argv)
    if a.ledger is None:
        a.ledger = D_LEDGER
    global QUIET
    QUIET = bool(a.quiet)
    if a.selftest:
        return selftest(a)
    if a.status:
        return status(a)
    if not (a.once or a.bootstrap):
        ap.print_help()
        return 0
    lock = Path(a.ledger).with_suffix(".lock")
    if (a.live and not a.dry_run) and not acquire_lock(lock):
        say("LOCKED", "another grok_agy_intake run is active")
        return 0
    try:
        return run_once(a)
    finally:
        if (a.live and not a.dry_run):
            try:
                lock.unlink()
            except OSError:
                pass

if __name__ == "__main__":
    sys.exit(main())
