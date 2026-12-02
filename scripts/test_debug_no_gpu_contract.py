"""Parse-only contracts for Debug -> official launcher NoGpu forwarding.

WindowsPowerShell 5.1 parses source via Parser.ParseFile. No product script is
dot-sourced or invoked; no builder, Start-Process, runtime, or GPU is executed.
This proves the source argument contract, not a successful runtime launch.
"""
import json
import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
PROBE = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$spec = [ordered]@{
    'scripts/debug_rag_stack.ps1' = @('Get-DebugStartArgs', 'Invoke-DebugStart', 'Invoke-DebugRestart', 'Invoke-DebugChildScript')
    'scripts/start_rag_stack.ps1' = @('Invoke-RagLauncher', 'Invoke-RagServices')
}
$result = [ordered]@{}
foreach ($relative in $spec.Keys) {
    $tokens = $null; $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path (Get-Location).Path $relative), [ref]$tokens, [ref]$errors)
    $functions = [ordered]@{}
    foreach ($name in $spec[$relative]) {
        $matches = @($ast.FindAll({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true))
        if ($matches.Count -ne 1) { throw 'contract-function-not-unique' }
        $fn = $matches[0]
        $assignments = @($fn.Body.FindAll({ param($n) $n -is [Management.Automation.Language.AssignmentStatementAst] }, $true) | ForEach-Object {
            [ordered]@{ left = $_.Left.Extent.Text; operator = [string]$_.Operator; right = $_.Right.Extent.Text
                topLevel = [bool]($_.Parent -eq $fn.Body.EndBlock)
                strings = @($_.Right.FindAll({ param($n) $n -is [Management.Automation.Language.StringConstantExpressionAst] }, $true) | ForEach-Object { $_.Value }) }
        })
        $commands = @($fn.Body.FindAll({ param($n) $n -is [Management.Automation.Language.CommandAst] }, $true) | ForEach-Object {
            [ordered]@{ name = $_.GetCommandName(); elements = @($_.CommandElements | ForEach-Object { $_.Extent.Text }) }
        })
        $functions[$name] = [ordered]@{
            assignments = $assignments; commands = $commands
            returns = @($fn.Body.FindAll({ param($n) $n -is [Management.Automation.Language.ReturnStatementAst] }, $true) | ForEach-Object { $_.Pipeline.Extent.Text })
            body = $fn.Body.Extent.Text
        }
    }
    $result[$relative] = [ordered]@{
        errors = @($errors | ForEach-Object { $_.ErrorId })
        parameters = @($ast.ParamBlock.Parameters | ForEach-Object {
            [ordered]@{ name = $_.Name.VariablePath.UserPath; type = $_.StaticType.FullName; hasDefault = ($null -ne $_.DefaultValue) }
        })
        functions = $functions
    }
}
$result | ConvertTo-Json -Depth 12 -Compress
"""


def source_snapshot():
    executable = (Path(os.environ.get("SystemRoot", r"C:\Windows"))
                  / "System32/WindowsPowerShell/v1.0/powershell.exe")
    completed = subprocess.run(
        [str(executable), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", PROBE],
        cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
        encoding="utf-8", errors="replace",
    )
    if completed.returncode:
        raise AssertionError("parse-only-probe-failed: " + completed.stderr[:500])
    return json.loads(completed.stdout.lstrip("\ufeff"))


@unittest.skipUnless(os.name == "nt", "requires native WindowsPowerShell AST parser")
class DebugNoGpuContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = source_snapshot()
        cls.debug = cls.snapshot["scripts/debug_rag_stack.ps1"]["functions"]

    def command(self, function, name):
        found = [c for c in function["commands"] if c["name"] == name]
        self.assertEqual(len(found), 1, "expected unique command " + name)
        return found[0]["elements"]

    def test_selected_scripts_parse_without_errors(self):
        for name, script in self.snapshot.items():
            self.assertEqual(script["errors"], [], name)

    def test_no_gpu_is_unconditional_for_every_debug_role_and_browser_branch(self):
        builder = self.debug["Get-DebugStartArgs"]
        writes = [a for a in builder["assignments"] if a["left"].lower() == "$arglist"]
        initial = [a for a in writes if a["operator"] == "Equals"]
        self.assertEqual(len(initial), 1)
        self.assertTrue(initial[0]["topLevel"], "NoGpu must be initialized outside role/browser conditionals")
        self.assertEqual(initial[0]["strings"].count("-NoGpu"), 1,
                         "Debug common start arguments must include one unconditional -NoGpu")
        for write in writes[1:]:
            self.assertEqual(write["operator"], "PlusEquals", "later branches cannot replace the safe argument array")
            self.assertFalse(any(s.lower().startswith("-nogpu") for s in write["strings"]))
        self.assertEqual(builder["returns"], ["$argList"])
        self.assertEqual(builder["commands"], [], "the argument builder must not invoke a mutating command")

    def test_role_browser_and_timeout_arguments_are_preserved(self):
        builder = self.debug["Get-DebugStartArgs"]
        writes = [a for a in builder["assignments"] if a["left"].lower() == "$arglist"]
        self.assertIn("-MetaDisplay", writes[0]["strings"])
        self.assertIn("-TimeoutSeconds", writes[0]["strings"])
        self.assertIn("[string]$script:DbgTimeout", writes[0]["right"])
        self.assertEqual([a["strings"] for a in writes[1:]],
                         [["-Wear"], ["-ForceRestart", "-DevWatch"], ["-OpenBrowser"]])

    def test_debug_start_passes_common_array_to_official_script(self):
        start = self.debug["Invoke-DebugStart"]
        self.command(start, "Get-DebugStartArgs")
        writes = {a["left"]: a["right"] for a in start["assignments"]}
        self.assertEqual(writes["$argList"], "@(Get-DebugStartArgs)")
        self.assertEqual(writes["$stack"], "Join-Path $PSScriptRoot 'start_rag_stack.ps1'")
        elements = self.command(start, "Invoke-DebugChildScript")
        self.assertEqual(elements[1:5], ["-ScriptPath", "$stack", "-ArgList", "$argList"])

    def test_restart_reuses_start_after_successful_role_scoped_stop(self):
        restart = self.debug["Invoke-DebugRestart"]
        self.command(restart, "Invoke-DebugStart")
        self.assertEqual(restart["returns"][-1], "(Invoke-DebugStart)")
        elements = self.command(restart, "Invoke-DebugChildScript")
        self.assertEqual(elements[1:], ["-ScriptPath", "$stopScript", "-ArgList", "$stopArgs"])
        self.assertIn("if ($stopExit -ne 0)", restart["body"])
        self.assertIn("return 1", restart["body"])

    def test_child_serializes_the_whole_argument_array_without_launching_it(self):
        child = self.debug["Invoke-DebugChildScript"]
        writes = {a["left"]: a["right"] for a in child["assignments"]}
        self.assertEqual(writes["$argsLine"],
                         "'-NoLogo -NoProfile -File \"{0}\" {1}' -f $ScriptPath, ($ArgList -join ' ')")
        elements = self.command(child, "Start-Process")
        self.assertEqual(elements[1:5], ["-FilePath", "'powershell.exe'", "-ArgumentList", "$argsLine"])

    def test_official_launcher_binds_and_forwards_no_gpu_to_services(self):
        official = self.snapshot["scripts/start_rag_stack.ps1"]
        parameter = [p for p in official["parameters"] if p["name"] == "NoGpu"]
        self.assertEqual(parameter, [{"name": "NoGpu", "type": "System.Management.Automation.SwitchParameter", "hasDefault": False}])
        elements = self.command(official["functions"]["Invoke-RagLauncher"], "Invoke-RagServices")
        self.assertIn("-NoGpu:$NoGpu", elements)
        service = official["functions"]["Invoke-RagServices"]["body"]
        self.assertIn("if ($NoGpu) {", service)
        self.assertIn("Write-RagStage 'OLLAMA' 'SKIP'", service)
        self.assertIn("if ($Preload -and -not $CheckOnly -and -not $NoGpu)", service)


if __name__ == "__main__":
    unittest.main(verbosity=2)
