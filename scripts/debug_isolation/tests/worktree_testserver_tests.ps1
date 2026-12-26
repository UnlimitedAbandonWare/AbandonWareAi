# worktree_testserver_tests.ps1 - pure unit tests for the debug_isolation helpers.
# No network, no git writes, no filesystem writes. Dot-sources the four scripts (their
# InvocationName guard skips main) and asserts pure functions only. Exit 0 = all green.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$here = Split-Path $PSScriptRoot -Parent
. (Join-Path $here 'New-AgentWorktree.ps1')
. (Join-Path $here 'Remove-AgentWorktree.ps1')
. (Join-Path $here 'Start-TestServer.ps1')
. (Join-Path $here 'Stop-TestServer.ps1')

$script:Pass = 0; $script:Fail = 0
function T([string]$Name, [bool]$Cond) {
    if ($Cond) { $script:Pass++; Write-Host "PASS $Name" }
    else { $script:Fail++; Write-Host "FAIL $Name" }
}
function Throws([scriptblock]$Sb) { try { & $Sb | Out-Null; return $false } catch { return $true } }
function ThrowsMatch([scriptblock]$Sb, [string]$Pattern) {
    try { & $Sb | Out-Null; return $false } catch { return ($_.Exception.Message -match $Pattern) }
}

# --- name sanitization ---
T 'name simple'        ((ConvertTo-DbgIsoName 'devin' 'agent') -eq 'devin')
T 'name normalize'     ((ConvertTo-DbgIsoName 'Devin Bot/2' 'agent') -eq 'devin-bot-2')
T 'name empty refuse'  (Throws { ConvertTo-DbgIsoName ' ' 'agent' })
T 'name long refuse'   (Throws { ConvertTo-DbgIsoName ('a' * 60) 'agent' })

# --- slot/port math ---
$p0 = Get-DbgIsoPorts 0
T 'slot0 server'       ($p0.server -eq 19100)
T 'slot0 mgmt'         ($p0.management -eq 19101)
T 'slot0 netty'        ($p0.netty -eq 19102)
$p79 = Get-DbgIsoPorts 79
T 'slot79 server'      ($p79.server -eq 19890)
T 'slot79 netty'       ($p79.netty -eq 19892)
T 'slot -1 refuse'     (Throws { Get-DbgIsoPorts -1 })
T 'slot 80 refuse'     (Throws { Get-DbgIsoPorts 80 })

# --- reserved port guard ---
T 'port 19100 ok'      (-not (Throws { Assert-DbgIsoPortsNotReserved @(19100,19101,19102) }))
T 'port 18180 refuse'  (ThrowsMatch { Assert-DbgIsoPortsNotReserved @(18180) } 'reserved')
T 'port 18190 refuse'  (ThrowsMatch { Assert-DbgIsoPortsNotReserved @(18190) } 'reserved')
T 'port 18199 refuse'  (ThrowsMatch { Assert-DbgIsoPortsNotReserved @(18199) } 'reserved')
T 'port 80 refuse'     (Throws { Assert-DbgIsoPortsNotReserved @(80) })

# --- readiness requires an owned listener on each requested port and real health ---
T 'healthy JSON' (Test-DbgIsoHealthy @{code=200;body='{"status":"UP"}'})
T '503 cannot be up' (-not (Test-DbgIsoHealthy @{code=503;body='{"status":"UP"}'}))
T 'DOWN cannot be up' (-not (Test-DbgIsoHealthy @{code=200;body='{"status":"DOWN"}'}))
T 'invalid JSON cannot be up' (-not (Test-DbgIsoHealthy @{code=200;body='{'}))
T 'all three owned' (Test-DbgIsoOwners @(81,81,81) @(81,82))
T 'missing port refused' (-not (Test-DbgIsoOwners @(81,81) @(81,82)))
T 'foreign port refused' (-not (Test-DbgIsoOwners @(81,81,99) @(81,82)))
T 'mixed JVM refused' (-not (Test-DbgIsoOwners @(81,81,82) @(81,82)))
T 'actuator bytes' (Test-DbgIsoHealthy @{code=200;body=[Text.Encoding]::UTF8.GetBytes('{"status":"UP"}')})
T 'unknown status refused' (-not (Test-DbgIsoHealthy @{code=200;body='{}'}))
$run = 'dbgiso-a-b-' + ('a' * 32)
$receipt = @{ worktree = 'C:\AbandonWare\worktrees\wt-a-b'; mode = 'bootRun'; runId = $run
    startedUtc = '2026-01-01T01:00:00.0000000Z'; ports = @{server=19100;management=19101;netty=19102} }
$jvm = @{ Name = 'java.exe'; CreationDate = [datetime]::Parse('2026-01-01T01:00:10Z'); ProcessId = 81
    CommandLine = "java com.example.lms.LmsApplication --awx.runtime.run-id=$run --server.port=19100" }
T 'bootRun exact launch' (Test-DbgIsoServerJvm $jvm $receipt)
$other = $jvm.Clone()
$other.CommandLine = $jvm.CommandLine.Replace($run, "$run-other")
T 'run id prefix refused' (-not (Test-DbgIsoServerJvm $other $receipt))
$other.CommandLine = "java -cp $($receipt.worktree)\build com.example.Other"
T 'unrelated gradle on same path refused' (-not (Test-DbgIsoServerJvm $other $receipt))
$other = $jvm.Clone()
$other.CreationDate = $jvm.CreationDate.AddMinutes(-1)
T 'earlier creation refused' (-not (Test-DbgIsoServerJvm $other $receipt))
$receipt.mode = 'classes'
$jvm.CommandLine = 'java @"' + $receipt.worktree + '\var\test-server\' + $run + '.args"'
T 'classes exact argfile' (Test-DbgIsoServerJvm $jvm $receipt)
$jvm.CommandLine += ' extra'
T 'classes extra args refused' (-not (Test-DbgIsoServerJvm $jvm $receipt))
T 'java argfile preserves Windows paths' ((ConvertTo-DbgIsoClasspathArg 'C:\test one\build;D:\work\res') -ceq '"C:/test one/build;D:/work/res"')
T 'empty classpath refused' (Throws { ConvertTo-DbgIsoClasspathArg '  ' })
T 'multiline classpath refused' (Throws { ConvertTo-DbgIsoClasspathArg "a`nb" })
T 'embedded quote refused' (Throws { ConvertTo-DbgIsoClasspathArg 'a"b' })

# --- worktree path guard ---
T 'wt path ok'         ((Assert-DbgIsoWorktreePath 'C:\AbandonWare\worktrees\wt-devin-t1') -eq 'C:\AbandonWare\worktrees\wt-devin-t1')
T 'wt non-wt refuse'   (ThrowsMatch { Assert-DbgIsoWorktreePath 'C:\AbandonWare\worktrees\evil' } 'name-refused')
T 'wt root refuse'     (Throws { Assert-DbgIsoWorktreePath 'C:\AbandonWare\worktrees' })
T 'wt outside refuse'  (ThrowsMatch { Assert-DbgIsoWorktreePath 'D:\other\wt-a' } 'outside-root')
T 'wt dotdot refuse'   (Throws { Assert-DbgIsoWorktreePath 'C:\AbandonWare\worktrees\wt-..\x' })
T 'wt path from names' ((Get-DbgIsoWorktreePath 'devin' 'dbgisoe2e') -eq 'C:\AbandonWare\worktrees\wt-devin-dbgisoe2e')

# --- lease entry shape ---
$e = New-DbgIsoLeaseEntry 3 'devin' 't1' 'C:\AbandonWare\worktrees\wt-devin-t1'
$json = $e | ConvertTo-Json -Depth 6 -Compress | ConvertFrom-Json
T 'lease slot'         ($json.slot -eq 3)
T 'lease serverPort'   ($json.serverPort -eq 19130)
T 'lease mgmtPort'     ($json.managementPort -eq 19131)
T 'lease nettyPort'    ($json.nettyPort -eq 19132)
T 'lease agent'        ($json.agent -eq 'devin')
$meta = @{ agent='devin'; task='t1'; portSlot=3; path=$json.worktree }
$otherLease = New-DbgIsoLeaseEntry 4 'other' 't1' 'C:\AbandonWare\worktrees\wt-other-t1'
T 'matching lease with disjoint worktree' ((Get-DbgIsoOwnedPorts $meta @($json,$otherLease) 'devin' 't1' $meta.path).server -eq 19130)
T 'metadata alone is insufficient' (Throws { Get-DbgIsoOwnedPorts $meta @() 'devin' 't1' $meta.path })
T 'wrong task refused' (Throws { Get-DbgIsoOwnedPorts $meta @($json) 'devin' 't2' $meta.path })
T 'duplicate slot refused' (Throws { Get-DbgIsoOwnedPorts $meta @($json,$json) 'devin' 't1' $meta.path })
$foreign = New-DbgIsoLeaseEntry 3 'other' 't1' $otherLease.worktree
T 'reallocated slot refused' (Throws { Get-DbgIsoOwnedPorts $meta @($foreign) 'devin' 't1' $meta.path })
$foreign = New-DbgIsoLeaseEntry 3 'devin' 't1' $meta.path
$foreign.nettyPort = 19142
T 'altered port refused' (Throws { Get-DbgIsoOwnedPorts $meta @($foreign) 'devin' 't1' $meta.path })
T 'lease leasedAt'     (-not [string]::IsNullOrWhiteSpace($json.leasedAt))

# --- free-slot picking (pure; SkipPortCheck keeps it network-free) ---
$leases = @((New-DbgIsoLeaseEntry 0 'a' 'x' 'C:\AbandonWare\worktrees\wt-a-x'),
            (New-DbgIsoLeaseEntry 2 'b' 'y' 'C:\AbandonWare\worktrees\wt-b-y'))
T 'slot skips leased'  ((Find-DbgIsoFreeSlot $leases -SkipPortCheck) -eq 1)
$full = @(0..79 | ForEach-Object { New-DbgIsoLeaseEntry $_ 'a' "t$_" 'C:\AbandonWare\worktrees\wt-a-x' })
T 'slot exhausted'     ((Find-DbgIsoFreeSlot $full -SkipPortCheck) -eq -1)

# --- snapshot skip rules ---
T 'skip data dir'      (Test-DbgIsoSnapshotSkip 'data/agent-handoff/x.md' 10)
T 'skip var dir'       (Test-DbgIsoSnapshotSkip 'var/debug-isolation/port-leases.json' 10)
T 'skip big file'      (Test-DbgIsoSnapshotSkip 'scripts/big.bin' (21MB))
T 'skip .env'          (Test-DbgIsoSnapshotSkip '.env.local' 10)
T 'skip secrets'       (Test-DbgIsoSnapshotSkip 'configs/api.secrets.json' 10)
T 'skip auth.json'     (Test-DbgIsoSnapshotSkip 'tools/auth.json' 10)
T 'keep source file'   (-not (Test-DbgIsoSnapshotSkip 'main/java/com/example/lms/New.java' 100))
T 'keep script file'   (-not (Test-DbgIsoSnapshotSkip 'scripts/debug_isolation/New-AgentWorktree.ps1' 100))

Write-Host ("RESULT {0} pass {1} fail" -f $script:Pass, $script:Fail)
if ($script:Fail -gt 0) { exit 1 }
exit 0
