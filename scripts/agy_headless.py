"""Retired managed Antigravity worker. The official CLI is a separate entry point."""
import json


def main():
    print(json.dumps({"status": "antigravity_external_execution_disabled"}))
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
