# Deploy canonical source (demo-1 src\rule-breaker, where Devin may edit) -> runtime C:\AbandonWare\rule-breaker.
# Copies source only; never deletes runtime var\ (runs/metrics) or node_modules. Rebuild + test after copy.
param([switch]$DryRun)
$src='C:\AbandonWare\demo-1\demo-1\src\rule-breaker'; $dst='C:\AbandonWare\rule-breaker'
$flags=@('/E','/XD','node_modules','dist','var','reviews','runs','/NFL','/NDL','/NJH','/NP')
$srcFlags=@('/MIR','/NFL','/NDL','/NJH','/NP')
if ($DryRun) { $flags += '/L'; $srcFlags += '/L' }
robocopy $src $dst @flags | Select-Object -Last 6
robocopy "$src\src" "$dst\src" @srcFlags | Select-Object -Last 6
if (-not $DryRun) {
  if (Test-Path "$dst\dist") { Remove-Item -Recurse -Force "$dst\dist" }
  Push-Location $dst; npm install --no-audit --no-fund | Select-Object -Last 1; npm test 2>&1 | Select-Object -Last 8; Pop-Location
}