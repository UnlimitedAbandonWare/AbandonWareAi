"""One read-only Hypernova configuration snapshot for local Hermes or CLI consumers."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import collection
import core
from detectors import det_hypernova


def snapshot(root, files):
    rows = []
    for name in files:
        rel, error = collection.safe_path(root, name)
        if error or not det_hypernova._in_scope_cfg(rel) or not rel.endswith((".yaml", ".yml", ".properties")):
            raise ValueError("unsupported configuration")
        text = (root / rel).read_text("utf-8-sig")
        change = core.ChangedFile(rel, None, text, dict(enumerate(text.splitlines(), 1)), [])
        for f in det_hypernova.detect([change]):
            rows.append(dict(rule=f.rule_id, severity=f.severity, file=rel, line=f.line))
    return {"files": len(files), "findings": rows,
            "status": "BLOCK" if any(r["severity"] == "BLOCK" for r in rows) else "WARN" if rows else "PASS"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", nargs="+", required=True)
    try:
        result = snapshot(core.ROOT, parser.parse_args().files)
    except (ValueError, OSError):
        print(json.dumps({"status": "NOT_RUN", "reason": "unsupported_or_unreadable_input"}))
        return 2
    print(json.dumps(result, ensure_ascii=True))
    return int(result["status"] == "BLOCK")


if __name__ == "__main__":
    raise SystemExit(main())
