"""Print the focused search-handoff Gradle command. Never runs Gradle or binds 18180."""
from __future__ import annotations

import sys

COMMAND = (
    "gradlew.bat test --tests com.example.lms.agent.search.SearchHandoffPolicyTest "
    "--tests com.example.lms.agent.search.SearchHandoffScenariosTest "
    "--tests com.example.lms.agent.search.SearchCitationPartitionTest "
    "--tests com.example.lms.agent.search.SearchEvidencePromptMountTest "
    "--tests com.example.lms.agent.search.SearchHandoffTraceTest "
    "--tests com.example.lms.agent.search.GrokCliSearchBridgeCleanupTest "
    "--tests com.example.lms.agent.search.HybridBraveQuotaFailoverTest"
)


def main(argv: list[str]) -> int:
    if argv not in ([], ["--check-only"]):
        print("refusing to run Gradle or bind 18180")
        return 2
    print(COMMAND)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
