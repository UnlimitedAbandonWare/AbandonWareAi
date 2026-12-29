"""Isolated durability checks for central_exec_coordinator.Store.

All state lives in pytest tmp_path directories.  The zero-filled main-file
cases model the NTFS post-power-loss shape observed in production: correct
file length with every data byte equal to NUL.  True power loss is not
reproducible in-process and is intentionally skipped below.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import central_exec_coordinator as coord


_CHILD_SOURCE = r'''
import os
import sys
import time
from pathlib import Path

scripts_dir, store_dir, ready_path, mode, marker = sys.argv[1:6]
sys.path.insert(0, scripts_dir)
import central_exec_coordinator as coord

store = coord.Store(store_dir)
doc = {
    "schemaVersion": coord.SCHEMA,
    "claims": [{
        "id": "claim-" + marker,
        "worker": marker,
        "paths": ["scripts/test-only.py"],
    }],
    "verifyQueue": [],
    "portAuth": None,
}

if mode == "before-replace":
    real_replace = os.replace

    def blocking_replace(src, dst):
        Path(ready_path).write_text("ready", encoding="ascii")
        time.sleep(60)
        return real_replace(src, dst)

    os.replace = blocking_replace
elif mode == "mid-write":
    real_write_text = Path.write_text

    def partial_write_text(self, data, *args, **kwargs):
        if self.name.startswith("state.json.tmp."):
            encoding = kwargs.get("encoding") or "utf-8"
            payload = data.encode(encoding)
            with open(self, "wb") as handle:
                handle.write(payload[:len(payload) // 2])
                handle.flush()
                os.fsync(handle.fileno())
            Path(ready_path).write_text("ready", encoding="ascii")
            time.sleep(60)
        return real_write_text(self, data, *args, **kwargs)

    Path.write_text = partial_write_text
else:
    raise SystemExit("unknown mode")

store.save(doc)
'''


def _doc(worker):
    return {
        "schemaVersion": coord.SCHEMA,
        "claims": [{
            "id": f"claim-{worker}",
            "worker": worker,
            "paths": ["scripts/test-only.py"],
        }],
        "verifyQueue": [],
        "portAuth": None,
    }


def _seed_baseline(store):
    store.dir.mkdir(parents=True, exist_ok=True)
    store.save(_doc("baseline-good"))
    return store.state_path.read_bytes()


def _seed_zero_filled_main(store):
    good_bytes = _seed_baseline(store)
    backup_path = store.dir / "state.json.bak"
    backup_path.write_bytes(good_bytes)
    store.state_path.write_bytes(b"\x00" * len(good_bytes))
    return backup_path, good_bytes


def _run_interrupted_child(tmp_path, mode):
    store = coord.Store(tmp_path / "coord")
    baseline_bytes = _seed_baseline(store)
    child_path = tmp_path / f"child_{mode}.py"
    child_path.write_text(_CHILD_SOURCE, encoding="utf-8")
    ready_path = tmp_path / f"{mode}.ready"
    marker = f"new-{mode}"
    proc = subprocess.Popen(
        [sys.executable, "-B", str(child_path),
         str(Path(coord.__file__).resolve().parent), str(store.dir),
         str(ready_path), mode, marker],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not ready_path.exists() and proc.poll() is None:
            time.sleep(0.05)
        if not ready_path.exists():
            if proc.poll() is None:
                proc.kill()
            stdout, stderr = proc.communicate(timeout=5)
            pytest.fail(
                f"child did not reach {mode} interception; "
                f"rc={proc.returncode} stdout={stdout!r} stderr={stderr!r}"
            )
        proc.kill()
        stdout, stderr = proc.communicate(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate(timeout=5)

    assert proc.returncode != 0
    tmp_files = sorted(store.dir.glob("state.json.tmp.*"))
    assert tmp_files, "the killed child should leave its never-replaced temporary file"
    return store, baseline_bytes, tmp_files[0], marker, stdout, stderr


def test_normal_save_roundtrip(tmp_path):
    store = coord.Store(tmp_path / "coord")
    store.dir.mkdir(parents=True)
    store.save(_doc("roundtrip"))
    loaded = store.load()
    assert loaded["schemaVersion"] == coord.SCHEMA
    assert loaded["claims"][0]["worker"] == "roundtrip"
    assert loaded["verifyQueue"] == []


def test_kill_after_temp_write_before_replace_preserves_previous_main(tmp_path):
    store, baseline_bytes, tmp_file, marker, _, _ = _run_interrupted_child(
        tmp_path, "before-replace")
    assert store.state_path.read_bytes() == baseline_bytes
    assert store.load()["claims"][0]["worker"] == "baseline-good"
    interrupted = json.loads(tmp_file.read_text(encoding="utf-8"))
    assert interrupted["claims"][0]["worker"] == marker


def test_kill_mid_write_preserves_previous_main(tmp_path):
    store, baseline_bytes, tmp_file, _, _, _ = _run_interrupted_child(
        tmp_path, "mid-write")
    partial = tmp_file.read_bytes()
    assert partial
    with pytest.raises(json.JSONDecodeError):
        json.loads(partial.decode("utf-8"))
    assert store.state_path.read_bytes() == baseline_bytes
    assert store.load()["claims"][0]["worker"] == "baseline-good"


def test_zero_filled_correct_length_main_is_rejected_without_backup(tmp_path):
    store = coord.Store(tmp_path / "coord")
    good_bytes = _seed_baseline(store)
    (store.dir / "state.json.bak").unlink(missing_ok=True)
    store.state_path.write_bytes(b"\x00" * len(good_bytes))
    assert len(store.state_path.read_bytes()) == len(good_bytes)
    with pytest.raises(coord.CoordError, match="state-corrupt"):
        store.load()


def test_load_attempt_on_corrupt_main_never_overwrites_good_backup(tmp_path):
    store = coord.Store(tmp_path / "coord")
    backup_path, backup_bytes = _seed_zero_filled_main(store)
    try:
        store.load()
    except coord.CoordError:
        pass
    assert backup_path.read_bytes() == backup_bytes


def test_save_after_corrupt_main_never_overwrites_good_backup(tmp_path):
    store = coord.Store(tmp_path / "coord")
    backup_path, backup_bytes = _seed_zero_filled_main(store)
    store.save(_doc("replacement"))
    assert backup_path.read_bytes() == backup_bytes


def test_zero_filled_main_recovers_good_backup_without_clobbering_it(tmp_path):
    store = coord.Store(tmp_path / "coord")
    backup_path, backup_bytes = _seed_zero_filled_main(store)
    loaded = store.load()
    assert loaded["claims"][0]["worker"] == "baseline-good"
    assert backup_path.read_bytes() == backup_bytes


def test_save_fsyncs_new_state_before_atomic_replace(tmp_path, monkeypatch):
    store = coord.Store(tmp_path / "coord")
    store.dir.mkdir(parents=True)
    events = []
    real_fsync = os.fsync
    real_replace = os.replace

    def recording_fsync(fd):
        events.append(("fsync", fd))
        return real_fsync(fd)

    def recording_replace(src, dst):
        events.append(("replace", str(src), str(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "fsync", recording_fsync)
    monkeypatch.setattr(os, "replace", recording_replace)
    store.save(_doc("fsync-required"))

    replace_indexes = [index for index, event in enumerate(events) if event[0] == "replace"]
    assert replace_indexes, "Store.save did not reach os.replace"
    first_replace = replace_indexes[0]
    assert any(event[0] == "fsync" for event in events[:first_replace])


@pytest.mark.skip(reason="true power loss cannot be reproduced in-process; zero-fill model is tested instead")
def test_true_power_loss_not_reproducible_in_process():
    pass

def test_current_backup_restores_under_writer_lock_only(tmp_path):
    store = coord.Store(tmp_path / "coord")
    _seed_baseline(store)
    store.save(_doc("latest"))
    good = store.state_path.read_bytes()
    assert (store.dir / "state.json.bak").read_bytes() == good
    store.state_path.write_bytes(b"{")
    with store.mutex(read_only=True):
        assert store.load()["claims"][0]["worker"] == "latest"
    assert store.state_path.read_bytes() == b"{"
    with store.mutex():
        assert store.load()["claims"][0]["worker"] == "latest"
    assert store.state_path.read_bytes() == good
    assert (store.dir / "state.json.bak").read_bytes() == good


@pytest.mark.parametrize("body", [b"{}", b"[]", b"not json", b'{"claims":[null]}'])
def test_unproven_or_malformed_backup_never_authorizes_a_recovery(tmp_path, body):
    store = coord.Store(tmp_path / "coord")
    backup, _ = _seed_zero_filled_main(store)
    backup.write_bytes(body)
    with store.mutex(), pytest.raises(coord.CoordError, match="state-corrupt"):
        store.load()
    assert backup.read_bytes() == body


def test_previous_generation_cannot_resurrect_an_old_writer(tmp_path):
    store = coord.Store(tmp_path / "coord")
    first = _seed_baseline(store)
    store.save(_doc("successor"))
    (store.dir / "state.json.bak").write_bytes(first)
    store.state_path.write_bytes(b"\x00")
    with store.mutex(), pytest.raises(coord.CoordError, match="state-corrupt"):
        store.load()
    assert store.state_path.read_bytes() == b"\x00"


def test_no_fallback_to_empty_state_after_loss_of_committed_files(tmp_path):
    store = coord.Store(tmp_path / "coord")
    _seed_baseline(store)
    store.state_path.unlink()
    with store.mutex():
        assert store.load()["claims"][0]["worker"] == "baseline-good"
    assert store.state_path.exists()


def test_seed_then_incompatible_schema_never_overwrites_primary(tmp_path):
    store = coord.Store(tmp_path / "coord")
    original = _seed_baseline(store)
    store.backup_path.unlink(missing_ok=True)
    store.digest_path.unlink(missing_ok=True)
    store.seed_backup()
    assert original == store._read(store.state_path) == store._read(store.backup_path)
    future = b'{"schemaVersion":"future","claims":[]}'
    store.state_path.write_bytes(future)
    with store.mutex(), pytest.raises(coord.CoordError, match="state-corrupt"):
        store.load()
    assert store.state_path.read_bytes() == future
