# Start-G2Display-18790.ps1 — G2 v7 g2-display 정적 파일을 127.0.0.1:18790 전용
# 비승격 정적서버로 서빙한다. elevated 18180·Tailscale·방화벽은 건드리지 않는다.
# 소스 원본은 손대지 않고 var\g2-display\serve-root TEMP 사본을 서빙한다.
# QR 자산(auth-qr.svg, payload=http://127.0.0.1:18180/chat)은 serve-assets에서 복사.
# -DebugPreview: 18791에서 G2 소스만 서빙하고 상태 파일은 debug-preview에 기록한다.
# 종료: scripts\g2\Stop-G2Display-18790.ps1
[CmdletBinding()]
param([switch]$DebugPreview)
$ErrorActionPreference = 'Stop'
$Root  = 'C:\AbandonWare\demo-1\demo-1\src'
$Src   = Join-Path $Root 'main\resources\static\assets\g2-display'
$Asset = Join-Path $Root 'data\agent-handoff\devin-g2v-serve18790-261104g2v\serve-assets'
$Run   = Join-Path $Root 'var\g2-display'
$Port  = 18790
$Host_ = '127.0.0.1'
if ($DebugPreview) {
    $Port = 18791
    $Run = Join-Path $Root 'var\g2-display\debug-preview'
}
$Serve = if ($DebugPreview) { $Src } else { Join-Path $Run 'serve-root' }

if (-not (Test-Path -LiteralPath (Join-Path $Src 'index.html'))) {
    Write-Host "FAIL source statics missing: $Src"
    exit 2
}
$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    Write-Host ("FAIL port {0} already listening pid={1}" -f $Port, ($busy.OwningProcess -join ','))
    exit 3
}
New-Item -ItemType Directory -Force -Path $Run | Out-Null
if (-not $DebugPreview) {
    New-Item -ItemType Directory -Force -Path $Serve | Out-Null
    Get-ChildItem -LiteralPath $Src -File | Copy-Item -Destination $Serve -Force
    if (Test-Path -LiteralPath $Asset) {
        Get-ChildItem -LiteralPath $Asset -File | Copy-Item -Destination $Serve -Force
    }
}
$out = Join-Path $Run 'server.out.log'
$err = Join-Path $Run 'server.err.log'
$py = (Get-Command python -ErrorAction Stop).Source
$args_ = @('-B','-m','http.server',"$Port",'--bind',$Host_,'--directory',"`"$Serve`"")
$p = Start-Process -FilePath $py -ArgumentList $args_ -WorkingDirectory $Run `
     -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
$ok = $false
$listenerId = 0
for ($i = 0; $i -lt 20 -and -not $ok; $i++) {
    if ($p.HasExited) { break }
    Start-Sleep -Milliseconds 300
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri "http://${Host_}:$Port/index.html" -TimeoutSec 2
        $listener = Get-NetTCPConnection -LocalAddress $Host_ -LocalPort $Port -State Listen -ErrorAction Stop
        $listenerId = [int]$listener.OwningProcess
        $listenerProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$listenerId" -ErrorAction Stop
        # On Windows, a virtualenv python.exe may delegate to its child interpreter.
        $ownsListener = ($listenerId -eq $p.Id -or $listenerProcess.ParentProcessId -eq $p.Id)
        $ok = ($r.StatusCode -eq 200 -and $ownsListener -and -not $p.HasExited)
    } catch { Start-Sleep -Milliseconds 300 }
}
if (-not $ok) {
    if (-not $p.HasExited) { $p.Kill() }
    Write-Host "FAIL probe http://${Host_}:$Port/index.html — see $err"
    exit 1
}
"$listenerId" | Set-Content -LiteralPath (Join-Path $Run 'server.pid') -Encoding ascii
[ordered]@{ pid=$listenerId; port=$Port; host=$Host_; serveRoot=$Serve;
            started=(Get-Date).ToString('yyyy-MM-dd HH:mm:ss KST');
            processStartedUtc=$listenerProcess.CreationDate.ToUniversalTime().ToString('o') } |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Run 'server.json') -Encoding utf8

Write-Host ("READY http://{0}:{1}/index.html pid={2} root={3}" -f $Host_, $Port, $listenerId, $Serve)
if ($DebugPreview) {
    Write-Host 'stop: powershell -NoProfile -File scripts\g2\Stop-G2Display-18790.ps1 -DebugPreview'
    exit 0
}
Write-Host ("QR    http://{0}:{1}/auth.html  (payload http://127.0.0.1:18180/chat)" -f $Host_, $Port)
Write-Host  "stop: powershell -NoProfile -File scripts\g2\Stop-G2Display-18790.ps1"
exit 0
