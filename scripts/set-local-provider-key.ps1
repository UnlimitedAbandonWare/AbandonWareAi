[CmdletBinding(DefaultParameterSetName = 'Write')]
param(
    [string]$Name,
    [Parameter(ParameterSetName = 'Check')][switch]$Check,
    [Parameter(ParameterSetName = 'Check')][switch]$InProcess,
    [Parameter(ParameterSetName = 'Write')][switch]$Replace,
    [Parameter(ParameterSetName = 'Write')][switch]$Open,
    [Parameter(ParameterSetName = 'Write', DontShow)][switch]$ConsoleChild
)

$ErrorActionPreference = 'Stop'

function Test-UserEnvironmentEntry([string]$VariableName) {
    $entry = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment')
    if ($null -eq $entry) { return $false }
    try {
        return $entry.GetValueNames() -contains $VariableName
    } finally {
        $entry.Dispose()
    }
}

$inputKey = $null
$plainKey = $null
try {
    $credentialSuffix = '(^|_)(API_KEY(_FREE|_SECONDARY)?|API_TOKEN|REST_KEY|CLIENT_SECRET|REST_TOKEN|VECTOR_(KEY|TOKEN)|ACCESS_TOKEN|AUTH_TOKEN|ANON_KEY|SERVICE_ROLE_KEY|ADMIN_TOKEN)$'
    if ($Name -cnotmatch '\A[A-Za-z][A-Za-z0-9_]{1,80}\z' -or $Name -notmatch $credentialSuffix) {
        Write-Output 'status=unsupported-name'
        exit 2
    }

    if ($PSCmdlet.ParameterSetName -eq 'Check') {
        $exists = if ($InProcess) { Test-Path -LiteralPath "Env:$Name" } else { Test-UserEnvironmentEntry $Name }
        if ($exists) { Write-Output 'status=present'; exit 0 }
        Write-Output 'status=absent'
        exit 1
    }
    $exists = Test-UserEnvironmentEntry $Name
    if ($exists -and -not $Replace) {
        Write-Output 'status=already-present'
        exit 3
    }
    if ($Replace -and -not $exists) {
        Write-Output 'status=absent'
        exit 1
    }
    if ($Open -and -not $ConsoleChild) {
        if (-not [Environment]::UserInteractive) {
            Write-Output 'status=interactive-console-required'
            exit 2
        }
        $consoleArgs = @('-NoProfile', '-File', ('"{0}"' -f $PSCommandPath), '-Name', $Name, '-ConsoleChild')
        if ($Replace) { $consoleArgs += '-Replace' }
        $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $child = Start-Process -FilePath $powershell -ArgumentList $consoleArgs -WindowStyle Normal -Wait -PassThru
        switch ($child.ExitCode) {
            20 {
                if ($Replace) { Write-Output 'status=replaced' }
                else { Write-Output 'status=registered' }
                exit 0
            }
            1 { Write-Output 'status=absent'; exit 1 }
            3 { Write-Output 'status=entry-conflict'; exit 3 }
            4 { Write-Output 'status=local-operation-failed'; exit 4 }
            default { Write-Output 'status=input-not-completed'; exit 2 }
        }
    }
    if ([Console]::IsInputRedirected -or $Host.Name -ne 'ConsoleHost') {
        Write-Output 'status=interactive-console-required'
        exit 2
    }

    $inputKey = Read-Host -Prompt "Enter $Name in this local console" -AsSecureString
    if ($null -eq $inputKey -or $inputKey.Length -eq 0) {
        Write-Output 'status=empty-input'
        exit 2
    }
    $plainKey = [System.Net.NetworkCredential]::new('', $inputKey).Password
    if ([string]::IsNullOrWhiteSpace($plainKey) -or $plainKey -match '[\x00-\x1F\x7F]') {
        Write-Output 'status=invalid-input'
        exit 2
    }
    $writeLock = [System.Threading.Mutex]::new($false, "Local\AWX.ProviderKey.$($Name.ToUpperInvariant())")
    $lockHeld = $false
    try {
        try { $lockHeld = $writeLock.WaitOne(0) }
        catch [System.Threading.AbandonedMutexException] { $lockHeld = $true }
        if (-not $lockHeld -or (Test-UserEnvironmentEntry $Name) -ne $exists) {
            Write-Output 'status=entry-changed-or-busy'
            exit 3
        }
        [Environment]::SetEnvironmentVariable($Name, $plainKey, 'User')
        if (-not (Test-UserEnvironmentEntry $Name)) {
            Write-Output 'status=write-unverified'
            exit 4
        }
    } finally {
        if ($lockHeld) { $writeLock.ReleaseMutex() }
        $writeLock.Dispose()
    }
    # Only this exit code proves the child reached the write and read-back.
    if ($ConsoleChild) { exit 20 }
    if ($Replace) { Write-Output 'status=replaced' }
    else { Write-Output 'status=registered' }
    exit 0
} catch {
    Write-Output 'status=local-operation-failed'
    exit 4
} finally {
    $plainKey = $null
    if ($null -ne $inputKey) { $inputKey.Dispose() }
}
