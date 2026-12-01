# Grok Bot brief placer (R6 step 3). Read-only on repo; only moves a brief into Downloads.
# Usage: powershell -NoProfile -File C:\Users\nninn\grokbot-tools\Place-Brief.ps1 -Name PASTE_X_y_20261004.txt -Sha 0123456789ab
param([Parameter(Mandatory=$true)][string]$Name,[string]$Sha='')
$src = Join-Path 'C:\Users\nninn' $Name
$dst = Join-Path 'C:\Users\nninn\Downloads' $Name
if (Test-Path $src) { Move-Item -Force $src $dst }
if (-not (Test-Path $dst)) { Write-Output "MISSING $dst"; exit 2 }
$len = (Get-Item $dst).Length
$h = (Get-FileHash $dst -Algorithm SHA256).Hash.Substring(0,12).ToLower()
$ok = ($Sha -eq '') -or ($Sha.ToLower() -eq $h)
Write-Output ("{0} {1} {2} {3}" -f $len, $h, $(if($ok){'MATCH'}else{'MISMATCH'}), $dst)
if (-not $ok) { exit 1 }
