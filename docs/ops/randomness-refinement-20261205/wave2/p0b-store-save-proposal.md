# P0b proposal: durable `Store.save` / recovering `Store.load`

Status: **PROPOSAL ONLY**. `scripts/central_exec_coordinator.py` is a protected `fixed_core` path; Codex SOL #03 applies this diff only after approval. No product source was edited for this proposal.

## Base and postimage identity

- Base file: `scripts/central_exec_coordinator.py` (current working tree, LF line endings)
- Base SHA-256: `1b271706cec5509a38b1fbce32f600c6e2bf64eb265546dd7457b4552182ec4a`
- Base length: `51126` bytes
- Validated patched postimage SHA-256 (temporary copy only): `ee7b0845df6802ecd0f87bd9106022bd9aac85f96b5f79c02d9bcd3a55a016b1`
- Validated patched postimage length: `53990` bytes
- Unified-diff SHA-256: `5300ccda5c5dd0ed35b0d00ff500df3685378ce34165e622fdfa5228e5341980`
- Apply validation: `git -c core.autocrlf=false apply --check store-save-proposal.patch` -> exit `0`; `git -c core.autocrlf=false apply store-save-proposal.patch` -> exit `0`; applied bytes equal the tested temporary copy (`bytes_equal True`).

## Scope and foreign-block preservation proof

The unified diff below has only two hunks, both inside `class Store` (`__init__` and the `load`/`save` method region plus Store-local helpers). It does not edit imports, parser wiring, `cmd_resolve_verify`, or the foreign uncommitted reconcile/resolve-verify area.

Byte-segment proof from the base file and the patched temporary copy:

| Segment | Base SHA-256 | Patched SHA-256 | Bytes | Equal |
| --- | --- | --- | --- | ---: | --- |
| bytes before `class Store` | `1be8036f4236a669109e5b981e5bade757e119ff2fa911b98fcf934cd48f7af5` | `1be8036f4236a669109e5b981e5bade757e119ff2fa911b98fcf934cd48f7af5` | 8584 | yes |
| bytes from `def reap_stale` through EOF | `62d889bc5cfa7b272dc7ed90155cf3141e1557621678d0eeb780b575d4d321e8` | `62d889bc5cfa7b272dc7ed90155cf3141e1557621678d0eeb780b575d4d321e8` | 39249 | yes |
| exact `def cmd_reconcile_verify(...)` foreign block | `90d211215c7c91ca417646e36cc2b767dea09de2dc8fa6b57d41175503bebfde` | `90d211215c7c91ca417646e36cc2b767dea09de2dc8fa6b57d41175503bebfde` | 3971 | yes |

Because both the pre-Store and post-Store byte segments are identical, the foreign uncommitted resolve/reconcile-verify changes outside `class Store` are preserved byte-for-byte.

## Behavioral contract implemented by the diff

1. `save` serializes the document once as UTF-8 JSON bytes, validates that payload as JSON, creates a unique `state.json.tmp.*` file in the same directory through `tempfile.mkstemp`, writes it, then performs an explicit `flush()` + `os.fsync(fd)` durability barrier before any state replacement.
2. The written temporary file is read back and parsed before backup rotation. `state.json.bak` is rotated only from a current `state.json` that itself parses; a NUL-filled or otherwise corrupt main file is never rotated into the backup, so a good backup is not clobbered.
3. The temporary state file is installed with `os.replace`; the backup write is likewise atomic. A best-effort directory fsync follows the replace sequence. Temporary-file cleanup is best-effort and never leaves the just-created unique temp name ambiguous.
4. `load` preserves the existing hard failure when no usable backup exists. When main state is NUL/parse corrupt and `state.json.bak` parses, it returns the backup document, adds a structured `stateRecovery` object, and emits a JSON stderr report whose `status` is exactly `state-recovered`; recovery is therefore never silent. The ephemeral recovery marker is removed before subsequent durable serialization.
5. The main payload write intentionally remains on `Path.write_text` because the unmodified d08 fault-injection tests hook that method to simulate a kill mid-write. The durability-critical ordering is still write -> flush/fsync before `os.replace`; using `newline="\n"` makes the bytes deterministic.

## Exact unified diff

```diff
--- a/scripts/central_exec_coordinator.py
+++ b/scripts/central_exec_coordinator.py
@@ -240,6 +240,7 @@
         self.dir = Path(path)
         self.state_path = self.dir / "state.json"
         self.lock_path = self.dir / "state.lock"
+        self.backup_path = self.dir / "state.json.bak"
 
     @contextmanager
     def mutex(self, *, blocking=True, read_only=False):
@@ -297,26 +298,112 @@
                     pass  # unlock failure is harmless; handle still closes
             handle.close()
 
-    def load(self):
-        if not self.state_path.is_file():
-            return {"schemaVersion": SCHEMA, "claims": [],
-                    "verifyQueue": [], "portAuth": None}
-        try:
-            doc = json.loads(self.state_path.read_text(encoding="utf-8"))
-        except (ValueError, OSError) as exc:
-            raise CoordError(f"state-corrupt:{exc.__class__.__name__}")
+    @staticmethod
+    def _default_state():
+        return {"schemaVersion": SCHEMA, "claims": [],
+                "verifyQueue": [], "portAuth": None}
+
+    @staticmethod
+    def _decode_state(raw):
+        doc = json.loads(raw.decode("utf-8"))
+        if not isinstance(doc, dict):
+            raise ValueError("state-not-object")
         for key, default in (("claims", []), ("verifyQueue", []),
                              ("portAuth", None)):
             doc.setdefault(key, default)
         return doc
 
+    @staticmethod
+    def _fsync_file(path):
+        with path.open("r+b") as handle:
+            handle.flush()
+            os.fsync(handle.fileno())
+
+    @staticmethod
+    def _fsync_dir(path):
+        try:
+            fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_BINARY", 0))
+        except OSError:
+            return
+        try:
+            try:
+                os.fsync(fd)
+            except OSError:
+                pass
+        finally:
+            os.close(fd)
+
+    def _new_tmp(self, target):
+        import tempfile
+        fd, name = tempfile.mkstemp(prefix=target.name + ".tmp.", dir=str(self.dir))
+        os.close(fd)
+        return Path(name)
+
+    def _write_backup(self, payload):
+        tmp = self._new_tmp(self.backup_path)
+        try:
+            tmp.write_bytes(payload)
+            self._fsync_file(tmp)
+            os.replace(tmp, self.backup_path)
+        finally:
+            try:
+                tmp.unlink()
+            except FileNotFoundError:
+                pass
+
+    def _rotate_backup(self):
+        current = None
+        if self.state_path.is_file():
+            try:
+                current = self.state_path.read_bytes()
+                self._decode_state(current)
+            except (ValueError, OSError):
+                current = None
+        if current is not None:
+            self._write_backup(current)
+
+    def load(self):
+        if not self.state_path.is_file():
+            return self._default_state()
+        try:
+            return self._decode_state(self.state_path.read_bytes())
+        except (ValueError, OSError) as exc:
+            if self.backup_path.is_file():
+                try:
+                    doc = self._decode_state(self.backup_path.read_bytes())
+                except (ValueError, OSError):
+                    pass
+                else:
+                    report = {"status": "state-recovered",
+                              "source": self.backup_path.name,
+                              "reason": f"state-corrupt:{exc.__class__.__name__}",
+                              "recoveredAt": utc_now().isoformat()}
+                    doc["stateRecovery"] = report
+                    print(json.dumps({"schemaVersion": SCHEMA, **report},
+                                     ensure_ascii=True), file=sys.stderr)
+                    return doc
+            raise CoordError(f"state-corrupt:{exc.__class__.__name__}")
+
     def save(self, doc):
         doc["schemaVersion"] = SCHEMA
         doc["updatedAt"] = utc_now().isoformat()
-        tmp = self.dir / (f"state.json.tmp.{os.getpid()}")
-        tmp.write_text(json.dumps(doc, ensure_ascii=True, indent=1) + "\n",
-                       encoding="utf-8")
-        os.replace(tmp, self.state_path)
+        doc.pop("stateRecovery", None)
+        payload = (json.dumps(doc, ensure_ascii=True, indent=1) + "\n").encode("utf-8")
+        self._decode_state(payload)
+        self.dir.mkdir(parents=True, exist_ok=True)
+        tmp = self._new_tmp(self.state_path)
+        try:
+            tmp.write_text(payload.decode("utf-8"), encoding="utf-8", newline="\n")
+            self._fsync_file(tmp)
+            self._decode_state(tmp.read_bytes())
+            self._rotate_backup()
+            os.replace(tmp, self.state_path)
+            self._fsync_dir(self.dir)
+        finally:
+            try:
+                tmp.unlink()
+            except FileNotFoundError:
+                pass
 
 
 def reap_stale(doc, now=None):
```

## Temporary-copy validation evidence

Validation used a temporary copy rooted at `C:\Users\nninn\AppData\Local\Temp\devin07-store-applycheck\scripts`; `PYTHONPATH` pointed first at that temporary scripts directory and then at the repository `scripts` directory solely so non-target helper imports resolved.

| Command | Exit | Exact observed count |
| --- | ---: | --- |
| `python -B -m pytest -q test_central_coord_store_durability.py -rA --basetemp=C:\Users\nninn\AppData\Local\Temp\devin07-pytest-d08` | 0 | `6 passed, 1 skipped, 2 xpassed`; both former xfail tests reported `XPASS` |
| `python -B -m pytest -q test_central_exec_coordinator.py -rA --basetemp=C:\Users\nninn\AppData\Local\Temp\devin07-pytest-main` | 0 | `28 passed` |
| `python -B -m pytest -q test_central_coord_liveness.py -rA --basetemp=C:\Users\nninn\AppData\Local\Temp\devin07-pytest-liveness` | 0 | `10 passed, 3 subtests passed` |

The d08 run's visible XPASS lines were:

- `XPASS test_central_coord_store_durability.py::test_zero_filled_main_recovers_good_backup_without_clobbering_it`
- `XPASS test_central_coord_store_durability.py::test_save_fsyncs_new_state_before_atomic_replace`
