import json
import pathlib
import sys


def main() -> int:
    root = pathlib.Path(__file__).resolve().parent.parent
    catalog_path = root / "data" / "agent-handoff" / "artifact-reuse-catalog-20261213.json"
    assert catalog_path.is_file(), f"Missing catalog: {catalog_path}"
    data = json.loads(catalog_path.read_text(encoding="utf-8"))
    entries = data.get("entries", [])
    assert len(entries) >= 8, f"Expected >= 8 entries, found {len(entries)}"

    seen_ids = set()
    missing_paths = []
    for entry in entries:
        eid = entry.get("id")
        assert eid and eid not in seen_ids, f"Duplicate or empty entry id: {eid}"
        seen_ids.add(eid)
        for key in ("category", "status", "title", "conditions", "keyMetrics", "compatibility"):
            assert entry.get(key), f"Entry {eid} missing field {key}"
        for rel in entry.get("paths", []):
            if not (root / rel).exists():
                missing_paths.append(f"{eid}:{rel}")

    assert not missing_paths, f"Missing artifact paths referenced in catalog: {missing_paths}"
    assert (root / "docs" / "kb" / "PRACTICAL_ARTIFACT_REUSE_INDEX.ko.md").is_file()
    assert (root / "docs" / "ops" / "chat-practical-output-20261213" / "HISTORICAL_COMPATIBILITY_MATRIX.ko.md").is_file()
    print(f"OK: validated {len(entries)} artifact reuse catalog entries and zero missing paths. testCount={len(entries)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
