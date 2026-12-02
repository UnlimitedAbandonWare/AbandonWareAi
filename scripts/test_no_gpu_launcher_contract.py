"""Focused launch-boundary contracts. Reads only the named launcher sources."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NoGpuLauncherContract(unittest.TestCase):
    def test_launch_chain_exposes_explicit_no_gpu(self):
        for name in ("start_rag_stack.ps1", "chat_ui_vibe_listener.ps1"):
            source = (ROOT / "scripts" / name).read_text(encoding="utf-8-sig")
            self.assertIn("[switch]$NoGpu", source, name)

    def test_start_and_verify_respect_execution_policy(self):
        # User-approved 2026-10-22 (AGENTS.md): launchers pin process-scope
        # "-ExecutionPolicy Bypass" on powershell -File calls; permanent or
        # machine/user-scope policy changes stay forbidden.
        for name in ("Start-RAG.bat", "Start-Meta-Display.bat", "Verify-RAG.bat",
                     "scripts/start_rag_stack.ps1", "scripts/debug_rag_stack.ps1"):
            source = (ROOT / name).read_text(encoding="utf-8-sig")
            self.assertNotIn("Set-ExecutionPolicy", source, name)
            self.assertNotIn("-EncodedCommand", source, name)
            residue = source.lower().replace("-executionpolicy bypass", "")
            self.assertNotIn("bypass", residue, name)
            self.assertNotIn("-executionpolicy", residue, name)
            self.assertNotIn("set-executionpolicy", residue, name)
            self.assertNotIn("-encodedcommand", residue, name)

    def test_cpu_overrides_reach_final_spring_arguments(self):
        source = (ROOT / "scripts/chat_ui_vibe_listener.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("--local-llm.enabled=false", source)
        self.assertIn("--local-llm.autostart=false", source)
        self.assertIn("SetEnvironmentVariable('CONVERSATE_ASR_DEVICE','cpu','Process')", source)
        self.assertLess(source.index("--local-llm.enabled=false"), source.index('"--args=`"$applicationArgs`""'))

    def test_no_gpu_env_changes_are_process_scoped_and_restored(self):
        source = (ROOT / "scripts/start_rag_stack.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("$defaults['LOCAL_LLM_ENABLED'] = 'false'", source)
        self.assertIn("$defaults['CONVERSATE_ASR_DEVICE'] = 'cpu'", source)
        self.assertIn("$defaults['CUDA_VISIBLE_DEVICES'] = '-1'", source)
        self.assertIn("SetEnvironmentVariable($key,$saved[$key],'Process')", source)

    def test_no_gpu_does_not_start_unpropagated_devwatch(self):
        source = (ROOT / "scripts/start_rag_stack.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("if ($DevWatch -and -not $CheckOnly -and -not $NoGpu)", source)

    def test_final_runtime_recheck_also_refuses_no_gpu_reuse(self):
        source = (ROOT / "scripts/start_rag_stack.ps1").read_text(encoding="utf-8-sig")
        boundary = source.split("function Start-RagSpring {", 1)[1].split("$shell =", 1)[0]
        self.assertIn("if ($NoGpu) { throw 'no-gpu-requires-fresh-runtime' }", boundary)

    def test_existing_watcher_refusal_precedes_stop_or_spawn(self):
        source = (ROOT / "scripts/start_rag_stack.ps1").read_text(encoding="utf-8-sig")
        admission = source.split("function Invoke-RagServices {", 1)[1].split("function Get-RagDisplayRegistrationUrl", 1)[0]
        self.assertIn("Get-StopWatchTargets -RequireEvidence", admission)
        self.assertLess(admission.index("Get-StopWatchTargets -RequireEvidence"), admission.index("Stop-RagSpringForRestart"))
        self.assertIn("throw 'no-gpu-existing-devwatch'", admission)

    def test_final_spawn_boundary_also_checks_existing_watcher(self):
        source = (ROOT / "scripts/start_rag_stack.ps1").read_text(encoding="utf-8-sig")
        boundary = source.split("function Start-RagSpring {", 1)[1].split("$shell =", 1)[0]
        self.assertIn("Get-StopWatchTargets -RequireEvidence", boundary)

    def test_shared_watcher_reader_fails_closed_for_no_gpu(self):
        start = (ROOT / "scripts/start_rag_stack.ps1").read_text(encoding="utf-8-sig")
        stop = (ROOT / "scripts/stop_rag_stack.ps1").read_text(encoding="utf-8-sig")
        lifecycle = (ROOT / "scripts/chat_ui_vibe_lifecycle.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("function Get-StopWatchTargets {", lifecycle)
        self.assertNotIn("function Get-StopWatchTargets {", start)
        self.assertNotIn("function Get-StopWatchTargets {", stop)
        reader = lifecycle.split("function Get-StopWatchTargets {", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("[switch]$RequireEvidence", reader)
        self.assertIn("'no-gpu-watchers-unproven'", reader)
        self.assertIn("'Stop'", reader)

    def test_unattributed_watcher_refuses_strict_reader(self):
        sources = [(ROOT / "scripts" / name).read_text(encoding="utf-8-sig")
                   for name in ("start_rag_stack.ps1", "chat_ui_vibe_lifecycle.ps1")]
        reader = next(s for s in sources if "function Get-StopWatchTargets {" in s)
        branch = reader.split("if ($normalized.IndexOf($prefix, [StringComparison]::OrdinalIgnoreCase) -lt 0) {", 1)[1].split("continue", 1)[0]
        self.assertIn("if ($RequireEvidence) { throw 'no-gpu-watchers-unproven' }", branch)

    def test_direct_listener_guards_admission_and_final_spawn(self):
        source = (ROOT / "scripts/chat_ui_vibe_listener.ps1").read_text(encoding="utf-8-sig")
        admission = source.split("function Resolve-AwxRootedPath", 1)[0]
        spawn = source.split("function Start-ChatUiListener {", 1)[1].split("# Refresh at the actual launch boundary", 1)[0]
        for boundary in (admission, spawn):
            self.assertIn("Get-StopWatchTargets -RequireEvidence -Root $root", boundary)
            self.assertIn("if ($script:ListenerNoGpu", boundary)
            self.assertIn("throw 'no-gpu-existing-devwatch'", boundary)


if __name__ == "__main__":
    unittest.main(verbosity=2)
