"""grokfallback-20261112: when grok_review_change is blocked (pinned grok.exe hash, quota, auth),
hand the same review to Devin (swe-2-max via devin_sub.py -> devin_dispatch.ps1), then Codex SOL
(codex_review_change) as second choice. The Grok adapter itself is unchanged; its blocked result is kept.
OFF unless configs/grok-review-fallback.json has enabled=true or env AWX_GROK_REVIEW_FALLBACK=devin[,codex].
Revert: set enabled=false (or env AWX_GROK_REVIEW_FALLBACK=off), or restore the toolbox backup."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'configs' / 'grok-review-fallback.json'
DEVIN_SUB = Path.home() / 'grokbot-tools' / 'devin-sub' / 'devin_sub.py'
ELIGIBLE = ('cli-capability-missing', 'cli-unavailable', 'quota-exhausted', 'auth-required',
            'extra-usage-unverified', 'account-mismatch', 'isolation-unproven',
            'grok_cli_auto_disabled_20261213', 'grok-cli-auto-disabled-20261213')


def settings():
    cfg = {'enabled': False, 'order': ['devin', 'codex'], 'eligibleReasons': list(ELIGIBLE)}
    try:
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
        if isinstance(data, dict):
            cfg.update({k: data[k] for k in ('enabled', 'order', 'eligibleReasons') if k in data})
    except (OSError, ValueError):
        pass
    env = (os.environ.get('AWX_GROK_REVIEW_FALLBACK') or '').strip().lower()
    if env in ('0', 'off', 'false', 'none'):
        cfg['enabled'] = False
    elif env:
        order = [p.strip() for p in env.split(',') if p.strip() in ('devin', 'codex')]
        cfg['enabled'] = bool(order)
        cfg['order'] = order or cfg['order']
    cfg['enabled'] = cfg['enabled'] is True
    return cfg


def _json_tail(text):
    text = (text or '').strip()
    for start in (0, text.find('{'), text.rfind('\n{')):
        if start < 0:
            continue
        try:
            value = json.loads(text[start:])
            if isinstance(value, dict):
                return value
        except ValueError:
            continue
    return {}


def devin_review(payload):
    if not DEVIN_SUB.is_file():
        return {'ok': False, 'reason': 'devin-sub-missing'}
    packet = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if len(packet) > 20000:
        return {'ok': False, 'reason': 'fallback-input-too-large'}
    rid = str(payload.get('requestId') or 'grok-review')[:40]
    goal = ('Read-only code review that replaces grok_review_change while Grok is blocked. Review only the '
            'evidence packet in the context for requestId %s and write result.md with at most five findings; '
            'each finding lists evidenceIds (only IDs from the packet), claim, counterexample, suggestedChange '
            'and confidence 0..1. Do not edit any file.' % rid)
    argv = [sys.executable, '-B', str(DEVIN_SUB), 'delegate', '--title', 'grokfb-' + rid, '--goal', goal,
            '--access', 'read-only',
            '--context', 'grok_review_change packet (public/synthetic labels):\n' + packet,
            '--accept', 'result.md exists and every finding cites evidenceIds from the packet only']
    try:
        run = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', errors='replace',
                             timeout=240, stdin=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'ok': False, 'reason': 'devin-dispatch-failed:' + type(exc).__name__}
    js = _json_tail(run.stdout)
    return {'ok': bool(js.get('ok')) and run.returncode == 0, 'reason': js.get('reason') or ('exit %d' % run.returncode),
            'runId': js.get('run_id'), 'state': js.get('state'), 'deduped': js.get('deduped', False),
            'resultDir': js.get('result_dir'), 'model': js.get('model') or 'swe-2-1-max',
            'next': 'devin_sub_status / devin_sub_wait / devin_sub_result with runId'}


def _note(text):
    # The awx-control-tower output schema for grok_review_change is closed (additionalProperties=false),
    # so fallback evidence travels as short strings in the existing 'blockers' array.
    return str(text).replace('\n', ' ')[:240]


_CONFIDENCE = {'high': 0.9, 'medium': 0.6, 'low': 0.3}


def _grok_finding(row):
    """codex_review_change findings are {severity, claim, evidenceIds, suggestedCheck} but the
    grok_review_change output schema demands {evidenceIds, claim, counterexample, suggestedChange,
    confidence} with additionalProperties=false; unmapped rows fail output_schema validation."""
    if not isinstance(row, dict):
        return None
    return {'evidenceIds': [eid for eid in row.get('evidenceIds') or [] if isinstance(eid, str)],
            'claim': str(row.get('claim') or ''),
            'counterexample': 'codex-fallback:no-counterexample-field',
            'suggestedChange': str(row.get('suggestedCheck') or ''),
            'confidence': _CONFIDENCE.get(str(row.get('severity') or '').lower(), 0.5)}


def apply(payload, grok_result, codex_review=None):
    """Schema-safe: Grok's blocked status/reason stay; fallback outcome is appended to blockers
    (and Codex findings, when Codex completes, go to findings)."""
    if not isinstance(grok_result, dict) or grok_result.get('ok'):
        return grok_result
    cfg = settings()
    reason = grok_result.get('reason')
    if not cfg['enabled'] or reason not in set(cfg['eligibleReasons']):
        return grok_result
    if os.environ.get('AWX_GROK_REVIEW_DEPTH') or os.environ.get('DEVIN_SUB_DEPTH'):
        return grok_result
    # Never launch real Devin/Codex runs from unit tests (fixtures use fake Grok adapters).
    if os.environ.get('AWX_GROK_REVIEW_FALLBACK_ALLOW_TESTS') != '1' and ('unittest' in sys.modules or 'pytest' in sys.modules):
        return grok_result
    mode = payload.get('mode') if isinstance(payload, dict) else None
    out = dict(grok_result)
    blockers = list(out.get('blockers') or [])
    for provider in cfg['order']:
        if provider == 'devin':
            if mode == 'status':
                ready = DEVIN_SUB.is_file()
                blockers.append(_note('fallback=devin %s model=swe-2-1-max use=devin_sub.delegate_to_devin(access=read-only)'
                                      % ('ready' if ready else 'missing')))
                if ready:
                    break
                continue
            attempt = devin_review(payload)
            blockers.append(_note('fallback=devin %s run=%s state=%s next=devin_sub_status/devin_sub_result'
                                  % ('dispatched' if attempt.get('ok') else 'failed:' + str(attempt.get('reason')),
                                     attempt.get('runId'), attempt.get('state'))))
            if attempt.get('ok'):
                break
        elif provider == 'codex' and codex_review is not None:
            try:
                attempt = dict(codex_review(payload))
            except Exception as exc:  # keep Grok's blocked result if the Codex seam fails
                attempt = {'ok': False, 'reason': 'codex-fallback-error:' + type(exc).__name__}
            findings = attempt.get('findings') if attempt.get('ok') else None
            blockers.append(_note('fallback=codex %s reason=%s findings=%s'
                                  % ('ok' if attempt.get('ok') else 'blocked', attempt.get('reason'),
                                     len(findings) if isinstance(findings, list) else 0)))
            if attempt.get('ok'):
                if mode != 'status' and isinstance(findings, list):
                    mapped = [f for f in (_grok_finding(row) for row in findings[:5]) if f]
                    if mapped:
                        out['findings'] = mapped
                break
    out['blockers'] = blockers
    return out
