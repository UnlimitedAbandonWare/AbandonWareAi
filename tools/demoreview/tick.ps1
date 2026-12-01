# Lane B demoreview hourly tick. usage: powershell -NoProfile -ExecutionPolicy Bypass -File tick.ps1 -N 12 [-DryRun]
param([int]$N=12,[switch]$DryRun,[string]$Start='10:00')
$env:PYTHONIOENCODING='utf-8'; [Console]::OutputEncoding=[Text.Encoding]::UTF8
$a=@('-B',"$PSScriptRoot\tick.py",'--n',"$N",'--start',$Start); if($DryRun){$a+='--dry-run'}
& python @a
& python -B "$PSScriptRoot\reconcile.py"   # Abara 2026-11-02 status-line reconcile (revert: tick.ps1.bak-reconcile1102)
