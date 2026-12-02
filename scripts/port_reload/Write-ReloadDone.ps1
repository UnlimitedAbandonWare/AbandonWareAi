# Write-ReloadDone.ps1 - prl-10 lane (PORT-AWARE-RELOAD-CONTRACT D10)
# Agent-facing "done" signal for the port-aware reload routine.
# Atomically creates var\port-reload\pending\<yyyyMMdd-HHmmss>-<owner>.json :
#   {"schema":"awx.port-reload-request.v1","owner","paths":[],"at":"ISO KST","note"}
# The orchestrator (scripts\port_aware_reload.ps1 -FromPending / Port-Aware-Reload.bat)
# merges these files via Get-DebouncedBatch (ReloadLock.ps1).
# -Paths accepts repo-relative or absolute entries; entries need not exist on
# disk (deleted paths are recorded as well). Owner: [A-Za-z0-9_.-]{1,40}.
# Exit: 0 written | 2 invalid-args | 3 io-fail. PowerShell 5.1.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateNotNullOrEmpty()]
    [string]$Owner,
    [Parameter(Mandatory=$true)]
    [ValidateNotNullOrEmpty()]
    [string[]]$Paths,
    [string]$Note = '',
    # Optional override for tests; default = <repo>\var\port-reload\pending.
    [string]$PendingDir = ''
)

$ErrorActionPreference = 'Stop'

if ($Owner -notmatch '^[A-Za-z0-9_.-]{1,40}$') {
    Write-Host "ERROR invalid -Owner '$Owner' (allowed [A-Za-z0-9_.-]{1,40})"
    exit 2
}

# powershell.exe -File binds -Paths 'a','b' as one string "a,b" (comma list
# syntax is not evaluated on the command line) -> split comma-joined elements
# so both in-session arrays and CLI comma lists work. Repo paths never contain
# commas in this project.
$Paths = @($Paths | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
if ($Paths.Count -eq 0) { Write-Host "ERROR -Paths resolved empty"; exit 2 }

$script:RepoRoot = [IO.Path]::GetFullPath((Join-Path (Split-Path $PSScriptRoot -Parent) '..'))
if ([string]::IsNullOrWhiteSpace($PendingDir)) {
    $PendingDir = Join-Path $script:RepoRoot 'var\port-reload\pending'
}

function Get-PrlKstNow {
    try {
        return [TimeZoneInfo]::ConvertTimeFromUtc([DateTime]::UtcNow, [TimeZoneInfo]::FindSystemTimeZoneById('Korea Standard Time'))
    } catch {
        return [DateTime]::UtcNow.AddHours(9)
    }
}

# ConvertTo-Json unwraps single-element arrays on PS5.1, so encode each scalar
# separately and keep "paths" a JSON array even for one element.
$pathsJson = ($Paths | ForEach-Object { ($_ | ConvertTo-Json -Compress) }) -join ','
$kst = Get-PrlKstNow
$json = '{{"schema":"awx.port-reload-request.v1","owner":{0},"paths":[{1}],"at":{2},"note":{3}}}' -f `
    ($Owner | ConvertTo-Json -Compress), $pathsJson, `
    (($kst.ToString('yyyy-MM-ddTHH:mm:ss') + '+09:00') | ConvertTo-Json -Compress), `
    ($Note | ConvertTo-Json -Compress)

try {
    if (-not (Test-Path -LiteralPath $PendingDir)) {
        New-Item -ItemType Directory -Force -Path $PendingDir | Out-Null
    }
    $written = $null
    for ($try = 0; $try -lt 5 -and $null -eq $written; $try++) {
        $k = Get-PrlKstNow
        $target = Join-Path $PendingDir ($k.ToString('yyyyMMdd-HHmmss') + '-' + $Owner + '.json')
        $fs = $null
        try {
            # FileMode.CreateNew = atomic create-or-fail; no partial file is ever
            # visible to the pending-dir consumer.
            $fs = New-Object System.IO.FileStream($target, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
            $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
            $fs.Write($bytes, 0, $bytes.Length)
            $fs.Flush()
            $written = $target
        } catch [System.IO.IOException] {
            # Same-second + same-owner collision: re-timestamp and retry.
            Start-Sleep -Milliseconds 1100
        } finally {
            if ($null -ne $fs) { $fs.Dispose() }
        }
    }
    if ($null -eq $written) { throw "pending file could not be created after 5 tries in $PendingDir" }
    Write-Host "done-signal written: $written"
    exit 0
} catch {
    Write-Host "ERROR write-failed: $($_.Exception.Message)"
    exit 3
}
