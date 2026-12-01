#!/usr/bin/env python3
"""chat_followup_trace_checklist.py -- CT20 follow-up turn observation checklist.

Emits the 21:00-brief section-5 observation names as unchecked checklist
items. This is a tool reminder only; it is NOT evidence that live /chat
already satisfies any item.

Usage:
    python -B scripts/chat_followup_trace_checklist.py

Prints exactly one JSON object:
    {"checklist": [{"name": ..., "checked": false, "description": ...}, ...]}
No network, no product Java.
"""

import json
import sys

# Observation names in the order the 21:00 brief section 5 lists them.
CHECKLIST_ITEMS = (
    ("isPriorWebEvidenceRequest",
     "Turn classified as a request for prior web/search evidence"),
    ("resolveCharacterTurn",
     "Character/persona turn resolution observed for the follow-up"),
    ("effectiveSearchMode",
     "Effective search mode recorded for the follow-up turn"),
    ("useRag",
     "RAG usage decision observed for the follow-up turn"),
    ("priorEvidenceReused",
     "Whether earlier web evidence was reused rather than re-fetched"),
    ("verificationStatus",
     "Verification state recorded for the follow-up answer"),
    ("releaseStatus",
     "Release/publish state recorded for the follow-up answer"),
    ("memorySaveAllowed",
     "Whether the follow-up turn was allowed to save to memory"),
)


def build_checklist():
    return [
        {"name": name, "checked": False, "description": description}
        for name, description in CHECKLIST_ITEMS
    ]


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps({"checklist": build_checklist()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
