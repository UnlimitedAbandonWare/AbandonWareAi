# Stop-G2Display-18790.ps1 — Start-G2Display-18790.ps1이 띄운 18790 서버를 정지한다.
# cmdline에 'g2-display'와 '18790'이 모두 확인된 python PID만 종료한다(외국 PID 보호).
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$Root = 'C:\AbandonWare\demo-1\demo-1\src'
$Run  = Join-Path $Root 'var\g2-display'
$Port = 18790
$stopped = $false

function Stop-G2OwnPid([int]$procId) {
    $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue).CommandLine
    if ($cmd -and $cmd -match 'g2-display' -and $cmd -match "$Port") {
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        return $true
    }
    return $false
}

$pidFile = Join-Path $Run 'server.pid'
if (Test-Path -LiteralPath $pidFile) {
    $ownPid = 0
    [void][int]::TryParse((Get-Content -LiteralPath $pidFile -Raw).Trim(), [ref]$ownPid)
    if ($ownPid -gt 0) { $stopped = (Stop-G2OwnPid $ownPid) -or $stopped }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
}
# fallback: pidfile이 없거나 무효면 18790 리스너 중 우리 cmdline이 확인되는 것만 정리
foreach ($c in (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
    $stopped = (Stop-G2OwnPid ([int]$c.OwningProcess)) -or $stopped
}
Start-Sleep -Milliseconds 500
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "FAIL port $Port still listening"
    exit 1
}
Write-Host ("OK stopped={0} port {1} free" -f $stopped, $Port)
exit 0
