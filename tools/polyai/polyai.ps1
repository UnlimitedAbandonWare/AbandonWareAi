[CmdletBinding()]
param(
    [ValidateSet('setup', 'status', 'audio-status', 'register', 'auth', 'smoke', 'smoke-audio', 'text', 'wav', 'voice', 'draft')]
    [string]$Action = 'status',
    [switch]$Replace,
    [string]$Wav,
    [string]$Knowledge,
    [ValidateRange(5, 60)][int]$Seconds = 30,
    [switch]$Show,
    [switch]$Enable
)

$ErrorActionPreference = 'Stop'
$polyLocal = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'AbandonWareAi/PolyAI'
$polyStore = Join-Path $polyLocal 'POLYAI_API_KEY.dpapi'
$polyPython = Join-Path $polyLocal 'venv/Scripts/python.exe'
$polySecure = $null
$polyStart = $null
$polyTemp = $null
$polySecurityModule = Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1'
$polyKeyNames = @('POLYAI_API_KEY', 'POLY_API_KEY')
$polyInjectedKey = $null

function Require-UnlinkedPath([string]$FilePath) {
    $cursor = $FilePath
    while ($cursor) {
        if (Test-Path -LiteralPath $cursor) {
            $item = Get-Item -LiteralPath $cursor -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'linked-path' }
        }
        $cursor = [IO.Path]::GetDirectoryName($cursor)
    }
}

try {
    Require-UnlinkedPath $polyStore
    Require-UnlinkedPath $polyPython
    $polyPresent = [IO.File]::Exists($polyStore)
    $polyInherited = [ordered]@{
        POLYAI_API_KEY = [bool](Test-Path Env:POLYAI_API_KEY)
        POLY_API_KEY = [bool](Test-Path Env:POLY_API_KEY)
    }
    $polyHasInherited = $polyInherited.POLYAI_API_KEY -or $polyInherited.POLY_API_KEY
    switch ($Action) {
        'status' {
            [ordered]@{
                status='ok'
                activationRequired=$true
                stored=$polyPresent
                pythonReady=[IO.File]::Exists($polyPython)
                inheritedEnvironmentPresent=$polyHasInherited
                inheritedEnvironment=$polyInherited
            } | ConvertTo-Json -Compress
            exit 0
        }
        'setup' {
            $polyBootstrap = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
            & $polyBootstrap -E -s -B -m venv (Join-Path $polyLocal 'venv')
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            & $polyPython -E -s -B -m pip --isolated --disable-pip-version-check install --no-input --index-url https://pypi.org/simple -r (Join-Path $PSScriptRoot 'requirements.txt')
            exit $LASTEXITCODE
        }
        'register' {
            if ([Console]::IsInputRedirected -or $Host.Name -ne 'ConsoleHost') {
                Write-Output '{"status":"error","code":"interactive_console_required"}'
                exit 2
            }
            if ($polyPresent -ne $Replace.IsPresent) {
                Write-Output '{"status":"error","code":"verify_status_and_replace_flag"}'
                exit 2
            }
            Import-Module -Name $polySecurityModule
            $polySecure = Read-Host 'Enter the new POLYAI_API_KEY in this local console' -AsSecureString
            if ($null -eq $polySecure -or $polySecure.Length -eq 0) {
                Write-Output '{"status":"error","code":"empty_input"}'
                exit 2
            }
            $plain = [System.Net.NetworkCredential]::new('', $polySecure).Password
            if ($plain -cnotmatch '^[!-~]+\z') {
                Write-Output '{"status":"error","code":"invalid_input"}'
                exit 2
            }
            $plain = $null
            $null = [IO.Directory]::CreateDirectory($polyLocal)
            $polyTemp = Join-Path $polyLocal ([guid]::NewGuid().ToString('N') + '.tmp')
            [IO.File]::WriteAllText($polyTemp, (ConvertFrom-SecureString -SecureString $polySecure))
            if ($polyPresent) {
                [IO.File]::Replace($polyTemp, $polyStore, [NullString]::Value)
                Write-Output '{"status":"replaced"}'
            } else {
                [IO.File]::Move($polyTemp, $polyStore)
                Write-Output '{"status":"registered"}'
            }
            exit 0
        }
    }
    if ($Action -ne 'audio-status' -and -not $Enable) {
        Write-Output '{"status":"error","code":"polyai_disabled"}'
        exit 1
    }
    if (-not ($polyPresent -or $polyHasInherited) -and $Action -ne 'audio-status') {
        Write-Output '{"status":"error","code":"key_not_registered"}'
        exit 1
    }
    if (-not [IO.File]::Exists($polyPython)) {
        Write-Output '{"status":"error","code":"setup_required"}'
        exit 1
    }
    $program = Join-Path $PSScriptRoot 'realtime.py'
    $polyStart = [Diagnostics.ProcessStartInfo]::new($polyPython)
    $polyStart.UseShellExecute = $false
    $polyStart.Arguments = '-X utf8 -E -s -B "' + $program + '" ' + $Action + ' --seconds ' + $Seconds
    if ($Enable) { $polyStart.Arguments += ' --enable' }
    if ($Show) { $polyStart.Arguments += ' --show' }
    foreach ($file in @(@{Flag='--wav'; Path=$Wav}, @{Flag='--knowledge'; Path=$Knowledge})) {
        if ($file.Path) {
            $item = Get-Item -LiteralPath $file.Path
            if ($item.PSIsContainer) { throw 'not-a-file' }
            $polyStart.Arguments += ' ' + $file.Flag + ' "' + $item.FullName + '"'
        }
    }
    if ($Action -eq 'audio-status') {
        foreach ($polyName in $polyKeyNames) { $polyStart.EnvironmentVariables.Remove($polyName) }
    } elseif ($polyPresent) {
        Import-Module -Name $polySecurityModule
        $polySecure = ConvertTo-SecureString -String ([IO.File]::ReadAllText($polyStore))
        $polyInjectedKey = [System.Net.NetworkCredential]::new('', $polySecure).Password
        if ([string]::IsNullOrEmpty($polyInjectedKey)) { throw 'empty-stored-key' }
        foreach ($polyName in $polyKeyNames) { $polyStart.EnvironmentVariables[$polyName] = $polyInjectedKey }
        $polyInjectedKey = $null
    }
    $child = [Diagnostics.Process]::Start($polyStart)
    foreach ($polyName in $polyKeyNames) { $polyStart.EnvironmentVariables.Remove($polyName) }
    try {
        $child.WaitForExit()
        exit $child.ExitCode
    } finally {
        $child.Dispose()
    }
} catch {
    Write-Output '{"status":"error","code":"local_launcher_failed"}'
    exit 1
} finally {
    $plain = $null
    $polyInjectedKey = $null
    if ($null -ne $polyStart) {
        foreach ($polyName in $polyKeyNames) { $polyStart.EnvironmentVariables.Remove($polyName) }
    }
    if ($null -ne $polySecure) { $polySecure.Dispose() }
    if ($null -ne $polyTemp -and [IO.File]::Exists($polyTemp)) { [IO.File]::Delete($polyTemp) }
}
