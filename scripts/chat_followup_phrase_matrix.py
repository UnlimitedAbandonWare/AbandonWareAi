#!/usr/bin/env python3
"""chat_followup_phrase_matrix.py -- offline follow-up utterance classifier.

CT17 context: the video phrase "자세히 말해봐" fell outside a regex that
accepted "자세히 말해줘봐". This matrix is the standalone phrase check;
Codex owns the production Java change.

Usage:
    python -B scripts/chat_followup_phrase_matrix.py "<utterance>"
    echo "<utterance>" | python -B scripts/chat_followup_phrase_matrix.py

Prints exactly one JSON object: {"kind": "follow_up"|"other", "matched": ...}
No network, no product Java.
"""

import json
import sys

KIND_FOLLOW_UP = "follow_up"
KIND_OTHER = "other"

# Normalized marker substrings. normalize() drops every non-alphanumeric
# char and lowercases, so "자세히 말해봐." -> "자세히말해봐".
FOLLOW_UP_MARKERS = (
    "자세히말해",   # 자세히 말해봐 / 자세히 말해줘봐 / 자세히 말해줘봐요
    "자세히설명",   # 더 자세히 설명해줘 / 자세히 설명해 주세요
    "자세히알려",   # 자세히 알려줘 / 좀 더 자세히 알려 봐
    "더설명",       # 더 설명해줘
    "설명해봐",     # 설명해 봐
    "설명해줘봐",   # 설명해줘 봐
    "구체적으로",   # 구체적으로 알려 봐 / 구체적으로 알려줘
    "좀더",         # 좀 더 / 좀더 알려줘
    "그건왜",       # 그건 왜?
    "그게왜",       # 그게 왜?
    "tellmemore",   # Tell me more. / tell me more about it
)


def normalize(text):
    return "".join(ch for ch in text.lower() if ch.isalnum())


def match_marker(text):
    norm = normalize(text)
    for marker in FOLLOW_UP_MARKERS:
        if marker in norm:
            return marker
    return None


def classify(text):
    return KIND_FOLLOW_UP if match_marker(text) is not None else KIND_OTHER


def main(argv):
    text = " ".join(argv[1:]).strip()
    if not text:
        text = sys.stdin.read().strip()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    marker = match_marker(text)
    print(json.dumps({
        "kind": KIND_FOLLOW_UP if marker is not None else KIND_OTHER,
        "matched": marker,
        "text": text,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
