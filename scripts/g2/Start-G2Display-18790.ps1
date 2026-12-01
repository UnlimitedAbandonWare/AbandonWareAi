# Start-G2Display-18790.ps1 — G2 v7 g2-display 정적 파일을 127.0.0.1:18790 전용
# 비승격 정적서버로 서빙한다. elevated 18180·Tailscale·방화벽은 건드리지 않는다.
# 소스 원본은 손대지 않고 var\g2-display\serve-root TEMP 사본을 서빙한다.
# QR 자산(auth-qr.svg, payload=http://127.0.0.1:18180/chat)은 serve-assets에서 복사.
# 종료: scripts\g2\Stop-G2Display-18790.ps1
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$Root  = 'C:\AbandonWare\demo-1\demo-1\src'
$Src   = Join-Path $Root 'main\resources\static\assets\g2-display'
$Asset = Join-Path $Root 'data\agent-handoff\devin-g2v-serve18790-261104g2v\serve-assets'
$Run   = Join-Path $Root 'var\g2-display'
$Serve = Join-Path $Run 'serve-root'
$Port  = 18790
$Host_ = '127.0.0.1'

if (-not (Test-Path -LiteralPath (Join-Path $Src 'index.html'))) {
    Write-Host "FAIL source statics missing: $Src"
    exit 2
}
$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    Write-Host ("FAIL port {0} already listening pid={1} — run Stop-G2Display-18790.ps1 or free it" -f $Port, ($busy.OwningProcess -join ','))
    exit 3
}
New-Item -ItemType Directory -Force -Path $Serve | Out-Null
Get-ChildItem -LiteralPath $Src -File | Copy-Item -Destination $Serve -Force
if (Test-Path -LiteralPath $Asset) {
    Get-ChildItem -LiteralPath $Asset -File | Copy-Item -Destination $Serve -Force
}
$out = Join-Path $Run 'server.out.log'
$err = Join-Path $Run 'server.err.log'
$py = (Get-Command python -ErrorAction Stop).Source
$args_ = @('-B','-m','http.server',"$Port",'--bind',$Host_,'--directory',"`"$Serve`"")
$p = Start-Process -FilePath $py -ArgumentList $args_ -WorkingDirectory $Run `
     -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
"$($p.Id)" | Set-Content -LiteralPath (Join-Path $Run 'server.pid') -Encoding ascii
[ordered]@{ pid=$p.Id; port=$Port; host=$Host_; serveRoot=$Serve;
            started=(Get-Date).ToString('yyyy-MM-dd HH:mm:ss KST') } |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Run 'server.json') -Encoding utf8

$ok = $false
for ($i = 0; $i -lt 20 -and -not $ok; $i++) {
    Start-Sleep -Milliseconds 300
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri "http://${Host_}:$Port/index.html" -TimeoutSec 2
        $ok = ($r.StatusCode -eq 200)
    } catch { Start-Sleep -Milliseconds 300 }
}
if (-not $ok) {
    Write-Host "FAIL probe http://${Host_}:$Port/index.html — see $err"
    exit 1
}
Write-Host ("READY http://{0}:{1}/index.html pid={2} root={3}" -f $Host_, $Port, $p.Id, $Serve)
Write-Host ("QR    http://{0}:{1}/auth.html  (payload http://127.0.0.1:18180/chat)" -f $Host_, $Port)
Write-Host  "stop: powershell -NoProfile -File scripts\g2\Stop-G2Display-18790.ps1"
exit 0
