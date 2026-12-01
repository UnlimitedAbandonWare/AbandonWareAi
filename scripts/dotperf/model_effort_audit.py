#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DOT(Codex) 모델·effort 설정 적합도 감사 (읽기 전용).

입력(읽기 전용):
  - ~/.codex/config.toml        화이트리스트 키만 추출 (값 노출 최소화, 시크릿 키 제외)
  - ~/.codex/sessions/**/*.jsonl  turn_context(model/effort) + token_usage_record(usage)

판정 기준(SSOT):
  - configs/agent-api-spend-guard.yaml agent_spend_order: OAuth 레인 우선,
    stale 차단 모델(gpt-4/4o/5/5-mini/5-chat-latest) 사용 시 불일치.
  - config.toml model_reasoning_effort: 2026-11-01 사용자 결정 "ultra→high,
    ultra는 judge/root-cause per-run만" → cutover(기본 2026-11-01) 이후 ultra 턴은
    회귀 의심(ULTRA_AFTER_CUTOVER)으로 분류, 이전은 historical.

재현성: 같은 입력 = 같은 출력. 파일/키 정렬, wall-clock 미사용.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile

SCHEMA = "dotperf-modelset-v1"

# config.toml 에서 읽을 화이트리스트 키 (시크릿/env/URL 키는 절대 포함하지 않음)
CONFIG_KEYS = (
    "model",
    "model_reasoning_effort",
    "model_auto_compact_token_limit",
    "service_tier",
    "approval_policy",
    "approvals_reviewer",
    "web_search",
    "sandbox_mode",
    "personality",
    "project_doc_max_bytes",
    "experimental_compact_prompt_file",
)

DEFAULT_BLOCKED = ["gpt-4", "gpt-4o", "gpt-5", "gpt-5-mini", "gpt-5-chat-latest"]
DEFAULT_EXPECTED_MODEL = "gpt-6.1-sol"
DEFAULT_EXPECTED_EFFORT = "high"
DEFAULT_CUTOVER = "2026-11-01"  # ultra→high 사용자 결정일


def _parse_date(s):
    return dt.datetime.strptime(s, "%Y-%m-%d").date() if s else None


def _ts_date(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def parse_config(path):
    """화이트리스트 키만 추출. 값은 스칼라만 (비밀 값은 키 자체가 화이트리스트에 없음)."""
    out = {}
    if not path or not os.path.isfile(path):
        return out
    section = ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                s = line.strip()
                if s.startswith("[") and s.endswith("]"):
                    section = s[1:-1].strip().strip('"')
                    continue
                m = re.match(r"^([A-Za-z0-9_.\-]+)\s*=\s*(.+?)\s*$", s)
                if not m or section:
                    continue
                key, raw = m.group(1), m.group(2)
                if key not in CONFIG_KEYS:
                    continue
                raw = raw.split("#", 1)[0].strip()  # 인라인 주석 제거
                if raw.startswith(('"', "'")) and raw.endswith(('"', "'")) and len(raw) >= 2:
                    out[key] = raw[1:-1]
                elif re.fullmatch(r"-?\d+", raw):
                    out[key] = int(raw)
                elif raw in ("true", "false"):
                    out[key] = raw == "true"
                else:
                    out[key] = raw
    except OSError:
        pass
    # notify 활성 여부만 기록 (argv/경로는 기록하지 않음)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            out["notify_enabled"] = any(
                re.match(r"^\s*notify\s*=", ln) for ln in fh
            )
    except OSError:
        out["notify_enabled"] = None
    return out


def _ctx_fields(payload):
    settings = (payload.get("collaboration_mode") or {}).get("settings") or {}
    return {
        "model": payload.get("model"),
        "effort": payload.get("effort") or payload.get("reasoning_effort"),
        "settings_model": settings.get("model"),
        "settings_effort": settings.get("reasoning_effort"),
        "turn_id": payload.get("turn_id"),
    }


def _usage_fields(payload):
    u = payload.get("usage") or {}
    return {
        "turn_id": payload.get("turn_id"),
        "input": u.get("input_tokens") or 0,
        "cached": u.get("cached_input_tokens") or 0,
        "output": u.get("output_tokens") or 0,
        "reasoning": u.get("reasoning_output_tokens") or 0,
        "total": u.get("total_tokens") or 0,
    }


def iter_jsonl_files(sessions_dir, since):
    if not sessions_dir or not os.path.isdir(sessions_dir):
        return
    for base, _dirs, files in os.walk(sessions_dir):
        for name in sorted(files):
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(base, name)
            if since is not None:
                try:
                    if dt.datetime.fromtimestamp(os.path.getmtime(path)).date() < since:
                        continue
                except OSError:
                    continue
            yield path


def audit(config_path, sessions_dir, since=None, expected_model=DEFAULT_EXPECTED_MODEL,
          expected_effort=DEFAULT_EXPECTED_EFFORT, blocked=None, cutover=DEFAULT_CUTOVER):
    blocked = list(blocked or DEFAULT_BLOCKED)
    cutover_date = _parse_date(cutover)

    turns = {}          # turn_id -> {model, effort, first_ts, file}
    usage_by_turn = {}  # turn_id -> usage 누적
    ctx_records = 0
    usage_records = 0
    usage_orphan = 0    # turn_context 없는 usage 레코드
    field_drift = {"effort_vs_settings": 0, "model_vs_settings": 0}
    per_file = {}
    files_scanned = 0

    for path in iter_jsonl_files(sessions_dir, since):
        files_scanned += 1
        rel = os.path.basename(path)
        fstat = {"turn_context": 0, "token_records": 0}
        try:
            fh = open(path, "r", encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"type"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                rtype = rec.get("type")
                ts = _ts_date(rec.get("timestamp"))
                if since is not None and ts is not None and ts < since:
                    continue
                payload = rec.get("payload") or {}
                if rtype == "turn_context":
                    ctx_records += 1
                    fstat["turn_context"] += 1
                    f = _ctx_fields(payload)
                    tid = f["turn_id"] or f"{rel}#{fstat['turn_context']}"
                    if f["effort"] and f["settings_effort"] and f["effort"] != f["settings_effort"]:
                        field_drift["effort_vs_settings"] += 1
                    if f["model"] and f["settings_model"] and f["model"] != f["settings_model"]:
                        field_drift["model_vs_settings"] += 1
                    prev = turns.get(tid)
                    cand = {
                        "model": f["model"], "effort": f["effort"],
                        "first_ts": rec.get("timestamp"), "file": rel,
                    }
                    # 동일 turn_id 반복 기록 시 최초(또는 비어있지 않은) 값 우선
                    if prev is None or (prev["model"] is None and cand["model"]):
                        turns[tid] = cand
                elif rtype == "token_usage_record":
                    usage_records += 1
                    fstat["token_records"] += 1
                    u = _usage_fields(payload)
                    acc = usage_by_turn.setdefault(
                        u["turn_id"] or "(unknown)",
                        {"input": 0, "cached": 0, "output": 0, "reasoning": 0, "total": 0, "records": 0})
                    for k in ("input", "cached", "output", "reasoning", "total"):
                        acc[k] += u[k]
                    acc["records"] += 1
        per_file[rel] = fstat

    # 턴 단위 집계
    by_model = {}
    by_effort = {}
    by_pair = {}
    ultra_before = ultra_after = 0
    model_mismatch_after = 0
    blocked_seen = {}
    effort_values = set()

    for tid, t in turns.items():
        model = t["model"] or "(missing)"
        effort = t["effort"] or "(missing)"
        effort_values.add(effort)
        d = _ts_date(t["first_ts"])
        after = cutover_date is not None and d is not None and d >= cutover_date
        by_model[model] = by_model.get(model, 0) + 1
        by_effort[effort] = by_effort.get(effort, 0) + 1
        pair = by_pair.setdefault(f"{model}|{effort}", {"turns": 0})
        pair["turns"] += 1
        if effort == "ultra":
            if after:
                ultra_after += 1
            else:
                ultra_before += 1
        if model != (expected_model or "(missing)") and model != "(missing)":
            if after:
                model_mismatch_after += 1
        if model in blocked:
            blocked_seen[model] = blocked_seen.get(model, 0) + 1

    # 토큰 귀속: turn_id → (model, effort)
    for tid, u in usage_by_turn.items():
        t = turns.get(tid)
        if t is None:
            usage_orphan += u["records"]
            key = "(no_turn_context)|(no_turn_context)"
        else:
            key = f"{t['model'] or '(missing)'}|{t['effort'] or '(missing)'}"
        pair = by_pair.setdefault(key, {"turns": 0})
        for k in ("input", "cached", "output", "reasoning", "total"):
            pair[k] = pair.get(k, 0) + u[k]
        pair["token_records"] = pair.get("token_records", 0) + u["records"]

    cfg = parse_config(config_path)
    cfg_model = cfg.get("model")
    cfg_effort = cfg.get("model_reasoning_effort")

    mismatches = []

    def mm(code, severity, count, detail):
        mismatches.append({"code": code, "severity": severity,
                           "count": count, "detail": detail})

    if cfg_effort and cfg_effort != expected_effort:
        mm("CONFIG_EFFORT", "high", 1,
           f"config model_reasoning_effort={cfg_effort!r} != expected {expected_effort!r}")
    if cfg_model in blocked:
        mm("CONFIG_MODEL_BLOCKED", "high", 1,
           f"config model {cfg_model!r} in stale blocked list")
    elif cfg_model and expected_model and cfg_model != expected_model:
        mm("CONFIG_MODEL", "low", 1,
           f"config model {cfg_model!r} != expected {expected_model!r}")
    if ultra_after:
        mm("TURN_EFFORT_ULTRA_AFTER_CUTOVER", "high", ultra_after,
           f"cutover {cutover} 이후 effort=ultra 턴 — judge/root-cause 전용 위반 의심")
    if ultra_before:
        mm("TURN_EFFORT_ULTRA_BEFORE_CUTOVER", "info", ultra_before,
           f"cutover 이전 ultra 턴 (historical, 11-01 결정과 일치)")
    if blocked_seen:
        mm("TURN_MODEL_BLOCKED", "high", sum(blocked_seen.values()),
           f"stale 차단 모델 관측: {dict(sorted(blocked_seen.items()))}")
    if model_mismatch_after:
        mm("TURN_MODEL_MISMATCH", "medium", model_mismatch_after,
           f"cutover 이후 model != config {cfg_model!r} 인 턴")
    if field_drift["effort_vs_settings"]:
        mm("EFFORT_FIELD_DRIFT", "medium", field_drift["effort_vs_settings"],
           "turn_context.effort != collaboration_mode.settings.reasoning_effort")
    if field_drift["model_vs_settings"]:
        mm("MODEL_FIELD_DRIFT", "low", field_drift["model_vs_settings"],
           "turn_context.model != collaboration_mode.settings.model")
    if usage_orphan:
        mm("USAGE_WITHOUT_TURN_CONTEXT", "info", usage_orphan,
           "turn_context와 조인되지 않은 token_usage_record")

    sev_rank = {"high": 0, "medium": 1, "low": 2, "info": 3}
    mismatches.sort(key=lambda m: (sev_rank.get(m["severity"], 9), m["code"]))
    verdict = "ALIGNED" if not any(m["severity"] in ("high", "medium") for m in mismatches) else "MISMATCH"

    return {
        "schema": SCHEMA,
        "inputs": {
            "config": config_path,
            "sessions": sessions_dir,
            "since": since,
            "cutover": cutover,
        },
        "expected": {"model": expected_model, "effort": expected_effort,
                     "blocked_models": blocked},
        "config": cfg,
        "totals": {
            "files_scanned": files_scanned,
            "turn_context_records": ctx_records,
            "turns": len(turns),
            "token_records": usage_records,
            "usage_orphan_records": usage_orphan,
            "by_model": dict(sorted(by_model.items())),
            "by_effort": dict(sorted(by_effort.items())),
            "by_pair": dict(sorted(by_pair.items())),
            "ultra_turns_before_cutover": ultra_before,
            "ultra_turns_after_cutover": ultra_after,
            "effort_values_seen": sorted(effort_values),
            "field_drift": field_drift,
        },
        "per_file": dict(sorted(per_file.items())),
        "mismatches": mismatches,
        "verdict": verdict,
    }


def _selftest():
    """임시 fixture로 audit() 단위 검증. PASS/실패 시 AssertionError."""
    with tempfile.TemporaryDirectory() as td:
        cfg = os.path.join(td, "config.toml")
        with open(cfg, "w", encoding="utf-8") as fh:
            fh.write(
                'model_auto_compact_token_limit = 300000\n'
                'model = "gpt-6.1-sol"\n'
                'model_reasoning_effort = "high"  # cmt\n'
                'service_tier = "default"\n'
                'approval_policy = "never"\n'
                'web_search = "live"\n'
                'sandbox_mode = "danger-full-access"\n'
                'project_doc_max_bytes = 65536\n'
                '[mcp_servers.x]\nenv_key = "SHOULD_NOT_LEAK"\n'
            )
        sess = os.path.join(td, "sessions", "2026", "11", "01")
        os.makedirs(sess)
        roll = os.path.join(sess, "rollout-test.jsonl")

        def ctx(tid, ts, model, effort, seff=None):
            return json.dumps({"timestamp": ts, "type": "turn_context", "payload": {
                "turn_id": tid, "model": model, "effort": effort,
                "collaboration_mode": {"settings": {
                    "model": model,
                    "reasoning_effort": seff if seff is not None else effort}}}})

        def tok(tid, ts, total):
            return json.dumps({"timestamp": ts, "type": "token_usage_record", "payload": {
                "turn_id": tid, "usage": {"input_tokens": total, "output_tokens": 1,
                                          "reasoning_output_tokens": 0,
                                          "total_tokens": total}}})

        with open(roll, "w", encoding="utf-8") as fh:
            fh.write(ctx("t1", "2026-10-20T01:00:00Z", "gpt-6.1-sol", "ultra") + "\n")   # cutover 전 ultra → info
            fh.write(tok("t1", "2026-10-20T01:01:00Z", 1000) + "\n")
            fh.write(ctx("t2", "2026-11-02T01:00:00Z", "gpt-6.1-sol", "ultra") + "\n")   # cutover 후 ultra → high
            fh.write(tok("t2", "2026-11-02T01:01:00Z", 2000) + "\n")
            fh.write(ctx("t3", "2026-11-03T01:00:00Z", "gpt-6.1-sol", "high") + "\n")    # 정합
            fh.write(tok("t3", "2026-11-03T01:01:00Z", 3000) + "\n")
            fh.write(ctx("t4", "2026-11-03T02:00:00Z", "gpt-4", "high") + "\n")          # 차단 모델 → high
            fh.write(ctx("t5", "2026-11-03T03:00:00Z", "gpt-6.1-sol", "high", seff="ultra") + "\n")  # 필드 드리프트
            fh.write(tok("ghost", "2026-11-03T04:00:00Z", 500) + "\n")                   # 고아 usage

        res = audit(cfg, os.path.join(td, "sessions"),
                    expected_model="gpt-6.1-sol", expected_effort="high",
                    cutover="2026-11-01")

        codes = {m["code"]: m for m in res["mismatches"]}
        assert res["totals"]["turns"] == 5, res["totals"]["turns"]
        assert res["totals"]["by_effort"] == {"high": 3, "ultra": 2}, res["totals"]["by_effort"]
        assert res["totals"]["ultra_turns_before_cutover"] == 1
        assert res["totals"]["ultra_turns_after_cutover"] == 1
        assert codes["TURN_EFFORT_ULTRA_AFTER_CUTOVER"]["severity"] == "high"
        assert codes["TURN_EFFORT_ULTRA_BEFORE_CUTOVER"]["severity"] == "info"
        assert codes["TURN_MODEL_BLOCKED"]["count"] == 1
        assert codes["EFFORT_FIELD_DRIFT"]["count"] == 1
        assert codes["USAGE_WITHOUT_TURN_CONTEXT"]["count"] == 1
        assert res["totals"]["by_pair"]["gpt-6.1-sol|high"]["total"] == 3000
        assert res["totals"]["by_pair"]["gpt-6.1-sol|ultra"]["total"] == 3000
        assert res["verdict"] == "MISMATCH"
        # config 화이트리스트: 시크릿 키 미포함
        assert "env_key" not in res["config"] and res["config"]["model"] == "gpt-6.1-sol"
        assert res["config"]["model_reasoning_effort"] == "high"
        # 정합 fixture는 ALIGNED
        cfg2 = os.path.join(td, "c2.toml")
        with open(cfg2, "w", encoding="utf-8") as fh:
            fh.write('model = "gpt-6.1-sol"\nmodel_reasoning_effort = "high"\n')
        d2 = os.path.join(td, "s2")
        os.makedirs(os.path.join(d2, "a"))
        with open(os.path.join(d2, "a", "r.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(ctx("x1", "2026-11-02T00:00:00Z", "gpt-6.1-sol", "high") + "\n")
            fh.write(tok("x1", "2026-11-02T00:01:00Z", 100) + "\n")
        res2 = audit(cfg2, d2)
        assert res2["verdict"] == "ALIGNED", res2["mismatches"]
    print("SELFTEST PASS (model_effort_audit: 15 checks)")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="DOT 모델·effort 적합도 감사 (read-only)")
    ap.add_argument("--config", default=os.path.expanduser("~/.codex/config.toml"))
    ap.add_argument("--sessions", default=os.path.expanduser("~/.codex/sessions"))
    ap.add_argument("--since", default=None, help="YYYY-MM-DD (파일 mtime+레코드 날짜)")
    ap.add_argument("--expected-model", default=DEFAULT_EXPECTED_MODEL)
    ap.add_argument("--expected-effort", default=DEFAULT_EXPECTED_EFFORT)
    ap.add_argument("--blocked-model", action="append", default=None,
                    help="반복 지정; 기본 spend-guard stale 목록")
    ap.add_argument("--cutover", default=DEFAULT_CUTOVER,
                    help="ultra→high 결정일 YYYY-MM-DD (이후 ultra = 회귀 의심)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    res = audit(args.config, args.sessions, since=args.since,
                expected_model=args.expected_model,
                expected_effort=args.expected_effort,
                blocked=args.blocked_model, cutover=args.cutover)

    text = json.dumps(res, ensure_ascii=False, indent=2, sort_keys=False)
    if args.out:
        d = os.path.dirname(os.path.abspath(args.out))
        os.makedirs(d, exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
    if args.json or not args.out:
        sys.stdout.write(text + "\n")
    else:
        t = res["totals"]
        print(f"verdict={res['verdict']} files={t['files_scanned']} "
              f"turns={t['turns']} by_effort={t['by_effort']} "
              f"mismatches={len(res['mismatches'])} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
