#requires -Version 5.1
# Actual stop functions, synthetic process/port inputs only. No real process kill.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'stop_rag_stack.ps1')
$script:FixtureRoot = Join-Path $env:TEMP ('awx-stop-fixture-' + [guid]::NewGuid().ToString('N'))
$null=[IO.Directory]::CreateDirectory($script:FixtureRoot)
$script:Pass = 0; $script:Fail = 0
function Assert-True { param([bool]$Value); if (-not $Value) { throw 'fixture-assertion' } }
function Case { param([string]$Name,[scriptblock]$Body)
    try { & $Body; $script:Pass++; Write-Output "PASS $Name" }
    catch { $script:Fail++; Write-Output ("FAIL {0} [{1}]" -f $Name,$_.FullyQualifiedErrorId) }
}
function Reset-Fixture {
    $script:RagRoot=$script:FixtureRoot; $script:StopMetaDisplay=$true; $script:StopWear=$false
    $script:StopDryRun=$false; $script:StopTimeout=1; $script:StopGrace=0
    $script:Processes=@{}; $script:Dead=@{}; $script:Kills=@(); $script:TreeKills=0
    $script:Connections=@(); $script:Tree=@(); $script:Reaps=0; $script:IdentityReads=@{}
    $script:ReuseId=0; $script:ReuseAt=999; $script:WindowCloses=0; $script:LastReport=$null
    $script:Candidates=@(); $script:Manifest=$null; $script:WindowCloseIds=@()
}
function Add-FixtureProcess {
    param([int]$Id,[string]$Name='java.exe',[string]$Command='', [string]$Role='dev')
    $script:Processes[$Id]=[pscustomobject]@{ProcessId=$Id;ParentProcessId=900;Name=$Name;
        CommandLine=$Command;CreationDate=[datetime]'2026-01-01T00:00:00Z';role=$Role}
}
function Get-CimInstance {
    param($ClassName,$Filter,$ErrorAction)
    $rows=@($script:Processes.Values|Where-Object {-not $script:Dead.ContainsKey([int]$_.ProcessId)})
    if ($Filter -match '^ProcessId=(\d+)$') { return @($rows|Where-Object {$_.ProcessId -eq [int]$Matches[1]}) }
    if ($Filter -match 'powershell.exe') { return @($rows|Where-Object {$_.Name -in @('powershell.exe','pwsh.exe')}) }
    return $rows
}
function Get-NetTCPConnection { param($State,$LocalPort,$ErrorAction)
    return @($script:Connections|Where-Object {-not $script:Dead.ContainsKey([int]$_.OwningProcess)})
}
function Get-AwxProcessIdentity { param([int]$ProcessId)
    if ($script:Dead.ContainsKey($ProcessId) -or -not $script:Processes.ContainsKey($ProcessId)) {return $null}
    if (-not $script:IdentityReads.ContainsKey($ProcessId)) {$script:IdentityReads[$ProcessId]=0}
    $script:IdentityReads[$ProcessId]++
    $p=$script:Processes[$ProcessId]
    if ($ProcessId -eq $script:ReuseId -and $script:IdentityReads[$ProcessId] -ge $script:ReuseAt) {
        $p.CreationDate=[datetime]'2026-01-02T00:00:00Z'; $p.CommandLine='foreign-replacement'
    }
    return [pscustomobject]@{processId=$ProcessId;parentProcessId=$p.ParentProcessId;processName=$p.Name;
        creationDate=$p.CreationDate.ToUniversalTime().ToString('o');
        commandHash=(Get-AwxSha256Hex -Bytes ([Text.Encoding]::UTF8.GetBytes($p.CommandLine)))}
}
function Get-RagProcessRole { param([int]$ProcessId); return $script:Processes[$ProcessId].role }
function Get-AwxDescendantProcessRows { param($RootProcessId); return $script:Tree }
function Stop-Process { param([int]$Id,[switch]$Force,$ErrorAction)
    $script:Kills+=@($Id); $script:Dead[$Id]=$true
}
function cmd.exe { param([Parameter(ValueFromRemainingArguments=$true)]$NativeArgs)
    $script:TreeKills++; $global:LASTEXITCODE=0
}
function Get-Process { param([int]$Id,$ErrorAction)
    if ($script:Dead.ContainsKey($Id) -or -not $script:Processes.ContainsKey($Id)) {return $null}
    $p=[pscustomobject]@{Id=$Id}
    $p|Add-Member -MemberType ScriptMethod -Name CloseMainWindow -Value {$script:WindowCloses++; $script:WindowCloseIds+=@($this.Id); return $false}
    return $p
}
function Start-Sleep { param($Milliseconds,$Seconds) }
function Wait-AwxPortsReleased { param($Ports,$TimeoutSeconds)
    return @($script:Connections|Where-Object {-not $script:Dead.ContainsKey([int]$_.OwningProcess)}).Count -eq 0
}
function Write-RagStage { param($Stage,$Status,$Message) }
function New-Item { param($ItemType,$Path,[switch]$Force) }
function Write-AwxJsonAtomic { param($Path,$Data); $script:LastReport=$Data }
function Get-RagSpringCandidates { return @($script:Candidates|Where-Object {-not $script:Dead.ContainsKey([int]$_.processId)}) }
function Find-RagRuntimeManifest { param($ProcessId); return $script:Manifest }
function Test-AwxOwnedRuntimeIdentity { param($Manifest,$Root)
    return @{ok=$true;launcherPid=901;listenerPid=902;ports=@(18180)}
}
function Stop-AwxOwnedRuntime { param($Manifest,$Root,$TimeoutSeconds)
    Stop-Process -Id 901 -Force; Stop-Process -Id 902 -Force
    return @{ok=$true;stoppedProcessCount=2;skippedDescendantCount=1}
}
function Get-RagPortOwner { param($Port); return $null }
function Clear-StaleRagLauncher { $script:Reaps++; return @() }
function New-FixtureManifest {
    return @{runId='fixture-run';launcher=(Get-AwxProcessIdentity -ProcessId 901);listener=(Get-AwxProcessIdentity -ProcessId 902)}
}
function Add-FixtureRuntime {
    Add-FixtureProcess -Id 901 -Name 'cmd.exe' -Command ('cmd /c '+$script:RagRoot+'\gradlew.bat')
    Add-FixtureProcess -Id 902 -Command ('java -cp '+$script:RagRoot+'\build --awx.runtime.run-id=fixture-run --awx.runtime.role=dev meta-display')
    $script:Connections=@(@{LocalPort=18180;OwningProcess=902})
}

Case 'foreign non-Java target-port owner is preserved' {
    Reset-Fixture; Add-FixtureProcess -Id 801 -Name 'node.exe' -Command 'foreign-server'
    $script:Connections=@(@{LocalPort=18180;OwningProcess=801})
    $null=Stop-StopOrphanTargets -Ports @(18180) -RunId 'fixture-run' -PortOwnersOnly
    Assert-True ($script:Kills.Count -eq 0)
}
Case 'project Java for a different run is preserved' {
    Reset-Fixture; Add-FixtureProcess -Id 802 -Command ('java '+$script:RagRoot+'\build meta-display --server.port=19180 --awx.runtime.run-id=other-run')
    $null=Stop-StopOrphanTargets -Ports @() -RunId 'fixture-run'
    Assert-True ($script:Kills.Count -eq 0)
}
Case 'run marker without project ownership is preserved' {
    Reset-Fixture; Add-FixtureProcess -Id 803 -Command 'java C:\foreign\build --awx.runtime.run-id=fixture-run meta-display'
    $script:Connections=@(@{LocalPort=18180;OwningProcess=803})
    $null=Stop-StopOrphanTargets -Ports @(18180) -RunId 'fixture-run'
    Assert-True ($script:Kills.Count -eq 0)
}
Case 'proven run-owned orphan still stops' {
    Reset-Fixture; Add-FixtureRuntime
    $result=Stop-StopOrphanTargets -Ports @(18180) -RunId 'fixture-run'
    Assert-True ($script:Kills.Count -eq 1 -and $script:Kills[0] -eq 902 -and $result.stopped -eq 1)
}
Case 'orphan PID reuse before force is preserved' {
    Reset-Fixture; Add-FixtureRuntime; $script:ReuseId=902; $script:ReuseAt=2
    $null=Stop-StopOrphanTargets -Ports @(18180) -RunId 'fixture-run'
    Assert-True ($script:Kills.Count -eq 0)
}
Case 'fallback refuses reused manifest identities and never tree-kills' {
    Reset-Fixture; Add-FixtureRuntime; $manifest=New-FixtureManifest
    $script:Processes[901].CreationDate=[datetime]'2026-01-02T00:00:00Z'
    $script:Processes[901].CommandLine='foreign-replacement'
    $script:Processes[902].CreationDate=[datetime]'2026-01-02T00:00:00Z'
    $script:Processes[902].CommandLine='foreign-replacement'
    $script:Connections=@()
    $null=Stop-OwnedTreeFallback -Manifest $manifest -LauncherPid 901 -ListenerPid 902 -Ports @() -TimeoutSeconds 1
    Assert-True ($script:Kills.Count -eq 0 -and $script:TreeKills -eq 0)
}
Case 'fallback preserves normal verified roots and run-owned cleanup' {
    Reset-Fixture; Add-FixtureRuntime; $manifest=New-FixtureManifest
    Add-FixtureProcess -Id 903 -Name 'node.exe' -Command 'unrelated-child'
    $script:Tree=@((Get-AwxProcessIdentity -ProcessId 901),(Get-AwxProcessIdentity -ProcessId 902),(Get-AwxProcessIdentity -ProcessId 903))
    $result=Stop-OwnedTreeFallback -Manifest $manifest -LauncherPid 901 -ListenerPid 902 -Ports @(18180) -TimeoutSeconds 1
    Assert-True ($script:Kills.Count -eq 2 -and $script:Kills -contains 901 -and $script:Kills -contains 902)
    Assert-True (-not $script:Dead.ContainsKey(903) -and $script:TreeKills -eq 0 -and $result.portsFree)
}
Case 'foreign project watcher is preserved' {
    Reset-Fixture; Add-FixtureProcess -Id 701 -Name 'powershell.exe' -Command 'powershell -File C:\foreign\scripts\dev_reload_watch.ps1 -MetaDisplay'
    $result=Invoke-RagRuntimeStop
    Assert-True ($result -eq 0 -and $script:Kills.Count -eq 0 -and $script:WindowCloses -eq 0)
}
Case 'other surface project watcher is preserved' {
    Reset-Fixture; Add-FixtureProcess -Id 702 -Name 'powershell.exe' -Command ('powershell -File "'+$script:RagRoot+'\scripts\dev_reload_watch.ps1"')
    $result=Invoke-RagRuntimeStop
    Assert-True ($result -eq 0 -and $script:Kills.Count -eq 0 -and $script:WindowCloses -eq 0)
}
Case 'inline diagnostic mention is not a watcher stop target' {
    Reset-Fixture; Add-FixtureProcess -Id 703 -Name 'powershell.exe' -Command ('powershell -Command "Write-Output '+$script:RagRoot+'\scripts\dev_reload_watch.ps1" -MetaDisplay')
    $result=Invoke-RagRuntimeStop
    Assert-True ($result -eq 0 -and $script:Kills.Count -eq 0 -and $script:WindowCloses -eq 0)
}
Case 'actual project watcher still stops' {
    Reset-Fixture; Add-FixtureProcess -Id 704 -Name 'powershell.exe' -Command ('powershell -File "'+$script:RagRoot+'\scripts\dev_reload_watch.ps1" -MetaDisplay -Port 18180')
    $result=Invoke-RagRuntimeStop
    Assert-True ($result -eq 0 -and $script:Kills.Count -eq 1 -and $script:Kills[0] -eq 704)
}
Case 'DryRun with owned watcher does not request close or kill' {
    Reset-Fixture; $script:StopDryRun=$true
    Add-FixtureProcess -Id 704 -Name 'powershell.exe' -Command ('powershell -File "'+$script:RagRoot+'\scripts\dev_reload_watch.ps1" -MetaDisplay -Port 18180')
    $result=Invoke-RagRuntimeStop
    Assert-True ($result -eq 0 -and $script:Kills.Count -eq 0 -and $script:WindowCloses -eq 0 -and $script:Reaps -eq 0)
}
Case 'graceful runtime phase preserves an unrelated descendant window' {
    Reset-Fixture; Add-FixtureRuntime; $script:Manifest=New-FixtureManifest
    Add-FixtureProcess -Id 903 -Name 'node.exe' -Command 'unrelated-child'
    $script:Candidates=@(@{processId=902;port=18180;metaDisplay=$true;role='dev'})
    $script:Tree=@((Get-AwxProcessIdentity -ProcessId 901),(Get-AwxProcessIdentity -ProcessId 902),(Get-AwxProcessIdentity -ProcessId 903))
    $result=Invoke-RagRuntimeStop
    Assert-True ($result -eq 0 -and $script:WindowCloseIds -notcontains 903 -and -not $script:Dead.ContainsKey(903))
}
Case 'DryRun mutex contention never invokes stale launcher cleanup' {
    Reset-Fixture; $script:StopDryRun=$true
    $mutexName='Local\AWX-RAG-'+(Get-AwxCanonicalRootHash -Root $script:RagRoot).Substring(0,20)
    $ready=[Threading.ManualResetEventSlim]::new($false)
    $holder=[powershell]::Create()
    $null=$holder.AddScript('param($name,$ready) $m=[Threading.Mutex]::new($false,$name); try { $null=$m.WaitOne(); $ready.Set(); [Threading.Thread]::Sleep(35000) } finally { $m.ReleaseMutex(); $m.Dispose() }').AddArgument($mutexName).AddArgument($ready)
    $pending=$holder.BeginInvoke()
    try {
        Assert-True ($ready.Wait(5000))
        $result=Invoke-RagRuntimeStop
        Assert-True ($result -ne 0 -and $script:Reaps -eq 0 -and $script:Kills.Count -eq 0)
    } finally { $null=$holder.EndInvoke($pending); $holder.Dispose(); $ready.Dispose() }
}
Write-Output ("RESULT pass={0} fail={1}" -f $script:Pass,$script:Fail)
[IO.Directory]::Delete($script:FixtureRoot)
if ($script:Fail) {exit 1}
exit 0
