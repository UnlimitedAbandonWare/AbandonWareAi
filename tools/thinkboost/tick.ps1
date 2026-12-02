# Lane A thinkboost tick. usage: powershell -NoProfile -ExecutionPolicy Bypass -File tick.ps1 [-DryRun]
param([switch]$DryRun)
$env:PYTHONIOENCODING='utf-8'; [Console]::OutputEncoding=[Text.Encoding]::UTF8
$a=@('-B',"$PSScriptRoot\tick.py"); if($DryRun){$a+='--dry-run'}
& python @a
