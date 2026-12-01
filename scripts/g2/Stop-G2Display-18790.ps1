# Stop-G2Display-18790.ps1 — Start-G2Display-18790.ps1이 띄운 18790 서버를 정지한다.
# 선택한 포트와 서빙 경로가 모두 일치하는 Python 프로세스만 종료한다.
[CmdletBinding()]
param([switch]$DebugPreview)
$ErrorActionPreference = 'Stop'
$Root = 'C:\AbandonWare\demo-1\demo-1\src'
$Run  = Join-Path $Root 'var\g2-display'
$Port = 18790
$Serve = Join-Path $Run 'serve-root'
if ($DebugPreview) {
    $Port = 18791
    $Run = Join-Path $Root 'var\g2-display\debug-preview'
    $Serve = Join-Path $Root 'main\resources\static\assets\g2-display'
}
$stopped = $false

function Stop-G2OwnPid([int]$procId, [string]$expectedStartUtc = '') {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
    $cmd = [string]$proc.CommandLine
    if ($expectedStartUtc -and (-not $proc -or $proc.CreationDate.ToUniversalTime() -ne ([datetime]$expectedStartUtc).ToUniversalTime())) {
        return $false
    }
    $servePath = [regex]::Escape($Serve)
    if ($proc.Name -match '^python(?:w)?(?:[0-9.]+)?\.exe$' -and
        $cmd -match "(?:^|\s)-m\s+http\.server\s+$Port\s+--bind\s+127\.0\.0\.1\s+--directory\s+`"?$servePath`"?\s*$") {
        Stop-Process -Id $procId -Force -ErrorAction Stop
        return $true
    }
    return $false
}

$pidFile = Join-Path $Run 'server.pid'
$receiptFile = Join-Path $Run 'server.json'
if ($DebugPreview) {
    $listener = Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($listener) {
        $receipt = if (Test-Path -LiteralPath $receiptFile) { Get-Content -LiteralPath $receiptFile -Raw | ConvertFrom-Json }
        if (-not $receipt -or $receipt.pid -ne $listener.OwningProcess -or $receipt.port -ne $Port -or
            $receipt.serveRoot -ne $Serve -or -not $receipt.processStartedUtc -or
            -not (Stop-G2OwnPid $receipt.pid $receipt.processStartedUtc)) {
            Write-Host "FAIL debug preview owner unproven on port $Port"
            exit 1
        }
        $stopped = $true
    }
} elseif (Test-Path -LiteralPath $pidFile) {
    $ownPid = 0
    [void][int]::TryParse((Get-Content -LiteralPath $pidFile -Raw).Trim(), [ref]$ownPid)
    if ($ownPid -gt 0) { $stopped = (Stop-G2OwnPid $ownPid) -or $stopped }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
}
# fallback: pidfile이 없거나 무효면 18790 리스너 중 우리 cmdline이 확인되는 것만 정리
if (-not $DebugPreview) {
    foreach ($c in (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
        $stopped = (Stop-G2OwnPid ([int]$c.OwningProcess)) -or $stopped
    }
}
Start-Sleep -Milliseconds 500
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "FAIL port $Port still listening"
    exit 1
}
if ($DebugPreview) {
    foreach ($file in @($pidFile, $receiptFile)) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force }
    }
}
Write-Host ("OK stopped={0} port {1} free" -f $stopped, $Port)
exit 0
