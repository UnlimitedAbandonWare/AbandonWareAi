# Timestamp regression tests; synthetic logs only, no runtime/service startup.
[CmdletBinding()]
param([string]$SourceRoot = (Join-Path $PSScriptRoot '..'), [switch]$CoreOnly)

$ErrorActionPreference = 'Stop'
$SourceRoot = [IO.Path]::GetFullPath($SourceRoot)
$script:passed = 0
$script:failed = 0
function Assert-TimeTest($Condition, [string]$Name) {
    if ($Condition) { $script:passed++; Write-Output "PASS $Name" }
    else { $script:failed++; Write-Output "FAIL $Name" }
}
function Import-TimeFunctions([string]$Path, [string[]]$Names) {
    $tokens = $null; $parseErrors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile($Path, [ref]$tokens, [ref]$parseErrors)
    if ($parseErrors.Count) { throw "source parse failed: $Path" }
    foreach ($name in $Names) {
        $fn = $ast.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name }, $true)
        if ($null -eq $fn) { throw "source function missing: $name" }
        # Import only the actual pure reader functions, avoiding debug entry initialization.
        . ([scriptblock]::Create($fn.Extent.Text.Replace("function $name", "function script:$name")))
    }
    foreach ($name in @('DebugTimestampPattern')) {
        $assignment = $ast.Find({ param($node) $node -is [Management.Automation.Language.AssignmentStatementAst] -and $node.Left.Extent.Text -eq ('$script:' + $name) }, $true)
        if ($assignment) { . ([scriptblock]::Create($assignment.Extent.Text)) }
    }
}

$g2 = Join-Path $SourceRoot 'scripts\g2_stage_status_v2.ps1'
$debug = Join-Path $SourceRoot 'scripts\debug_rag_stack.ps1'
Import-TimeFunctions $g2 @('ConvertTo-Kst')
Import-TimeFunctions $debug @('Get-DebugLogWindow', 'Get-DebugMarkerField', 'Test-DebugStageLine', 'Get-DebugStageSummary')
$KstOffset = [TimeSpan]::FromHours(9)
$script:DbgLogMinutes = 60
$script:DebugLogWindowMaxBytes = 8MB
$script:DebugLogWindowMaxLines = 20000
$script:DebugStageMarkers = @{ dev = @(@{ stage = 'request-accept'; patterns = @('TIMEMARK') }) }
$script:DebugCueKeys = @()
$expected = [DateTimeOffset]::Parse('2026-11-05T12:00:00+09:00')
$fixture = Join-Path ([IO.Path]::GetTempPath()) ('g2-time-tests-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $fixture | Out-Null
try {
    Assert-TimeTest ((ConvertTo-Kst '2026-11-05T03:00:00Z') -eq $expected) 'core explicit UTC string'
    Assert-TimeTest ((ConvertTo-Kst '2026-11-05T12:00:00+09:00') -eq $expected) 'core explicit KST string'
    Assert-TimeTest ((ConvertTo-Kst $expected.ToUnixTimeMilliseconds()) -eq $expected) 'core epoch milliseconds'
    Assert-TimeTest ((ConvertTo-Kst '2026-11-05 12:00:00') -eq $expected) 'core naive wall clock means KST'
    Assert-TimeTest ((ConvertTo-Kst $expected.UtcDateTime) -eq $expected) 'core typed UTC DateTime keeps instant'
    $log = Join-Path $fixture 'window.log'
    $now = [DateTimeOffset]::UtcNow
    $recentUtc = $now.AddMinutes(-2).ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'")
    [IO.File]::WriteAllLines($log, @("$recentUtc INFO TIMEMARK"))
    Assert-TimeTest (@(Get-DebugLogWindow $log).Count -eq 1) 'core recent UTC log retained on local host'
    if (-not $CoreOnly) {
        Assert-TimeTest ((ConvertTo-Kst $expected.ToUnixTimeSeconds()) -eq $expected) 'epoch seconds'
        Assert-TimeTest ((ConvertTo-Kst ([string]$expected.ToUnixTimeMilliseconds())) -eq $expected) 'epoch milliseconds string'
        Assert-TimeTest ((ConvertTo-Kst $expected) -eq $expected) 'typed DateTimeOffset keeps instant'
        Assert-TimeTest ((ConvertTo-Kst $expected.LocalDateTime) -eq $expected) 'typed Local DateTime keeps instant'
        Assert-TimeTest ((ConvertTo-Kst $expected.DateTime) -eq $expected) 'typed Unspecified DateTime means KST'
        foreach ($offset in @([TimeSpan]::FromHours(-7), [TimeSpan]::FromMinutes(330), [TimeSpan]::FromHours(14))) {
            $value = $expected.ToOffset($offset)
            Assert-TimeTest ((ConvertTo-Kst $value) -eq $expected) "typed offset $offset keeps instant"
            Assert-TimeTest ((ConvertTo-Kst $value.ToString('o')) -eq $expected) "string offset $offset keeps instant"
        }
        Assert-TimeTest ((ConvertTo-Kst '2026-11-05T12:00:00+0900') -eq $expected) 'compact offset supported'
        Assert-TimeTest ($null -eq (ConvertTo-Kst 'not-a-time')) 'invalid time stays unparseable'
        Assert-TimeTest ($null -eq (ConvertTo-Kst $null)) 'missing time stays missing'
        $jsonTs = ('{"ts":"2026-11-05T03:00:00Z"}' | ConvertFrom-Json).ts
        Assert-TimeTest ((ConvertTo-Kst $jsonTs) -eq $expected) 'ConvertFrom-Json timestamp keeps instant'
        foreach ($offset in @([TimeSpan]::Zero, [TimeSpan]::FromHours(9), [TimeSpan]::FromHours(-7), [TimeSpan]::FromMinutes(330), [TimeSpan]::FromHours(14))) {
            $recent = $now.AddMinutes(-2).ToOffset($offset).ToString('o')
            $old = $now.AddHours(-2).ToOffset($offset).ToString('o')
            [IO.File]::WriteAllLines($log, @("$old INFO TIMEMARK old", "$recent INFO TIMEMARK recent", '  continuation retained', 'invalid timestamp retained'))
            $window = @(Get-DebugLogWindow $log)
            Assert-TimeTest ($window.Count -eq 3 -and $window[0] -like '* recent') "reader compares instants for offset $offset"
            $summary = @(Get-DebugStageSummary $log 'dev')
            Assert-TimeTest ($summary[0].count -eq 1 -and $summary[0].lastAt -eq $recent) "stage count and original lastAt for offset $offset"
        }
        foreach ($stamp in @($recentUtc, ($now.AddMinutes(-2).ToString('yyyy-MM-ddTHH:mm:ss') + 'Z'), ($now.AddMinutes(-2).ToOffset($KstOffset).ToString('yyyy-MM-ddTHH:mm:ss.fff') + '+0900'), $now.AddMinutes(-2).LocalDateTime.ToString('yyyy-MM-ddTHH:mm:ss.fff'))) {
            [IO.File]::WriteAllLines($log, @("$stamp INFO TIMEMARK"))
            $summary = @(Get-DebugStageSummary $log 'dev')
            Assert-TimeTest ($summary[0].count -eq 1 -and $summary[0].lastAt -eq $stamp) "stage timestamp form $stamp"
        }
        $jsonl = Join-Path $fixture 'stages.jsonl'
        [IO.File]::WriteAllLines($jsonl, @(
            '{"sid":"tz","reqId":"r1","stage":"request_sent","ts":"2026-11-05T03:00:00Z","source":"fixture","version":"test"}',
            '{"sid":"tz","reqId":"r1","stage":"server_answer_received","ts":"2026-11-05 12:00:00.250"}',
            '{"sid":"tz","reqId":"r1","stage":"render_called","ts":"2026-11-04T20:00:00.300-07:00"}',
            ('{"sid":"tz","reqId":"r1","stage":"render_ok","ts":' + ($expected.ToUnixTimeMilliseconds() + 400) + ',"ok":true}')
        ))
        $output = (& $g2 -LogPath $jsonl -Last 0) -join "`n"
        Assert-TimeTest ($output -match 'first=2026-11-05 12:00:00 KST') 'CLI KST header unchanged'
        Assert-TimeTest ($output -match 'answer_ms=250 render_ms=100 e2e_ms=400 span_ms=400 missing=-') 'CLI mixed timestamp latency'
        Assert-TimeTest ($output -match 'reqSummary: total=1 renderOk=1 open=0' -and $output -match 'A=server_answer_received present B=render_ok present C=source fixture') 'CLI summary and verdict unchanged'
        $sinceOutput = (& $g2 -LogPath $jsonl -Last 0 -Since '2026-11-05T03:00:00.250Z') -join "`n"
        Assert-TimeTest ($sinceOutput -match 'sinceDropped=1' -and $sinceOutput -match 'missing=request_sent') 'CLI Since compares absolute instants'
    }
} finally {
    $resolvedFixture = [IO.Path]::GetFullPath($fixture)
    $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
    if (-not $resolvedFixture.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase) -or (Split-Path $resolvedFixture -Leaf) -notlike 'g2-time-tests-*') { throw 'unsafe fixture cleanup target' }
    Remove-Item -LiteralPath $resolvedFixture -Recurse -Force
}
Write-Output ("RESULT passed={0} failed={1} PS={2} localOffset={3}" -f $script:passed, $script:failed, $PSVersionTable.PSVersion, [TimeZoneInfo]::Local.GetUtcOffset($expected.UtcDateTime))
if ($script:failed -gt 0) { exit 1 }
