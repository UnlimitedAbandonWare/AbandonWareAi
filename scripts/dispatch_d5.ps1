param()
$b = 'C:\Users\nninn\Downloads\PASTE_DEVIN_6x-unlimited-d5-doc-refresh_20261118-1110.txt'
Write-Host "Launching d5 ..."
for ($attempt = 1; $attempt -le 20; $attempt++) {
    $out = & 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' -NoProfile -ExecutionPolicy Bypass -File 'C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1' -Brief $b -CpuWaitSeconds 1 2>&1
    $outStr = $out -join " "
    Write-Host "  Attempt ${attempt}: $outStr"
    if ($outStr -match 'runDir' -or $outStr -match '"ok":true' -or $outStr -match 'already_running' -or $outStr -match 'already_ran') {
        Write-Host "  -> Successfully launched d5!"
        break
    }
    Start-Sleep -Seconds 2
}
