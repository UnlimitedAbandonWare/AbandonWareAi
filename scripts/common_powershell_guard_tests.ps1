# common_powershell_guard_tests.ps1 -- offline unit tests for common_powershell_guard.ps1.
# Temp fixtures only; never touches real system paths beyond spawning cmd.exe/powershell.exe.
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\common_powershell_guard_tests.ps1
[CmdletBinding()] param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'common_powershell_guard.ps1')

# Signal-window helpers must never open real UI in the test run.
$env:AWX_SUPPRESS_UI_ALERTS = '1'

$pass = 0; $fail = 0; $results = @()
function Add-Result([string]$Name, [bool]$Ok, [string]$Note) {
    $script:results += [pscustomobject]@{ test = $Name; result = ($(if ($Ok) { 'PASS' } else { 'FAIL' })); note = $Note }
    if ($Ok) { $script:pass++ } else { $script:fail++ }
}

# --- N1: CR/LF + outer whitespace stripped, '/' -> '\' ---
$n = Normalize-SafePath "  C:\work/a b/sub/file.txt`r`n"
Add-Result 'N1-newline-space-slash' ($n -eq 'C:\work\a b\sub\file.txt') "got='$n'"

# --- N2: null/empty/newline-only -> '' ---
Add-Result 'N2-null-empty' ((Normalize-SafePath $null) -eq '' -and (Normalize-SafePath '') -eq '' -and (Normalize-SafePath " `r`n ") -eq '') 'empty-input contract'

# --- N3: trailing separator trimmed (root preserved) ---
Add-Result 'N3-trailing-backslash' ((Normalize-SafePath 'C:\work\dir\') -eq 'C:\work\dir' -and (Normalize-SafePath 'C:\') -eq 'C:\') 'trim trailing sep'

# --- N4: long rooted path gets \\?\ prefix ---
$long = 'C:\' + ('a' * 260)
$n4 = Normalize-SafePath $long
Add-Result 'N4-longpath-prefix' ($n4.StartsWith('\\?\C:\')) "prefix=$($n4.Substring(0,8))"

# --- N5: long UNC path gets \\?\UNC\ prefix ---
$unc = '\\srv\share\' + ('b' * 260)
$n5 = Normalize-SafePath $unc
Add-Result 'N5-unc-prefix' ($n5.StartsWith('\\?\UNC\srv\share')) "prefix=$($n5.Substring(0,16))"

# --- N6: already-prefixed / short paths unchanged ---
$pre = '\\?\C:\already\ok'
Add-Result 'N6-prefixed-unchanged' ((Normalize-SafePath $pre) -eq $pre -and (Normalize-SafePath 'C:\short') -eq 'C:\short') 'idempotent'

# --- U1: Set-Utf8ConsoleEncoding sets UTF-8 on console + $OutputEncoding ---
Set-Utf8ConsoleEncoding
Add-Result 'U1-utf8-console' ([Console]::OutputEncoding.WebName -eq 'utf-8' -and $OutputEncoding.WebName -eq 'utf-8') "enc=$([Console]::OutputEncoding.WebName)"

$cmd = Join-Path $env:SystemRoot 'System32\cmd.exe'
$psx = Join-Path $PSHOME 'powershell.exe'

# --- V1: exit 0 -> ok, captured stdout ---
$v = Invoke-VerifiedNativeCommand $cmd @('/c', 'echo hello-awx')
Add-Result 'V1-exit0-stdout' ($v.ok -and $v.exitCode -eq 0 -and $v.error -eq '' -and ($v.stdout -match 'hello-awx')) "exit=$($v.exitCode)"

# --- V2: exit 3 -> ok=false, explicit error (no silent pass) ---
$v = Invoke-VerifiedNativeCommand $cmd @('/c', 'exit 3')
Add-Result 'V2-exit3-error' ((-not $v.ok) -and $v.exitCode -eq 3 -and ($v.error -match 'exit-3')) "err=$($v.error)"

# --- V3: missing exe -> explicit start failure, never silent ---
$missing = Join-Path $env:TEMP 'awx-no-such-exe-4f2a9c.exe'
$v = Invoke-VerifiedNativeCommand $missing @()
Add-Result 'V3-missing-exe' ((-not $v.ok) -and ($v.error -match 'start-failed')) "err=$($v.error)"

# --- V4: timeout -> killed, explicit timedOut ---
$sw = [Diagnostics.Stopwatch]::StartNew()
$v = Invoke-VerifiedNativeCommand $psx @('-NoProfile', '-Command', 'Start-Sleep 60') -TimeoutMs 1000
Add-Result 'V4-timeout-kill' ((-not $v.ok) -and $v.timedOut -and ($v.error -match 'timeout') -and ($sw.ElapsedMilliseconds -lt 15000)) "elapsed=$($sw.ElapsedMilliseconds)ms err=$($v.error)"

# --- V5: arg with space is passed as ONE argument ---
$argProbe = Join-Path $env:TEMP ('awx-argprobe-' + [guid]::NewGuid().ToString('N') + '.ps1')
try {
    Set-Content -LiteralPath $argProbe -Value 'if ($args.Count -eq 1 -and $args[0] -eq ''two words'') { exit 0 } else { exit 7 }' -Encoding ASCII
    $v = Invoke-VerifiedNativeCommand $psx @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $argProbe, 'two words')
    Add-Result 'V5-arg-space' ($v.ok -and $v.exitCode -eq 0) "exit=$($v.exitCode) err=$($v.error)"
} finally {
    Remove-Item -LiteralPath $argProbe -Force -ErrorAction SilentlyContinue
}

# --- V6: AllowedExitCodes honours non-zero success codes ---
$v = Invoke-VerifiedNativeCommand $cmd @('/c', 'exit 5') -AllowedExitCodes @(0, 5)
Add-Result 'V6-allowed-codes' ($v.ok -and $v.exitCode -eq 5 -and $v.error -eq '') "exit=$($v.exitCode)"

# --- H1: .bat child gets forced AWX_RAG_NO_PAUSE/AWX_NONINTERACTIVE, exit 0 ---
$hBat = Join-Path $env:TEMP ('awx-hs-env-' + [guid]::NewGuid().ToString('N') + '.bat')
try {
    Set-Content -LiteralPath $hBat -Encoding ASCII -Value @('@echo off', 'echo NO_PAUSE=%AWX_RAG_NO_PAUSE% NONINT=%AWX_NONINTERACTIVE%')
    $h = Invoke-HeadlessScript -Path $hBat -TimeoutMs 20000
    Add-Result 'H1-bat-env-exit0' ($h.ok -and $h.exitCode -eq 0 -and ($h.stdout -match 'NO_PAUSE=1') -and ($h.stdout -match 'NONINT=1') -and ($h.traceId -ne '') -and ($h.durationMs -ge 0)) "exit=$($h.exitCode) out=$($h.stdout.Trim())"
} finally {
    Remove-Item -LiteralPath $hBat -Force -ErrorAction SilentlyContinue
}

# --- H2: .bat exit /b 4 -> exact exitCode, explicit errorMessage ---
$hBat = Join-Path $env:TEMP ('awx-hs-fail-' + [guid]::NewGuid().ToString('N') + '.bat')
try {
    Set-Content -LiteralPath $hBat -Encoding ASCII -Value @('@echo off', 'exit /b 4')
    $h = Invoke-HeadlessScript -Path $hBat -TimeoutMs 20000
    Add-Result 'H2-bat-exit4' ((-not $h.ok) -and $h.exitCode -eq 4 -and ($h.errorMessage -ne '')) "exit=$($h.exitCode) err=$($h.errorMessage)"
} finally {
    Remove-Item -LiteralPath $hBat -Force -ErrorAction SilentlyContinue
}

# --- H3: .ps1 runs hidden, exit 0, captured stdout ---
$hPs = Join-Path $env:TEMP ('awx-hs-ok-' + [guid]::NewGuid().ToString('N') + '.ps1')
try {
    Set-Content -LiteralPath $hPs -Encoding ASCII -Value "Write-Output 'hs-ps-ok'; exit 0"
    $h = Invoke-HeadlessScript -Path $hPs -TimeoutMs 30000
    Add-Result 'H3-ps1-exit0' ($h.ok -and $h.exitCode -eq 0 -and ($h.stdout -match 'hs-ps-ok')) "exit=$($h.exitCode) err=$($h.errorMessage)"
} finally {
    Remove-Item -LiteralPath $hPs -Force -ErrorAction SilentlyContinue
}

# --- H4: missing script -> explicit not-found, never silent ---
$h = Invoke-HeadlessScript -Path (Join-Path $env:TEMP 'awx-no-such-script-9c1f.bat')
Add-Result 'H4-missing-script' ((-not $h.ok) -and ($h.errorMessage -match 'not-found')) "err=$($h.errorMessage)"

# --- H5: -LogPath tees stdout/stderr to a UTF-8 file ---
$hBat = Join-Path $env:TEMP ('awx-hs-tee-' + [guid]::NewGuid().ToString('N') + '.bat')
$hLog = Join-Path $env:TEMP ('awx-hs-tee-' + [guid]::NewGuid().ToString('N') + '.log')
try {
    Set-Content -LiteralPath $hBat -Encoding ASCII -Value @('@echo off', 'echo tee-marker-77')
    $h = Invoke-HeadlessScript -Path $hBat -LogPath $hLog -TimeoutMs 20000
    $logText = if (Test-Path -LiteralPath $hLog) { [IO.File]::ReadAllText($hLog) } else { '' }
    Add-Result 'H5-log-tee' ($h.ok -and ($h.logPath -eq (Normalize-SafePath $hLog)) -and ($logText -match 'tee-marker-77')) "logPath=$($h.logPath)"
} finally {
    Remove-Item -LiteralPath $hBat, $hLog -Force -ErrorAction SilentlyContinue
}

# --- H6: -TracePath appends one NDJSON row with traceId/exitCode ---
$hBat = Join-Path $env:TEMP ('awx-hs-tr-' + [guid]::NewGuid().ToString('N') + '.bat')
$hTr = Join-Path $env:TEMP ('awx-hs-tr-' + [guid]::NewGuid().ToString('N') + '.ndjson')
try {
    Set-Content -LiteralPath $hBat -Encoding ASCII -Value @('@echo off', 'exit /b 0')
    $h = Invoke-HeadlessScript -Path $hBat -TracePath $hTr -TraceId 'tid-unit-001' -TimeoutMs 20000
    $line = Get-Content -LiteralPath $hTr -TotalCount 1 -ErrorAction SilentlyContinue
    $row = if ($line) { $line | ConvertFrom-Json } else { $null }
    Add-Result 'H6-trace-ndjson' ($h.ok -and $row -and ($row.traceId -eq 'tid-unit-001') -and ($row.exitCode -eq 0) -and ($row.ok -eq $true) -and ($row.kind -eq 'Invoke-HeadlessScript')) "traceId=$($row.traceId)"
} finally {
    Remove-Item -LiteralPath $hBat, $hTr -Force -ErrorAction SilentlyContinue
}

# --- H7: errorMessage is secret-redacted ---
$hBat = Join-Path $env:TEMP ('awx-hs-red-' + [guid]::NewGuid().ToString('N') + '.bat')
try {
    Set-Content -LiteralPath $hBat -Encoding ASCII -Value @('@echo off', 'echo token=secretval9 1>&2', 'exit /b 9')
    $h = Invoke-HeadlessScript -Path $hBat -TimeoutMs 20000
    Add-Result 'H7-redacted-error' ((-not $h.ok) -and ($h.errorMessage -match '<redacted>') -and ($h.errorMessage -notmatch 'secretval9')) "err=$($h.errorMessage)"
} finally {
    Remove-Item -LiteralPath $hBat -Force -ErrorAction SilentlyContinue
}

# --- H8: .py runs via python -B (skipped pass when python absent) ---
$pyProbe = Get-Command python -ErrorAction SilentlyContinue
if ($pyProbe) {
    $hPy = Join-Path $env:TEMP ('awx-hs-py-' + [guid]::NewGuid().ToString('N') + '.py')
    try {
        Set-Content -LiteralPath $hPy -Encoding ASCII -Value "import sys`nprint('hs-py-ok')`nsys.exit(0)"
        $h = Invoke-HeadlessScript -Path $hPy -TimeoutMs 30000
        Add-Result 'H8-py-exit0' ($h.ok -and $h.exitCode -eq 0 -and ($h.stdout -match 'hs-py-ok')) "exit=$($h.exitCode) err=$($h.errorMessage)"
    } finally {
        Remove-Item -LiteralPath $hPy -Force -ErrorAction SilentlyContinue
    }
} else {
    Add-Result 'H8-py-exit0' $true 'skipped-no-python-on-path'
}

# --- H9: .ps1 arg with space arrives as ONE literal argument ---
$hPs = Join-Path $env:TEMP ('awx-hs-arg-' + [guid]::NewGuid().ToString('N') + '.ps1')
try {
    Set-Content -LiteralPath $hPs -Encoding ASCII -Value "if (`$args.Count -eq 1 -and `$args[0] -eq 'two words') { exit 0 } else { exit 7 }"
    $h = Invoke-HeadlessScript -Path $hPs -ArgumentList @('two words') -TimeoutMs 30000
    Add-Result 'H9-ps1-arg-space' ($h.ok -and $h.exitCode -eq 0) "exit=$($h.exitCode) err=$($h.errorMessage)"
} finally {
    Remove-Item -LiteralPath $hPs -Force -ErrorAction SilentlyContinue
}

# --- H10: unsupported extension -> explicit error, never silent ---
$hTxt = Join-Path $env:TEMP ('awx-hs-txt-' + [guid]::NewGuid().ToString('N') + '.txt')
try {
    Set-Content -LiteralPath $hTxt -Encoding ASCII -Value 'not runnable'
    $h = Invoke-HeadlessScript -Path $hTxt
    Add-Result 'H10-unsupported-ext' ((-not $h.ok) -and ($h.errorMessage -match 'unsupported-extension')) "err=$($h.errorMessage)"
} finally {
    Remove-Item -LiteralPath $hTxt -Force -ErrorAction SilentlyContinue
}

# --- S1: env suppression -> shown=false ---
$s = Show-AwxSignalWindow -Kind Error -Message 'unit-test'
Add-Result 'S1-env-suppress' ((-not $s.shown) -and ($s.reason -eq 'suppressed')) "reason=$($s.reason)"

# --- S2: -SuppressAlert switch -> shown=false ---
$s = Show-AwxSignalWindow -Kind Hold -SuppressAlert
Add-Result 'S2-switch-suppress' ((-not $s.shown) -and ($s.reason -eq 'suppressed')) "reason=$($s.reason)"

# --- S3: normal success (ExitCode 0) never opens a window ---
$s = Show-AwxSignalWindow -Kind Error -ExitCode 0
Add-Result 'S3-success-no-alert' ((-not $s.shown) -and ($s.reason -eq 'success-no-alert')) "reason=$($s.reason)"

# --- R1: free TCP port -> reusable=false ---
$l = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$l.Start()
$freePort = ([System.Net.IPEndPoint]$l.LocalEndpoint).Port
$l.Stop()
$r = Get-ReusableNamedProcess -Name 'awx-unit-free' -Port $freePort
Add-Result 'R1-free-port' ((-not $r.reusable) -and ($r.via -eq 'none')) "via=$($r.via) detail=$($r.detail)"

# --- R2: held named mutex -> reusable=true via mutex ---
$mxName = 'Local\awx.test.' + [guid]::NewGuid().ToString('N')
$mx = [System.Threading.Mutex]::new($false, $mxName)
try {
    $r = Get-ReusableNamedProcess -Name 'watcher' -MutexName $mxName
    Add-Result 'R2-mutex-hit' ($r.reusable -and ($r.via -eq 'mutex')) "via=$($r.via) detail=$($r.detail)"
} finally {
    $mx.Dispose()
}

# --- R3: live TCP listener -> reusable=true via port ---
$l = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$l.Start()
try {
    $usedPort = ([System.Net.IPEndPoint]$l.LocalEndpoint).Port
    $r = Get-ReusableNamedProcess -Name 'watcher' -Port $usedPort
    Add-Result 'R3-port-hit' ($r.reusable -and ($r.via -eq 'port')) "via=$($r.via) detail=$($r.detail)"
} finally {
    $l.Stop()
}

# --- R4: live pid from pidfile -> reusable=true; absent file -> false ---
$pidFile = Join-Path $env:TEMP ('awx-pid-' + [guid]::NewGuid().ToString('N') + '.txt')
try {
    Set-Content -LiteralPath $pidFile -Encoding ASCII -Value "$PID"
    $r = Get-ReusableNamedProcess -Name 'watcher' -PidFile $pidFile
    $hit = $r.reusable -and ($r.via -eq 'pidfile') -and ($r.pid -eq $PID)
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
    $r2 = Get-ReusableNamedProcess -Name 'watcher' -PidFile $pidFile
    Add-Result 'R4-pidfile' ($hit -and (-not $r2.reusable)) "hit=$hit via2=$($r2.via) detail=$($r2.detail)"
} finally {
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
}

$results | Format-Table -AutoSize
"RESULT: $pass/$($pass + $fail) PASS"
if ($fail -gt 0) { exit 1 } else { exit 0 }
