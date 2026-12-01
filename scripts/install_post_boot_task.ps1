#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Apply,
    [ValidateNotNullOrEmpty()]
    [string]$TaskName = 'AWX-PostBootRecovery',
    [string]$Root = '',
    [string]$PythonwPath = '',
    [string]$User = '',
    [ValidateRange(5, 240)]
    [int]$ExecutionTimeLimitMinutes = 30
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:PostBootInstallerMutation = [ordered]@{
    task = $false
    backup = $false
    backupPath = ''
}

function Write-InstallerOutput([object]$Object) {
    [Console]::Out.WriteLine(($Object | ConvertTo-Json -Compress -Depth 12))
}

function Get-NormalizedPath([string]$Path) {
    $expanded = [Environment]::ExpandEnvironmentVariables($Path)
    return [IO.Path]::GetFullPath($expanded).TrimEnd('\', '/')
}

function Resolve-ProjectRoot([string]$RequestedRoot) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedRoot)) {
        return Get-NormalizedPath $RequestedRoot
    }
    $scriptDir = $PSScriptRoot
    if ([string]::IsNullOrWhiteSpace($scriptDir)) {
        $scriptDir = Split-Path -Parent ([IO.Path]::GetFullPath($MyInvocation.MyCommand.Path))
    }
    return Get-NormalizedPath (Split-Path -Parent $scriptDir)
}

function Resolve-PythonwPath([string]$RequestedPath) {
    $candidate = [string]$RequestedPath
    if ([string]::IsNullOrWhiteSpace($candidate)) {
        $candidate = [string][Environment]::GetEnvironmentVariable('AWX_POST_BOOT_PYTHONW', 'Process')
    }
    if (-not [string]::IsNullOrWhiteSpace($candidate)) {
        $expanded = [Environment]::ExpandEnvironmentVariables($candidate.Trim().Trim('"', "'"))
        if ([IO.Path]::IsPathRooted($expanded)) {
            if (-not (Test-Path -LiteralPath $expanded -PathType Leaf)) {
                throw "pythonw-not-found: $expanded"
            }
            return [IO.Path]::GetFullPath($expanded)
        }
        $requestedCommand = Get-Command $expanded -ErrorAction SilentlyContinue
        if ($null -ne $requestedCommand -and (Test-Path -LiteralPath $requestedCommand.Source -PathType Leaf)) {
            return [IO.Path]::GetFullPath($requestedCommand.Source)
        }
        throw "pythonw-not-found: $expanded"
    }

    $command = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($null -ne $command -and (Test-Path -LiteralPath $command.Source -PathType Leaf)) {
        return [IO.Path]::GetFullPath($command.Source)
    }
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($null -ne $pythonCommand) {
        $sibling = Join-Path (Split-Path -Parent $pythonCommand.Source) 'pythonw.exe'
        if (Test-Path -LiteralPath $sibling -PathType Leaf) {
            return [IO.Path]::GetFullPath($sibling)
        }
    }
    throw 'pythonw-not-found: install Python or pass -PythonwPath / AWX_POST_BOOT_PYTHONW'
}

function Resolve-TaskUser([string]$RequestedUser) {
    if (-not [string]::IsNullOrWhiteSpace($RequestedUser)) {
        $user = $RequestedUser
    } else {
        try {
            $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        } catch {
            $user = [string]$env:USERNAME
        }
    }
    if ([string]::IsNullOrWhiteSpace($user)) {
        throw 'task-user-unresolved'
    }
    if ($user.IndexOf('\') -lt 0) {
        $domain = [string]$env:USERDOMAIN
        if ([string]::IsNullOrWhiteSpace($domain)) { $domain = [string]$env:COMPUTERNAME }
        if (-not [string]::IsNullOrWhiteSpace($domain)) { $user = $domain + '\' + $user }
    }
    return $user
}

function Get-ObjectProperty([object]$Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function New-PostBootTaskPlan {
    param(
        [string]$Mode,
        [string]$Name,
        [string]$ProjectRoot,
        [string]$Pythonw,
        [string]$TaskUser,
        [int]$LimitMinutes
    )

    $recoverScript = Join-Path $ProjectRoot 'scripts\post_boot_recover.py'
    $recoverScriptRelative = 'scripts/post_boot_recover.py'
    $actionArguments = '-B "{0}"' -f $recoverScriptRelative
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $TaskUser
    $settings = New-ScheduledTaskSettingsSet -Hidden `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes $LimitMinutes)

    $existing = Get-ScheduledTask -TaskPath '\' -TaskName $Name -ErrorAction SilentlyContinue
    return [ordered]@{
        status = $(if ($Mode -eq 'Apply') { 'APPLY_PENDING' } else { 'DRY_RUN' })
        mode = $Mode
        taskName = $Name
        mutated = $false
        recoverScript = $recoverScript
        recoverScriptPresent = (Test-Path -LiteralPath $recoverScript -PathType Leaf)
        existingTaskPresent = ($null -ne $existing)
        action = [ordered]@{
            execute = $Pythonw
            arguments = $actionArguments
            workingDirectory = $ProjectRoot
            usesPythonwNoConsole = ([IO.Path]::GetFileName($Pythonw).Equals('pythonw.exe', [System.StringComparison]::OrdinalIgnoreCase))
        }
        trigger = [ordered]@{
            type = 'AtLogOn'
            user = $TaskUser
            startWhenAvailable = [bool]$settings.StartWhenAvailable
        }
        settings = [ordered]@{
            multipleInstances = [string]$settings.MultipleInstances
            hidden = [bool]$settings.Hidden
            allowStartIfOnBatteries = (-not [bool]$settings.DisallowStartIfOnBatteries)
            dontStopIfGoingOnBatteries = (-not [bool]$settings.StopIfGoingOnBatteries)
            startWhenAvailable = [bool]$settings.StartWhenAvailable
            executionTimeLimit = [string]$settings.ExecutionTimeLimit
            executionTimeLimitMinutes = $LimitMinutes
            runLevel = 'Limited'
        }
        taskDefinition = [ordered]@{
            triggerObject = [string]$trigger.CimClass.CimClassName
            settingsObject = [string]$settings.CimClass.CimClassName
        }
    }
}

function Save-ExistingTaskBackup([string]$Name, [string]$ProjectRoot) {
    $existing = Get-ScheduledTask -TaskPath '\' -TaskName $Name -ErrorAction SilentlyContinue
    if ($null -eq $existing) { return '' }
    $backupDir = Join-Path $ProjectRoot 'var\post-boot-recovery\installer-backups'
    [void][IO.Directory]::CreateDirectory($backupDir)
    $safeName = ($Name -replace '[^A-Za-z0-9_.-]', '_')
    $backupPath = Join-Path $backupDir ("{0}-{1}.xml" -f $safeName, (Get-Date -Format 'yyyyMMdd-HHmmss'))
    if (Test-Path -LiteralPath $backupPath) {
        $backupPath = Join-Path $backupDir ("{0}-{1}-{2}.xml" -f $safeName, (Get-Date -Format 'yyyyMMdd-HHmmss'), [guid]::NewGuid().ToString('N').Substring(0, 8))
    }
    $xml = Export-ScheduledTask -TaskPath '\' -TaskName $Name -ErrorAction Stop
    [IO.File]::WriteAllText($backupPath, [string]$xml, [System.Text.Encoding]::Unicode)
    $script:PostBootInstallerMutation.backup = $true
    $script:PostBootInstallerMutation.backupPath = $backupPath
    return $backupPath
}

function Test-RegisteredTaskReadback([object]$Task, [object]$Plan) {
    $errors = @()
    if ($null -eq $Task) { return @('task-missing-after-register') }
    $action = @($Task.Actions)[0]
    if ($null -eq $action) {
        $errors += 'action-missing'
    } else {
        if (-not ([string]$action.Execute).Equals([string]$Plan.action.execute, [System.StringComparison]::OrdinalIgnoreCase)) {
            $errors += 'action-execute-mismatch'
        }
        if ([string]$action.Arguments -ne [string]$Plan.action.arguments) {
            $errors += 'action-arguments-mismatch'
        }
        if (-not ([string]$action.WorkingDirectory).Equals([string]$Plan.action.workingDirectory, [System.StringComparison]::OrdinalIgnoreCase)) {
            $errors += 'action-working-directory-mismatch'
        }
    }
    $settings = $Task.Settings
    if ([string]$settings.MultipleInstances -ne 'IgnoreNew') { $errors += 'multiple-instances-not-IgnoreNew' }
    if (-not [bool]$settings.Hidden) { $errors += 'hidden-not-true' }
    if ([bool]$settings.DisallowStartIfOnBatteries) { $errors += 'allow-start-if-on-batteries-not-true' }
    if ([bool]$settings.StopIfGoingOnBatteries) { $errors += 'dont-stop-if-going-on-batteries-not-true' }
    if (-not [bool]$settings.StartWhenAvailable) { $errors += 'start-when-available-not-true' }
    return $errors
}

function Invoke-PostBootInstaller {
    if ($DryRun -and $Apply) { throw 'mode-conflict: choose only one of -DryRun or -Apply' }
    if ($TaskName.IndexOf('\') -ge 0 -or $TaskName.IndexOf('/') -ge 0) {
        throw 'task-name-path-separator-refused'
    }
    $mode = if ($Apply) { 'Apply' } else { 'DryRun' }
    $rootPath = Resolve-ProjectRoot $Root
    if (-not (Test-Path -LiteralPath $rootPath -PathType Container)) {
        throw "project-root-missing: $rootPath"
    }
    $pythonw = Resolve-PythonwPath $PythonwPath
    $taskUser = Resolve-TaskUser $User
    $plan = New-PostBootTaskPlan -Mode $mode -Name $TaskName -ProjectRoot $rootPath -Pythonw $pythonw -TaskUser $taskUser -LimitMinutes $ExecutionTimeLimitMinutes

    if ($mode -eq 'DryRun') {
        Write-InstallerOutput $plan
        return 0
    }

    if (-not $plan.recoverScriptPresent) {
        throw "recover-script-missing: $($plan.recoverScript); install only after scripts/post_boot_recover.py exists"
    }

    $backupPath = Save-ExistingTaskBackup -Name $TaskName -ProjectRoot $rootPath
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument ([string]$plan.action.arguments) -WorkingDirectory $rootPath
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $taskUser
    $settings = New-ScheduledTaskSettingsSet -Hidden `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes $ExecutionTimeLimitMinutes)
    $principal = New-ScheduledTaskPrincipal -UserId $taskUser -LogonType Interactive -RunLevel Limited

    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($trigger) -Settings $settings -Principal $principal `
        -Description 'demo-1 unified hidden post-boot recovery orchestrator (pythonw.exe -B scripts/post_boot_recover.py)' -Force | Out-Null
    $script:PostBootInstallerMutation.task = $true

    $check = Get-ScheduledTask -TaskPath '\' -TaskName $TaskName -ErrorAction Stop
    $readbackErrors = @(Test-RegisteredTaskReadback -Task $check -Plan $plan)
    if ($readbackErrors.Count -gt 0) {
        throw ('register-readback-failed: ' + ($readbackErrors -join ', '))
    }

    $plan.status = 'APPLY_OK'
    $plan.mutated = $true
    $plan.backupPath = $backupPath
    $plan.readback = [ordered]@{
        state = [string]$check.State
        runLevel = [string]$check.Principal.RunLevel
        multipleInstances = [string]$check.Settings.MultipleInstances
        hidden = [bool]$check.Settings.Hidden
        allowStartIfOnBatteries = (-not [bool]$check.Settings.DisallowStartIfOnBatteries)
        dontStopIfGoingOnBatteries = (-not [bool]$check.Settings.StopIfGoingOnBatteries)
    }
    Write-InstallerOutput $plan
    return 0
}

try {
    exit (Invoke-PostBootInstaller)
} catch {
    Write-InstallerOutput ([ordered]@{
        status = 'ERROR'
        mutated = [bool]($script:PostBootInstallerMutation.task -or $script:PostBootInstallerMutation.backup)
        taskMutated = [bool]$script:PostBootInstallerMutation.task
        backupMutated = [bool]$script:PostBootInstallerMutation.backup
        backupPath = [string]$script:PostBootInstallerMutation.backupPath
        error = $_.Exception.Message
    })
    exit 1
}
