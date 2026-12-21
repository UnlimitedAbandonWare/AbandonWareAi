"""Report newly introduced encoding artifacts without printing source or settings."""
from collections import Counter
import re
import subprocess
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
TARGETS = (
    "main/resources/application-llm.yaml",
    "main/resources/application-proj-override.yml",
    *("main/java/com/example/lms/" + name + ".java" for name in (
        "config/LangChainConfig", "guard/KeyResolver", "api/ChatApiController",
        "service/ChatWorkflow", "service/ChatPromptMessageStep", "service/GPTService",
        "service/rag/HybridRetriever", "service/rag/LangChainRAGService",
        "service/rag/RagEvidenceAttributionService", "service/rag/fusion/ReciprocalRankFuser",
    )),
)
# A lone question mark, CJK code point or non-CP949 character is not evidence.
SUSPECT = re.compile(
    r"\ufffd|[\u0080-\u009f]|[嶺筌熬嚥癲琉][^\s]{0,8}\?{2,}"
    r"|\?{2,}[^\s]{0,8}[嶺筌熬嚥癲琉]|(?:[가-힣]\?{2,}){2,}"
)
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")


def introduced(diff: str) -> list[int]:
    """Subtract existing occurrences only within the same zero-context hunk."""
    found = []
    previous = Counter()
    line_number = None
    for row in diff.split("\n"):
        match = HUNK.match(row)
        if match:
            previous.clear()
            line_number = int(match[1])
        elif line_number is None:
            continue
        elif row.startswith("-"):
            previous.update(SUSPECT.findall(row[1:]))
        elif row.startswith("+"):
            for token in SUSPECT.findall(row[1:]):
                if previous[token]:
                    previous[token] -= 1
                else:
                    found.append(line_number)
                    break
            line_number += 1
        elif row.startswith(" "):
            line_number += 1
    return found


class KoreanSourceChangesTest(unittest.TestCase):
    def test_control_strings(self):
        patch = "@@ -4 +4,2 @@\n-// 嶺뚮??\n+// 남은 嶺뚮??\n+// 서울? 北京 日本語 ☃ ?? [a-z]? (?:x)?"
        self.assertEqual([], introduced(patch))
        self.assertEqual([6, 7], introduced(patch + "\n+// 嶺뚮??\n+// \ufffd"))
        self.assertEqual([40], introduced("@@ -1 +1 @@\n-// \ufffd\n@@ -39 +40 @@\n+// \ufffd"))

    def test_changed_lines(self):
        for path in TARGETS:
            with self.subTest(path=path):
                diff = subprocess.run(
                    ["git", "diff", "--no-color", "--no-ext-diff", "--no-textconv",
                     "--unified=0", "HEAD", "--", path],
                    cwd=ROOT, check=True, capture_output=True, encoding="utf-8",
                ).stdout
                self.assertEqual([], introduced(diff), path)


if __name__ == "__main__":
    unittest.main()
