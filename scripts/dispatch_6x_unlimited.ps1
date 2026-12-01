param()
$briefs = @(
    'C:\Users\nninn\Downloads\PASTE_DEVIN_6x-unlimited-d3-concurrency-mgr_20261118-1110.txt',
    'C:\Users\nninn\Downloads\PASTE_DEVIN_6x-unlimited-d4-flash-prefilter_20261118-1110.txt',
    'C:\Users\nninn\Downloads\PASTE_DEVIN_6x-unlimited-d5-doc-refresh_20261118-1110.txt',
    'C:\Users\nninn\Downloads\PASTE_DEVIN_6x-unlimited-d6-40m-observability_20261118-1110.txt'
)
foreach ($b in $briefs) {
    $leaf = Split-Path $b -Leaf
    Write-Host "Dispatching $leaf ..."
    for ($attempt = 1; $attempt -le 15; $attempt++) {
        $out = & 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' -NoProfile -ExecutionPolicy Bypass -File 'C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1' -Brief $b -CpuWaitSeconds 1 2>&1
        $outStr = $out -join " "
        Write-Host "  Attempt ${attempt}: $outStr"
        if ($outStr -match 'runDir' -or $outStr -match '"ok":true' -or $outStr -match 'already_running') {
            Write-Host "  -> Successfully launched $leaf"
            break
        }
        Start-Sleep -Seconds 2
    }
}
