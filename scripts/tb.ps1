param([Parameter(Position=0, Mandatory=$true)][ValidateSet('doctor','install','sg-scan','trace','coverage','provider-test','arch-test','bench','ui-smoke','secrets','jq','hyperfine','k6','test')][string]$Command,
      [Parameter(ValueFromRemainingArguments=$true)][string[]]$ToolArgs)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$belt = Join-Path $root 'tools/toolbelt'
$python = Join-Path $belt '.venv/Scripts/python.exe'
Push-Location $root
try {
    $required = @{
    doctor     = @("$root/Doctor-Scripts.bat")
    install    = @("$belt/install.py", "$belt/requirements.txt")
    'sg-scan'  = @($python, "$belt/measure.py")
    trace      = @($python, "$belt/trace_q.py", "$belt/queries.json")
    coverage   = @("$root/scripts/tb_changed_coverage.py")
    bench      = @($python, "$belt/chat_bench/bench.py")
    'ui-smoke' = @($python, "$belt/ui_smoke.py")
    secrets    = @($python, "$belt/secret_scan.py")
    jq         = @("$belt/.runtime/jq.exe")
    hyperfine  = @("$belt/.runtime/hyperfine.exe")
    k6         = @("$belt/.runtime/k6.exe")
    test       = @($python, "$root/scripts/test_tb_toolbelt.py", "$belt/trace_q.py",
                   "$belt/chat_bench/bench.py", "$belt/ui_smoke.py", "$belt/secret_scan.py")
}
if ($required.ContainsKey($Command)) {
    foreach ($path in $required[$Command]) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
            [Console]::Error.WriteLine("tb: $Command unavailable; missing $path")
            exit 12
        }
    }
}
if ($Command -in @('install', 'coverage') -and
        -not (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue)) {
    [Console]::Error.WriteLine("tb: $Command unavailable; python.exe not found")
    exit 10
}
switch ($Command) {
    'doctor'   { & "$root/Doctor-Scripts.bat" -Headless --fast --summary @ToolArgs; exit $LASTEXITCODE }
        'install' { & python -B "$belt/install.py" @ToolArgs }
        'sg-scan' { & $python -B "$belt/measure.py" --scan @ToolArgs }
        'trace' { & $python -B "$belt/trace_q.py" @ToolArgs }
        'coverage' { & python.exe -B 'scripts/tb_changed_coverage.py' @ToolArgs }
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
