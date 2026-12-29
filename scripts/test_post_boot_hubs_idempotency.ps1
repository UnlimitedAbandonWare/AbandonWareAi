#Requires -Version 5.1
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Assert-Check([bool]$Condition, [string]$Label) {
    if (-not $Condition) { throw "FAIL $Label" }
    Write-Host "PASS $Label"
}

function Invoke-TestLauncher([string]$Name, [hashtable]$Parameters) {
    $lines = @(& (Join-Path $PSScriptRoot $Name) @Parameters)
    $code = $LASTEXITCODE
    if ($lines.Count -ne 1) { throw "expected one JSON receipt from $Name" }
    return @{ code = $code; result = ($lines[0] | ConvertFrom-Json) }
}

function Get-CimInstance {
    [CmdletBinding()]
    param([string]$ClassName, [string]$Filter)
    if ($ClassName -eq 'Win32_OperatingSystem') { return [pscustomobject]@{ LastBootUpTime = [datetime]'2026-01-01' } }
    if ($ClassName -ne 'Win32_Process') { throw 'unexpected CIM target' }
    return $global:W17PostBootMock.processes
}

function Get-NetTCPConnection {
    [CmdletBinding()]
    param([string]$State)
    if ($State -ne 'Listen') { throw 'unexpected TCP state' }
    return $global:W17PostBootMock.listeners
}

function Invoke-WebRequest {
    [CmdletBinding()]
    param([uri]$Uri, [switch]$UseBasicParsing, [int]$TimeoutSec)
    if ($Uri.Port -ne 18790 -or $Uri.AbsolutePath -ne '/health') { throw 'unexpected health endpoint' }
    return [pscustomobject]@{ StatusCode = $global:W17PostBootMock.health }
}

function Get-ScheduledTask {
    [CmdletBinding()]
    param([string]$TaskPath, [string]$TaskName)
    if ($TaskName -eq 'MemHub*' -and $TaskPath -eq '\') {
        if ($global:W17PostBootMock.owner -eq 'unavailable') { throw 'scheduler probe failed' }
        return [pscustomobject]@{ TaskName = 'MemHub'; State = $global:W17PostBootMock.owner; Actions = @([pscustomobject]@{ Arguments = $global:W17PostBootMock.ownerArgs }) }
    }
    if ($TaskName -ne 'OpenClaw Gateway' -or $TaskPath -ne '\') { throw 'unexpected scheduled task' }
    return [pscustomobject]@{ State = 'Running'; Settings = [pscustomobject]@{ Enabled = $true } }
}

function Export-ScheduledTask {
    [CmdletBinding()]
    param([string]$TaskPath, [string]$TaskName)
    return '<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><Settings><Hidden>true</Hidden><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy></Settings></Task>'
}

function Start-ScheduledTask { throw 'unexpected scheduler mutation' }

function Start-Process {
    [CmdletBinding()]
    param([string]$FilePath, [string]$ArgumentList, [string]$WorkingDirectory, [string]$WindowStyle, [switch]$PassThru)
    if (-not $global:W17PostBootMock.allowStart) { throw 'unexpected process start' }
    $global:W17PostBootMock.startCount++
    $global:W17PostBootMock.lastStart = @{ directory = $WorkingDirectory; windowStyle = $WindowStyle }
    return [pscustomobject]@{ Id = 8375 }
}

function Assert-HubContention([string]$MutexName, [hashtable]$Parameters) {
    $entered = [System.Threading.ManualResetEvent]::new($false)
    $leave = [System.Threading.ManualResetEvent]::new($false)
    $worker = [powershell]::Create()
    $invocation = $null
    try {
        $null = $worker.AddScript({
            param($Name, $Entered, $Leave)
            $mutex = [System.Threading.Mutex]::new($false, $Name)
            $null = $mutex.WaitOne()
            try { $null = $Entered.Set(); $null = $Leave.WaitOne(15000) } finally { $mutex.ReleaseMutex(); $mutex.Dispose() }
        }).AddArgument($MutexName).AddArgument($entered).AddArgument($leave)
        $invocation = $worker.BeginInvoke()
        if (-not $entered.WaitOne(5000)) { throw 'test mutex was not acquired' }
        $check = Invoke-TestLauncher 'post_boot_hubs_ctl.ps1' $Parameters
        Assert-Check ($check.code -eq 0 -and $check.result.reasonCode -eq 'ALREADY_RUNNING' -and -not $check.result.mutated -and $check.result.startedCount -eq 0 -and $check.result.results[0].action -eq 'attach-launch-active') 'overlapping hub trigger exits 0 before probing or starting'
    } finally {
        $null = $leave.Set()
        if ($null -ne $invocation) { $null = $worker.EndInvoke($invocation) }
        $worker.Dispose()
        $entered.Dispose()
        $leave.Dispose()
    }
}

Assert-Check ($PSVersionTable.PSEdition -eq 'Desktop' -and $PSVersionTable.PSVersion.Major -eq 5 -and $PSVersionTable.PSVersion.Minor -eq 1) 'Windows PowerShell 5.1 host'
foreach ($name in @('post_boot_hubs_ctl.ps1', 'post_boot_hermes_launch.ps1', 'post_boot_helpers.ps1', 'test_post_boot_hubs_idempotency.ps1')) {
    $tokens = $null
    $parseErrors = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot $name), [ref]$tokens, [ref]$parseErrors)
    Assert-Check ($parseErrors.Count -eq 0) "AST $name"
}

$temp = Join-Path ([IO.Path]::GetTempPath()) ('post-boot-w17-' + [guid]::NewGuid().ToString('N'))
$null = [IO.Directory]::CreateDirectory($temp)
$hubName = 'W17-Test-MemHub-' + [guid]::NewGuid().ToString('N')
$global:W17PostBootMock = @{ allowStart = $false; startCount = 0 }
try {
    $root = Split-Path -Parent $PSScriptRoot
    $hubConfig = Get-Content -LiteralPath (Join-Path $root 'configs/post-boot.d/hubs.json') -Raw | ConvertFrom-Json
    $hubConfig.hubs = @($hubConfig.hubs | Where-Object { $_.name -eq 'MemHub' })
    $hub = $hubConfig.hubs[0]
    $hub.name = $hubName
    $hub.launcher.workingDirectory = $temp
    $hub.launcher.processMatchAny = @('w17-supervisor.ps1')
    $hubConfig.owner.restartGuardScript = Join-Path $temp 'absent-guard.py'
    $hubConfigPath = Join-Path $temp 'hubs.json'
    $hubConfig | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $hubConfigPath -Encoding UTF8
    $stateRoot = Join-Path $temp 'state'
    $hubArgs = @{ Only = $hub.name; ConfigPath = $hubConfigPath; StateRoot = $stateRoot; Headless = $true }
    $global:W17PostBootMock.health = 200
    $global:W17PostBootMock.listeners = @([pscustomobject]@{ LocalPort = 18790; OwningProcess = 8371 })
    $global:W17PostBootMock.processes = @([pscustomobject]@{ ProcessId = 8371; CommandLine = 'powershell.exe -File C:\fixture\w17-supervisor.ps1' })

    $dryArgs = $hubArgs.Clone()
    $dryArgs.DryRun = $true
    $dryArgs.MockSchedulerPath = Join-Path $temp 'mock-scheduler.json'
    $check = Invoke-TestLauncher 'post_boot_hubs_ctl.ps1' $dryArgs
    Assert-Check ($check.code -eq 0 -and $check.result.status -eq 'DRY_RUN' -and $check.result.headless -and $check.result.hubs[0].launcherWorkingDirectory -eq $temp -and -not (Test-Path -LiteralPath $stateRoot)) 'hub headless dry run reports explicit directory without writing state'

    $hubArgs.Ensure = $true
    $check = Invoke-TestLauncher 'post_boot_hubs_ctl.ps1' $hubArgs
    if ($check.code -ne 0 -or $check.result.reasonCode -ne 'ALREADY_RUNNING') { Write-Host ($check.result | ConvertTo-Json -Compress -Depth 8) }
    Assert-Check ($check.code -eq 0 -and $check.result.reasonCode -eq 'ALREADY_RUNNING' -and $check.result.results[0].action -eq 'attach-healthy') 'healthy HTTP listener and matching PID are reused'
    $global:W17PostBootMock.health = 503
    $check = Invoke-TestLauncher 'post_boot_hubs_ctl.ps1' $hubArgs
    Assert-Check ($check.code -eq 0 -and $check.result.results[0].action -eq 'attach-starting') 'verified listener returning 503 is reused during startup'
    $global:W17PostBootMock.health = 200
    $global:W17PostBootMock.listeners[0].OwningProcess = 8372
    $check = Invoke-TestLauncher 'post_boot_hubs_ctl.ps1' $hubArgs
    Assert-Check ($check.result.results[0].detail -eq 'listener-owner-unverified' -and $check.result.startedCount -eq 0) 'foreign listener stays untouched even when it returns 200'
    Assert-HubContention ('Global\PostBootHubLaunch_' + $hub.name) $hubArgs
    $global:W17PostBootMock.health = 503
    $global:W17PostBootMock.listeners = @()
    $global:W17PostBootMock.processes = @()
    $global:W17PostBootMock.ownerArgs = $hub.launcher.arguments
    foreach ($owner in 'Queued', 'Running', 'unavailable') {
        $global:W17PostBootMock.owner = $owner
        $check = Invoke-TestLauncher 'post_boot_hubs_ctl.ps1' $hubArgs
        $expected = if ($owner -eq 'unavailable') { 'restart-hold' } else { 'attach-starting' }
        Assert-Check ($check.result.startedCount -eq 0 -and $check.result.results[0].action -eq $expected) "legacy task $owner with no listener never spawns a competing supervisor"
    }
    $global:W17PostBootMock.owner = 'Ready'
    $global:W17PostBootMock.allowStart = $true
    $check = Invoke-TestLauncher 'post_boot_hubs_ctl.ps1' $hubArgs
    Assert-Check ($check.code -eq 0 -and $check.result.startedCount -eq 1 -and $global:W17PostBootMock.lastStart.directory -eq $temp -and $global:W17PostBootMock.lastStart.windowStyle -eq 'Hidden') 'cold hub launch passes explicit working directory and hidden window style'
    $global:W17PostBootMock.allowStart = $false
    $global:W17PostBootMock.startCount = 0

    $check = Invoke-TestLauncher 'post_boot_hubs_ctl.ps1' @{ Ensure = $true; Headless = $true; Only = 'OpenClaw Gateway' }
    Assert-Check ($check.code -eq 0 -and $check.result.status -eq 'ALREADY_RUNNING' -and -not $check.result.mutated) 'running OpenClaw scheduler owner is reused'

    $pidFile = Join-Path $temp 'gateway.pid'
    '{"pid":8373}' | Set-Content -LiteralPath $pidFile -Encoding ASCII
    # An invented CIM PID cannot hold the profile lock. Use the existing isolated
    # gateway fixture, including the PID, cwd, lock and exact-one-start checks.
    $fixture = Join-Path $PSScriptRoot 'tests\test_post_boot_06_hermes.py'
    $probe = @'
import runpy, sys
Gateway = runpy.run_path(sys.argv[1])['TestPostBoot06Hermes']
class ReuseProbe(Gateway):
    observed = False
    def run_launcher(self, args, env_extra=None):
        if self.observed:
            dry = super().run_launcher([*args, '-DryRun'], env_extra=env_extra)
            self.assertEqual(dry.returncode, 0)
            plan = self.output_json(dry)
            self.assertEqual(plan['status'], 'DRY_RUN')
            self.assertTrue(plan['wouldReuse'])
            self.assertEqual(plan['workingDirectory'], str(args[args.index('-WorkingDirectory') + 1]))
        self.observed = True
        return super().run_launcher(args, env_extra=env_extra)
case = ReuseProbe('test_live_matching_gateway_pid_is_reused_without_duplicate_spawn')
case.debug()
if not case.observed:
    raise AssertionError('fixture did not run')
'@
    $probe | & python.exe -B - $fixture
    Assert-Check ($LASTEXITCODE -eq 0) 'Hermes headless dry run checks the working directory and reuses the locked PID without a second spawn'

    $helperConfigPath = Join-Path $temp 'helpers.json'
    $helperConfig = @{ schema = 'post-boot-startup-dropin/v1'; services = @(@{
        id = 'w17-mouse-nudge'; name = 'Fixture helper'; tier = 'tier4_on_task'; enabled = $true; conditions = @{ windowless = $true }
        helper = @{ kind = 'pythonw-process'; singleInstance = $true; executable = 'powershell.exe'; script = $pidFile; workingDirectory = $temp }
    }) }
    $helperConfig | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $helperConfigPath -Encoding UTF8
    $helperArgs = @{ Headless = $true; ConfigPath = $helperConfigPath; StartupFolder = $temp; DryRun = $true }
    $global:W17PostBootMock.processes = @([pscustomobject]@{ ProcessId = 8374; CommandLine = ('powershell.exe "' + $pidFile + '.unrelated"') })
    $check = Invoke-TestLauncher 'post_boot_helpers.ps1' $helperArgs
    Assert-Check ($check.code -eq 0 -and $check.result.status -eq 'DRY_RUN' -and $check.result.helpers[0].wouldLaunch -and $global:W17PostBootMock.startCount -eq 0) 'helper dry run rejects a near-match command line and never launches'
    $helperArgs.Remove('DryRun')
    $helperArgs.Run = $true
    $global:W17PostBootMock.allowStart = $true
    $check = Invoke-TestLauncher 'post_boot_helpers.ps1' $helperArgs
    Assert-Check ($check.code -eq 0 -and $check.result.startedCount -eq 1 -and $global:W17PostBootMock.lastStart.directory -eq $temp -and $global:W17PostBootMock.lastStart.windowStyle -eq 'Hidden') 'helper launch passes explicit working directory and hidden window style'
    $global:W17PostBootMock.allowStart = $false
    $global:W17PostBootMock.processes[0].CommandLine = 'powershell.exe "' + $pidFile + '"'
    $check = Invoke-TestLauncher 'post_boot_helpers.ps1' $helperArgs
    Assert-Check ($check.code -eq 0 -and $check.result.reasonCode -eq 'ALREADY_RUNNING' -and $check.result.startedCount -eq 0 -and $global:W17PostBootMock.startCount -eq 1) 'repeat helper trigger exits 0 without a second start'
} finally {
    Remove-Variable -Scope Global -Name W17PostBootMock
    foreach ($fixture in @('hubs.json', 'helpers.json', 'gateway.pid', ('state\' + $hubName + '.state.json'))) {
        $fixturePath = Join-Path $temp $fixture
        if ([IO.File]::Exists($fixturePath)) { [IO.File]::Delete($fixturePath) }
    }
    if ([IO.Directory]::Exists((Join-Path $temp 'state'))) { [IO.Directory]::Delete((Join-Path $temp 'state')) }
    [IO.Directory]::Delete($temp)
}
