param([string]$Pool = (Join-Path $env:USERPROFILE 'grokbot-tools\agent-pool\pool.ps1'))

$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($Pool, [ref]$tokens, [ref]$errors)
if ($errors) { throw ($errors | Out-String) }
$functions = @('Parse-Spec', 'New-Item-Record', 'Read-Result', 'Restore-DevinFirstReceipt', 'Refresh-Item', 'Import-DevinFirstSpecs', 'Slots', 'Start-Devin')
foreach ($name in $functions) {
  $definition = $ast.Find({
    param($node)
    $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name
  }, $false)
  if (-not $definition) { throw "Missing supervision function: $name" }
  . ([scriptblock]::Create($definition.Extent.Text))
}

function Assert-Equal($actual, $expected, [string]$label) {
  if ($actual -cne $expected) { throw "${label}: expected $expected, observed $actual" }
  Write-Output "PASS $label"
}
function Read-Json($path) {
  if (Test-Path -LiteralPath $path) { Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json }
}
function Write-Brief($item, $spec, $runDir, $extra) {
  Set-Content -LiteralPath (Join-Path $runDir "$($item.id).brief") -Value ($spec.body + $extra)
  Join-Path $runDir "$($item.id).brief"
}
function Model-Seen($item) { 'SWE-2 Max' }
function Alive($processId) { $script:mockAlive }
function FreeRamGB { 30.0 }
function DevinCap { 999 }
function GlobalDevinLive { 0 }
function GlobalCodexExecLive { 0 }
function Invoke-Ps1($arguments) { '' }
function Last-JsonLine($output) { $null }
function Log($message) {}

$temp = Join-Path ([IO.Path]::GetTempPath()) ('devin-first-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temp | Out-Null
try {
  $Repo = $temp
  $OutRelRoot = 'artifacts'
  $AuthFailure = '401|403|429|RATE_LIMITED|unauthorized'
  $script:mockAlive = $false
  $MinFreeRamGB = 4; $DevinGbPerSession = 0.5; $CodexGbPerSession = 1.0
  $DevinMin = 2; $Devin = 20; $CodexMin = 2; $Codex = 2
  $MinFreeCommitGB = 0; $CodexGlobalCap = 0
  $script:Run = [pscustomobject]@{
    runId = 'test'; request = [pscustomobject]@{ devinFirst = $true; devinTaskTimeoutMin = 20 }
    items = @(); providerHold = ''
  }
  $inbox = New-Item -ItemType Directory -Path (Join-Path $temp 'specs')
  $sourceSpec = Join-Path $inbox.FullName '01-original.md'
  $fallbackSpec = Join-Path $inbox.FullName '02-fresh.md'
  Set-Content -LiteralPath $sourceSpec -Value 'Trial with anchored acceptance.'
  Set-Content -LiteralPath $fallbackSpec -Value @('---', 'replaces: 01-original', '---', 'Inspect the one remaining check.')
  Import-DevinFirstSpecs $inbox.FullName $temp
  Assert-Equal $script:Run.items.Count 1 'replacement waits for terminal evidence'
  Assert-Equal (Slots).devinFree 20 'twenty eligible slots with adequate headroom'

  $previous = $script:Run.items[0]
  $previous.state = 'RUNNING'
  $previous.pid = 12
  $previous.runDir = (New-Item -ItemType Directory -Path (Join-Path $temp 'dispatch')).FullName
  New-Item -ItemType Directory -Path $previous.outDir -Force | Out-Null
  Set-Content -LiteralPath (Join-Path $previous.outDir 'result.md') -Value @(
    'BREADCRUMB: agent-pool test/01-original devin', 'Evidence references only.'
  )
  $resultPath = Join-Path $previous.outDir 'result.json'
  Set-Content -LiteralPath $resultPath -Value '{"status":"DONE","evidence":["source.ps1:3"]}'
  (Get-Item -LiteralPath $resultPath).LastWriteTime = (Get-Date).AddMinutes(-4)
  $script:mockAlive = $true
  Refresh-Item $previous
  Assert-Equal $previous.state 'RUNNING' 'settled result never frees a live slot'
  $script:mockAlive = $false
  Set-Content -LiteralPath $resultPath -Value '{"status":"PARTIAL","reason":"context_contaminated"}'
  Set-Content -LiteralPath (Join-Path $previous.runDir 'verdict.txt') -Value 'PARTIAL'
  Set-Content -LiteralPath (Join-Path $previous.runDir 'dispatch-stop.json') -Value '{"releaseRunLock":false,"processExitConfirmed":true}'
  Refresh-Item $previous
  Import-DevinFirstSpecs $inbox.FullName $temp
  Assert-Equal $script:Run.items.Count 1 'unreleased reservation blocks rotation'
  Assert-Equal (Slots).devinFree 19 'unconfirmed ownership keeps its slot reserved'

  Set-Content -LiteralPath (Join-Path $previous.runDir 'dispatch-stop.json') -Value '{"releaseRunLock":true,"processExitConfirmed":true}'
  $script:mockAlive = $true
  Refresh-Item $previous
  Import-DevinFirstSpecs $inbox.FullName $temp
  Assert-Equal $script:Run.items.Count 1 'live predecessor blocks rotation'
  $script:mockAlive = $false
  Refresh-Item $previous
  Import-DevinFirstSpecs $inbox.FullName $temp
  Assert-Equal $script:Run.items.Count 2 'fresh scope joins after confirmed exit'
  Assert-Equal $previous.state 'ROTATED' 'predecessor remains recorded'
  Assert-Equal $script:Run.items[1].parent '01-original' 'replacement links to predecessor'
  Assert-Equal ((Get-Content -LiteralPath $script:Run.items[1].brief -Raw) -match 'Trial with anchored acceptance') $false 'old task body excluded'

  Set-Content -LiteralPath $fallbackSpec -Value @('---', 'replaces: 01-original', '---', 'Changed copy.')
  Set-Content -LiteralPath (Join-Path $inbox.FullName '03-next.md') -Value 'A new independent check.'
  Import-DevinFirstSpecs $inbox.FullName $temp
  Assert-Equal $script:Run.items.Count 3 'refill admits only new work'
  Assert-Equal $script:Run.items[2].state 'PENDING' 'refill enters existing queue'

  $next = $script:Run.items[2]
  $Tools = $temp
  $nativeDir = Join-Path $temp 'devin-dispatch\runs\stamp_03-next_00000001'
  New-Item -ItemType Directory -Path (Join-Path $nativeDir 'runner-output') -Force | Out-Null
  Set-Content -LiteralPath (Join-Path $nativeDir 'meta.json') -Value '{"pid":42}'
  $admission = @{ ok = $true; files = @("$($next.outRel)/result.md", "$($next.outRel)/result.json") }
  $runner = @{
    scope = 'devin-dispatch'; cwd = $Repo; startedAt = '2026-11-21T00:00:00Z'
    launchObservation = @{ confirmed = $true }; commandArgv = @('swe-2-max', (Join-Path $nativeDir 'foreign.txt'))
  }
  $admission | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $nativeDir 'admission.json')
  $runner | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $nativeDir 'runner-output\run.json')
  Start-Devin $next $false
  Assert-Equal $next.state 'NEEDS_CONFIRM' 'missing dispatcher reply cannot fall back to an unbound PID'
  Assert-Equal $next.runDir '' 'wrong prompt receipt cannot be adopted'
  Assert-Equal (Slots).devinFree 19 'missing start response reserves a slot until reconciliation'
  $runner.commandArgv[1] = Join-Path $nativeDir 'PROMPT.txt'
  $runner | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $nativeDir 'runner-output\run.json')
  Restore-DevinFirstReceipt $next
  Assert-Equal $next.state 'RUNNING' 'bound native launch is adopted without resubmission'
  Assert-Equal $next.runDir $nativeDir 'recovered run binds the native receipt'

  Set-Content -LiteralPath (Join-Path $inbox.FullName '04-archived.md') -Value 'Verify archive survival.'
  Import-DevinFirstSpecs $inbox.FullName $temp
  $archived = $script:Run.items[3]
  $archived.state = 'NEEDS_CONFIRM'
  $archived.reason = 'start_receipt_unconfirmed'
  $archivedName = 'stamp_04-archived_00000002'
  $activePath = Join-Path $temp "devin-dispatch\runs\$archivedName"
  $archivePath = Join-Path $temp "devin-dispatch\runs\_archive\pool\$archivedName"
  New-Item -ItemType Directory -Path (Join-Path $archivePath 'runner-output') -Force | Out-Null
  $admission.files = @("$($archived.outRel)/result.md", "$($archived.outRel)/result.json")
  $runner.commandArgv[1] = Join-Path $activePath 'PROMPT.txt'
  $admission | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $archivePath 'admission.json')
  $runner | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $archivePath 'runner-output\run.json')
  Restore-DevinFirstReceipt $archived
  Assert-Equal $archived.runDir $archivePath 'retention move preserves the original launch binding'

  $next.state = 'RUNNING'
  $next.runDir = $previous.runDir
  Set-Content -LiteralPath (Join-Path $next.runDir 'verdict.txt') -Value 'RATE_LIMITED'
  Refresh-Item $next
  Assert-Equal $next.state 'BLOCKED_AUTH' 'rate-limit result is terminal'
  Assert-Equal $script:Run.providerHold 'RATE_LIMITED' 'rate-limit stops new provider calls'
} finally {
  $expectedParent = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
  $resolved = (Resolve-Path -LiteralPath $temp).ProviderPath
  if ((Split-Path -Parent $resolved) -eq $expectedParent -and (Split-Path -Leaf $resolved) -match '^devin-first-test-[0-9a-f]{32}$') {
    Remove-Item -LiteralPath $resolved -Recurse -Force
  }
}
