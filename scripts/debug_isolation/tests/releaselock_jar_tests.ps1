# releaselock_jar_tests.ps1 - unit tests for Release-Lock + jar buildId parsing.
# Uses a temp lock dir (never the real var\debug-isolation\locks). Exit 0 = all pass.
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$here = $PSScriptRoot
$lockScript = Join-Path $here '..\Release-Lock.ps1'
$stageScript = Join-Path $here '..\Stage-InstanceJar.ps1'
$tmp = Join-Path $env:TEMP ("dbgiso-test-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$pass = 0; $fail = 0
function T($name, $cond, $detail = '') {
    if ($cond) { $script:pass++; Write-Output "PASS $name" }
    else { $script:fail++; Write-Output "FAIL $name :: $detail" }
}
function Invoke-RL([string[]]$ArgList) {
    $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $lockScript @ArgList 2>&1
    return @{ code = $LASTEXITCODE; json = ($out | ConvertFrom-Json -ErrorAction SilentlyContinue); text = ($out | Out-String) }
}

try {
    # --- acquire ---
    $a1 = Invoke-RL @('-Action','acquire','-Instance','meta-display','-Holder','agent-A','-LockRoot',$tmp,'-BuildId','b1')
    T 'acquire exit0' ($a1.code -eq 0 -and $a1.json.ok) ($a1.text)
    $lockFile = Join-Path $tmp 'release-meta-display.lock.json'
    T 'lock file exists' (Test-Path -LiteralPath $lockFile)
    $lk = Get-Content -LiteralPath $lockFile -Raw | ConvertFrom-Json
    T 'lock fields' ($lk.instance -eq 'meta-display' -and $lk.holder -eq 'agent-A' -and $lk.buildId -eq 'b1' -and $lk.pid -gt 0 -and $lk.acquiredAt -and $lk.expiresAt)

    # --- acquire-again (held -> exit 3) ---
    $a2 = Invoke-RL @('-Action','acquire','-Instance','meta-display','-Holder','agent-B','-LockRoot',$tmp)
    T 'acquire-again exit3' ($a2.code -eq 3) "code=$($a2.code)"

    # --- status ---
    $st = Invoke-RL @('-Action','status','-Instance','meta-display','-LockRoot',$tmp)
    T 'status held' ($st.code -eq 0 -and $st.json.state.held -eq $true) ($st.text)

    # --- release wrong holder ---
    $r1 = Invoke-RL @('-Action','release','-Instance','meta-display','-Holder','agent-B','-LockRoot',$tmp)
    T 'release-wrong-holder exit4' ($r1.code -eq 4 -and $r1.json.reason -eq 'holder-mismatch') "code=$($r1.code)"
    T 'lock survives wrong release' (Test-Path -LiteralPath $lockFile)

    # --- release correct holder ---
    $r2 = Invoke-RL @('-Action','release','-Instance','meta-display','-Holder','agent-A','-LockRoot',$tmp)
    T 'release exit0' ($r2.code -eq 0 -and $r2.json.ok) ($r2.text)
    T 'lock removed' (-not (Test-Path -LiteralPath $lockFile))

    # --- stale break: expired + dead pid ---
    $stale = [ordered]@{ schema='awx.release-lock.v1'; instance='meta-display'; holder='ghost'
        buildId='b0'; pid=99999999; host='h'; acquiredAt=(Get-Date).AddHours(-2).ToString('o')
        expiresAt=(Get-Date).AddHours(-1).ToString('o') }
    [IO.File]::WriteAllText($lockFile, ($stale | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    $b1 = Invoke-RL @('-Action','break-stale','-Instance','meta-display','-Holder','x','-LockRoot',$tmp)
    T 'break-stale expired+dead exit0' ($b1.code -eq 0 -and $b1.json.ok) ($b1.text)
    T 'stale lock removed' (-not (Test-Path -LiteralPath $lockFile))

    # --- stale break refused: not expired ---
    $live = [ordered]@{ schema='awx.release-lock.v1'; instance='meta-display'; holder='ghost'
        buildId='b0'; pid=99999999; host='h'; acquiredAt=(Get-Date).ToString('o')
        expiresAt=(Get-Date).AddHours(1).ToString('o') }
    [IO.File]::WriteAllText($lockFile, ($live | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    $b2 = Invoke-RL @('-Action','break-stale','-Instance','meta-display','-Holder','x','-LockRoot',$tmp)
    T 'break-stale not-expired exit5' ($b2.code -eq 5) "code=$($b2.code)"

    # --- stale break refused: expired but pid alive ---
    $livePid = [ordered]@{ schema='awx.release-lock.v1'; instance='meta-display'; holder='ghost'
        buildId='b0'; pid=$PID; host='h'; acquiredAt=(Get-Date).AddHours(-2).ToString('o')
        expiresAt=(Get-Date).AddHours(-1).ToString('o') }
    [IO.File]::WriteAllText($lockFile, ($livePid | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    $b3 = Invoke-RL @('-Action','break-stale','-Instance','meta-display','-Holder','x','-LockRoot',$tmp)
    T 'break-stale pid-alive exit5' ($b3.code -eq 5) "code=$($b3.code)"

    # --- history written ---
    T 'history.jsonl written' ((Test-Path -LiteralPath (Join-Path $tmp 'history.jsonl')) -and ((Get-Content (Join-Path $tmp 'history.jsonl')).Count -ge 5))

    # --- buildId fallback parse (git.properties reader) ---
    # Make a tiny jar containing BOOT-INF/classes/git.properties with awx.build.id.
    $fakeJar = Join-Path $tmp 'fake.jar'
    $fs = [IO.File]::Create($fakeJar); $fs.Close()
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    Add-Type -AssemblyName System.IO.Compression
    $zip = [IO.Compression.ZipFile]::Open($fakeJar, 'Update')
    $e = $zip.CreateEntry('BOOT-INF/classes/git.properties')
    $w = New-Object IO.StreamWriter($e.Open())
    $w.Write("awx.build.id=dbgiso-test-1234`n"); $w.Dispose()
    $zip.Dispose()
    # Pull only the Read-JarProperty function out of Stage-InstanceJar.ps1 (the script
    # body needs -Instance, so a plain dot-source would prompt/fail).
    $src = Get-Content -LiteralPath $stageScript -Raw
    $fnText = ($src -split '(?m)^function Read-JarProperty')[1]
    $fnText = 'function Read-JarProperty' + ($fnText -split '(?m)^function ')[0]
    Invoke-Expression $fnText
    $bid = Read-JarProperty $fakeJar 'BOOT-INF/classes/git.properties' 'awx.build.id'
    T 'buildId parse' ($bid -eq 'dbgiso-test-1234') "got=$bid"
    $bidNone = Read-JarProperty $fakeJar 'BOOT-INF/classes/git.properties' 'missing.key'
    T 'buildId parse missing-null' ($null -eq $bidNone) "got=$bidNone"

    Write-Output "RESULT: pass=$pass fail=$fail"
    if ($fail -gt 0) { exit 1 }
    exit 0
} finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
