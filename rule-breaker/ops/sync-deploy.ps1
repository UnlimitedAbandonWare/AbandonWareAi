# Synchronize canonical Rule Breaker source and promote a verified build.
param(
  [switch]$DryRun,
  [switch]$VerifyDeploy
)
$ErrorActionPreference = 'Stop'
$src = 'C:\AbandonWare\demo-1\demo-1\src\rule-breaker'
$dst = 'C:\AbandonWare\rule-breaker'
$flags = @('/R:1','/W:1','/XJ','/XD','var','runs','reviews','node_modules','dist',
  '/XF','rb.config.json*','.env*','.npmrc','auth.json','/NFL','/NDL','/NJH','/NP')

function Copy-DeployTree([string]$Source, [string]$Destination, [string[]]$Options) {
  robocopy.exe $Source $Destination @Options | Select-Object -Last 6
  $code = $LASTEXITCODE
  if ($code -ge 8 -or $code -lt 0) { throw "Robocopy failed (exit $code) for $Source" }
}

function Invoke-DeployNpm([string[]]$Arguments) {
  npm.cmd @Arguments
  $code = $LASTEXITCODE
  if ($code -ne 0) { throw "npm $($Arguments[0]) failed (exit $code)" }
}

function Install-VerifiedDist([string]$Candidate, [string]$Dist, [string]$Backup) {
  $hadDist = Test-Path -LiteralPath $Dist
  if ($hadDist) { [IO.Directory]::Move($Dist, $Backup) }
  try {
    [IO.Directory]::Move($Candidate, $Dist)
  } catch {
    if ($hadDist) { [IO.Directory]::Move($Backup, $Dist) }
    throw
  }
}

function Assert-PlainDirectory([string]$Path) {
  if (Test-Path -LiteralPath $Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
      throw "Refusing to deploy through a file or reparse point at $Path"
    }
  }
}

function Get-RbDeployRouteArtifactFailures([string]$DistPath) {
  $failures = [System.Collections.Generic.List[string]]::new()
  if ([string]::IsNullOrWhiteSpace($DistPath) -or !(Test-Path -LiteralPath $DistPath -PathType Container)) {
    $failures.Add("MissingDistDirectory:$DistPath")
    return @($failures)
  }
  $checks = @(
    @{
      Rel = 'tasks\runs.controller.js'
      Patterns = @('local-analysis')
      Label = 'RunsController'
    },
    @{
      Rel = 'tasks\telegram-chat.controller.js'
      Patterns = @('TelegramChatController', 'runs/telegram-chat')
      Label = 'TelegramChatController'
    },
    @{
      Rel = 'tasks\tasks.module.js'
      Patterns = @('RunsController', 'TelegramChatController')
      Label = 'TasksModule'
    }
  )
  foreach ($check in $checks) {
    $file = Join-Path $DistPath $check.Rel
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) {
      $failures.Add("MissingArtifact:$($check.Label):$($check.Rel)")
      continue
    }
    $content = [IO.File]::ReadAllText($file, [Text.Encoding]::UTF8)
    foreach ($pattern in $check.Patterns) {
      if ($content -notmatch [regex]::Escape($pattern)) {
        $failures.Add("MissingRouteToken:$($check.Label):$pattern")
      }
    }
  }
  return @($failures)
}

function Assert-RbDeployRouteArtifacts([string]$DistPath) {
  $failures = @(Get-RbDeployRouteArtifactFailures $DistPath)
  if ($failures.Count -gt 0) {
    throw ("Rule Breaker route artifact verification failed for ${DistPath}: " + ($failures -join '; '))
  }
}

if ($MyInvocation.InvocationName -eq '.') {
  return
}

if (!$DryRun -and !$VerifyDeploy) {
  throw 'Use -DryRun to preview or -VerifyDeploy to sync and build the runtime copy.'
}
if ($DryRun) {
  $flags += '/L'
  Copy-DeployTree $src $dst (@('/E') + $flags)
  Copy-DeployTree (Join-Path $src 'src') (Join-Path $dst 'src') (@('/MIR') + $flags)
  exit 0
}

$deployment = [Threading.Mutex]::new($false, 'Global\RuleBreakerSyncDeploy')
$locked = $false
try {
  try { $locked = $deployment.WaitOne(0) }
  catch [Threading.AbandonedMutexException] { $locked = $true }
  if (!$locked) { throw 'Another Rule Breaker deployment is running.' }

  Assert-PlainDirectory $dst
  Assert-PlainDirectory (Join-Path $dst 'src')
  Assert-PlainDirectory (Join-Path $dst 'dist')
  Copy-DeployTree $src $dst (@('/E') + $flags)
  Copy-DeployTree (Join-Path $src 'src') (Join-Path $dst 'src') (@('/MIR') + $flags)
  $staging = Join-Path $dst ('.deploy-' + [guid]::NewGuid().ToString('N'))
  $candidate = Join-Path $staging 'candidate'
  $backup = Join-Path $staging 'previous-dist'
  [IO.Directory]::CreateDirectory($staging) | Out-Null

  $promoted = $false
  Push-Location -LiteralPath $dst
  try {
    Invoke-DeployNpm @('install','--no-audit','--no-fund')
    Invoke-DeployNpm @('run','build','--','--outDir',$candidate)
    if (!(Test-Path -LiteralPath (Join-Path $candidate 'main.js') -PathType Leaf)) {
      throw 'Build did not produce the candidate main.js.'
    }
    Assert-RbDeployRouteArtifacts $candidate
    Install-VerifiedDist $candidate (Join-Path $dst 'dist') $backup
    $promoted = $true
  } finally {
    Pop-Location
    # On rollback failure, retain the previous build for recovery.
    if ($promoted -or !(Test-Path -LiteralPath $backup)) {
      [IO.Directory]::Delete($staging, $true)
    } else {
      Write-Warning "Previous build retained at $backup"
    }
  }
} finally {
  if ($locked) { $deployment.ReleaseMutex() }
  $deployment.Dispose()
}
