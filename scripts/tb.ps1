param([Parameter(Position=0, Mandatory=$true)][ValidateSet('install','sg-scan','trace','coverage','provider-test','arch-test','bench','ui-smoke','secrets','jq','hyperfine','k6','test')][string]$Command,
      [Parameter(ValueFromRemainingArguments=$true)][string[]]$ToolArgs)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$belt = Join-Path $root 'tools/toolbelt'
$python = Join-Path $belt '.venv/Scripts/python.exe'
Push-Location $root
try {
    switch ($Command) {
        'install' { & python -B "$belt/install.py" @ToolArgs }
        'sg-scan' { & $python -B "$belt/measure.py" --scan @ToolArgs }
        'trace' { & $python -B "$belt/trace_q.py" @ToolArgs }
        'coverage' { & $python -B 'scripts/tb_changed_coverage.py' @ToolArgs }
        'provider-test' { & .\gradlew.bat ':toolbeltTest' '--tests' '*ProviderFixtureTest' '--tests' '*FocusEmbeddingHttpContractTest' '--tests' '*SearchProviderHttpContractTest' '--tests' '*OpenAiResponsesChatModelTest' '--tests' '*GeminiGatewayContractTest' '--tests' '*BiEncoderRerankerApiFirstTest' '--tests' '*FocusMemoryApiFallbackTest' '-Pawx.splitBuildOutputs=true' '-Pawx.buildHostId=toolbelt' '--console=plain' @ToolArgs }
        'arch-test' { & .\gradlew.bat ':toolbeltTest' '--tests' '*ArchitectureRulesTest' '-Pawx.splitBuildOutputs=true' '-Pawx.buildHostId=toolbelt' '--console=plain' @ToolArgs }
        'bench' { & $python -B "$belt/chat_bench/bench.py" @ToolArgs }
        'ui-smoke' { & $python -B "$belt/ui_smoke.py" @ToolArgs }
        'secrets' { & $python -B "$belt/secret_scan.py" @ToolArgs }
        'jq' { & "$belt/.runtime/jq.exe" @ToolArgs }
        'hyperfine' { & "$belt/.runtime/hyperfine.exe" @ToolArgs }
        'k6' { & "$belt/.runtime/k6.exe" @ToolArgs }
        'test' { & $python -B 'scripts/test_tb_toolbelt.py' @ToolArgs }
    }
    $code = $LASTEXITCODE
} finally { Pop-Location }
exit $code
