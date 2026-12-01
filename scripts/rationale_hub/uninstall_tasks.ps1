# uninstall_tasks.ps1 - remove the rationale-hub tasks (does not delete var\rationale-hub data) and stop the hub process.
# -WhatIf : print what would be removed/stopped as JSON and exit without changes (read-only queries only).
param([switch]$WhatIf)
$names = 'GrokBot-RationaleHub', 'GrokBot-RationaleHourly'
$hubPids = @(Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -match 'rationale_hub\\hub_server\.py' } | ForEach-Object { $_.ProcessId })
if ($WhatIf) {
  $plan = [ordered]@{ whatif = $true; hubPids = $hubPids; tasks = @() }
  foreach ($n in $names) {
    $plan.tasks += [ordered]@{ name = $n; present = [bool](Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) }
  }
  $plan | ConvertTo-Json -Depth 4
  exit 0
}
foreach ($n in $names) {
  if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue; Unregister-ScheduledTask -TaskName $n -Confirm:$false; "removed $n" } else { "absent $n" }
}
$hubPids | ForEach-Object { Stop-Process -Id $_ -Force; "stopped hub pid $_" }
