# Stage-InstanceJar.ps1 - build (or take existing) boot jar and stage it per instance.
# Each instance runs run\<instance>\<buildId>.jar - never the shared build classes dir.
# PowerShell 5.1. Never prints secret values; env files are never read here.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Instance,
    [switch]$SkipBuild,
    [string]$SourceJar = '',
    [int]$Keep = 3,
    [string]$GradleProjectCacheDir = ''
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$hostId = "jar-$Instance"
$runDir = Join-Path $root "run\$Instance"
$oldDir = Join-Path $runDir '_old'
$workDir = Join-Path $runDir 'work'
$utf8 = [Text.UTF8Encoding]::new($false)

function Write-DIJsonFile([string]$Path, $Obj) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($Path, ($Obj | ConvertTo-Json -Depth 8), $utf8)
}
function Read-JarProperty([string]$JarPath, [string]$EntryName, [string]$Key) {
    # Reads one key out of a properties file inside the jar without extracting it.
    Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
    $zip = $null
    try {
        $zip = [IO.Compression.ZipFile]::OpenRead($JarPath)
        $entry = $zip.Entries | Where-Object { $_.FullName -eq $EntryName } | Select-Object -First 1
        if ($null -eq $entry) { return $null }
        $sr = New-Object IO.StreamReader($entry.Open())
        try {
            while (-not $sr.EndOfStream) {
                $line = $sr.ReadLine()
                if ($line -match ('^' + [regex]::Escape($Key) + '=(.*)$')) { return $Matches[1].Trim() }
            }
        } finally { $sr.Dispose() }
    } catch { return $null } finally {
        if ($null -ne $zip) { try { $zip.Dispose() } catch { } }
    }
    return $null
}
function Get-DIGitInfo {
    $info = [ordered]@{ commit=''; dirty=$false }
    try {
        # No early pipeline kill: Select-Object -First 1 can poison $LASTEXITCODE for
        # native commands, which would silently degrade the buildId to 'nogit'.
        $c = @(& git -C $root rev-parse --short HEAD 2>$null)
        if ($LASTEXITCODE -eq 0 -and $c.Count -gt 0) { $info.commit = ([string]$c[0]).Trim() }
        $porc = @(& git -C $root status --porcelain 2>$null)
        if ($porc.Count -gt 0) { $info.dirty = $true }
    } catch { }
    return $info
}

$out = [ordered]@{ ok=$false; instance=$Instance; buildId=$null; stagedJar=$null; sha256=$null; reason='' }
try {
    # --- 1) obtain the boot jar ---
    if ($SkipBuild) {
        if ($SourceJar) {
            if (-not (Test-Path -LiteralPath $SourceJar -PathType Leaf)) { throw "source-jar-missing:$SourceJar" }
            $bootJar = (Get-Item -LiteralPath $SourceJar).FullName
        } else {
            $cand = Get-ChildItem -Path (Join-Path $root "build\$hostId\libs") -Filter '*.jar' -ErrorAction SilentlyContinue |
                   Where-Object { $_.Name -notmatch '-plain\.jar$' } | Sort-Object Length -Descending | Select-Object -First 1
            if (-not $cand) { throw "no-bootjar-under-build\\$hostId\\libs (pass -SourceJar or build first)" }
            $bootJar = $cand.FullName
        }
    } else {
        $gradleArgs = @(
            '-Pawx.splitBuildOutputs=true', "-Pawx.buildHostId=$hostId", '--offline', 'bootJar'
        )
        if ($GradleProjectCacheDir) { $gradleArgs = @('--project-cache-dir', $GradleProjectCacheDir) + $gradleArgs }
        if (-not $env:GRADLE_USER_HOME) { $env:GRADLE_USER_HOME = 'C:\Users\nninn\.gradle-awx-rag-launcher' }
        $buildLog = Join-Path $root "var\debug-isolation\logs\bootjar-$hostId.out.log"
        $buildErr = Join-Path $root "var\debug-isolation\logs\bootjar-$hostId.err.log"
        New-Item -ItemType Directory -Force -Path (Split-Path $buildLog -Parent) | Out-Null
        $gp = Start-Process -FilePath (Join-Path $root 'gradlew.bat') -ArgumentList ($gradleArgs -join ' ') `
                -WorkingDirectory $root -RedirectStandardOutput $buildLog -RedirectStandardError $buildErr `
                -WindowStyle Hidden -PassThru -Wait
        if ($gp.ExitCode -ne 0) { throw "bootJar-exit-$($gp.ExitCode) (see $buildLog)" }
        $bootJar = Get-ChildItem -Path (Join-Path $root "build\$hostId\libs") -Filter '*.jar' -ErrorAction SilentlyContinue |
                   Where-Object { $_.Name -notmatch '-plain\.jar$' } | Sort-Object Length -Descending | Select-Object -First 1
        if (-not $bootJar) { throw 'bootJar-succeeded-but-no-jar' }
        $bootJar = $bootJar.FullName
    }

    # --- 2) resolve buildId ---
    $git = Get-DIGitInfo
    $buildId = Read-JarProperty $bootJar 'BOOT-INF/classes/git.properties' 'awx.build.id'
    if (-not $buildId) { $buildId = Read-JarProperty $bootJar 'BOOT-INF/classes/git.properties' 'git.commit.id.abbrev' }
    if ($buildId) { $buildId = ($buildId -replace '[^\w.-]','-') }
    if (-not $buildId) {
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $base = if ($git.commit) { $git.commit } else { 'nogit' }
        if ($git.dirty) { $base += '-dirty' }
        $buildId = "$base-$stamp"
    }

    # --- 3) stage ---
    New-Item -ItemType Directory -Force -Path $runDir, $oldDir | Out-Null
    $staged = Join-Path $runDir "$buildId.jar"
    if (-not (Test-Path -LiteralPath $staged -PathType Leaf)) {
        Copy-Item -LiteralPath $bootJar -Destination $staged -Force
    }
    $sha = (Get-FileHash -Algorithm SHA256 -LiteralPath $staged).Hash.ToLowerInvariant()
    [IO.File]::WriteAllText("$staged.sha256", "$sha  $([IO.Path]::GetFileName($staged))", $utf8)
    $manifest = [ordered]@{
        schema='awx.instance-jar-manifest.v1'; instance=$Instance; buildId=$buildId
        sha256=$sha; srcCommit=$git.commit; dirty=$git.dirty
        builtAt=(Get-Item -LiteralPath $bootJar).LastWriteTime.ToString('o')
        stagedAt=(Get-Date).ToString('o'); sourceJar=$bootJar
    }
    Write-DIJsonFile (Join-Path $runDir "$buildId.manifest.json") $manifest

    # --- 4) retention: newest $Keep stay; older move to _old\ (never delete) ---
    $jars = Get-ChildItem -Path $runDir -Filter '*.jar' -File -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending
    $i = 0
    foreach ($j in $jars) {
        $i++
        if ($i -le $Keep) { continue }
        $dest = Join-Path $oldDir $j.Name
        if (Test-Path -LiteralPath $dest) { $dest = Join-Path $oldDir ($j.BaseName + '.' + (Get-Date -Format 'yyyyMMddHHmmss') + '.jar') }
        Move-Item -LiteralPath $j.FullName -Destination $dest -Force
        foreach ($side in @($j.FullName + '.sha256', ($j.FullName -replace '\.jar$','.manifest.json'))) {
            if (Test-Path -LiteralPath $side) { Move-Item -LiteralPath $side -Destination $oldDir -Force -ErrorAction SilentlyContinue }
        }
    }

    # --- 5) current.json ---
    Write-DIJsonFile (Join-Path $runDir 'current.json') ([ordered]@{
        schema='awx.instance-current.v1'; instance=$Instance; buildId=$buildId
        jar=$staged; sha256=$sha; stagedAt=(Get-Date).ToString('o')
    })

    $out.ok=$true; $out.buildId=$buildId; $out.stagedJar=$staged; $out.sha256=$sha; $out.reason='staged'
    ($out | ConvertTo-Json -Depth 8 -Compress)
    exit 0
} catch {
    $out.reason = $_.Exception.Message
    ($out | ConvertTo-Json -Compress)
    exit 2
}
