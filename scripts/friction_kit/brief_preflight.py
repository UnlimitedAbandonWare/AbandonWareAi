"""Dispatch admission via existing intent registry; GO=0, QUEUED_BEHIND=3.
Without --register this is a read-only probe. Source leases remain authoritative.
"""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from scripts.orch.intent import intent

_ADMISSION_FAILURES = {
    "central-claim-inventory-unavailable", "hardlink-path-refused",
    "input-path-refused", "invalid-registry-record", "lease-inventory-unavailable",
    "record-identity-mismatch", "registry-busy", "reparse-path-refused",
    "resume-plan-mismatch", "session-already-declared", "session-not-found-or-ambiguous",
}


def failure_cause(error):
    if isinstance(error, json.JSONDecodeError):
        return "admission-schema-invalid"
    if isinstance(error, ValueError) and str(error) in _ADMISSION_FAILURES:
        return str(error)
    if isinstance(error, FileNotFoundError):
        return "admission-input-missing"
    if isinstance(error, PermissionError):
        return "admission-access-denied"
    if isinstance(error, OSError):
        return "admission-io-unavailable"
    return "admission-input-invalid"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('brief')
    parser.add_argument('--root',default=str(intent.REPO))
    parser.add_argument('--session-id',default='dispatch-preflight')
    parser.add_argument('--register',action='store_true')
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--json',action='store_true')
    args = parser.parse_args(argv)
    command = ['--root',args.root,'declare','--agent','codex','--session-id',args.session_id,
               '--brief',args.brief,'--launch-gate']
    if not args.register:
        command.append('--dry-run')
    if args.resume:
        command.append('--resume')
    try:
        result, code = intent.execute(intent.parser().parse_args(command))
    except (ValueError, OSError, KeyError, TypeError) as error:
        mode = "resume" if args.register and args.resume else "register" if args.register else "probe"
        result = {"status": "FAIL", "reason": "preflight-unavailable",
                  "admissionMode": mode, "preflightCause": failure_cause(error)}
        code = 1
    print(json.dumps(result,ensure_ascii=False))
    return code

if __name__ == '__main__':
    sys.exit(main())
