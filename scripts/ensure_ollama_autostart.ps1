<#
.SYNOPSIS
  Ensure Ollama LLM runtime (default port 11434) is running.
  - "켜져있으면 냅두고": port already LISTEN -> PRESERVED, exit 0 (idempotent no-op).
  - Not listening -> start `ollama serve` detached in background -> verify listener.
  - Also verifies the Startup-folder autostart shortcut; repairs it only when missing/broken.
.DESCRIPTION
  Focused single-port variant of check_and_autostart_services.ps1 section 3. For
  the canonical ports 11434/11435/11438 the registered boot launcher
  %LOCALAPPDATA%\Ollama\Start-OllamaUnifiedEndpoints.ps1 is delegated to verbatim;
  other ports use a direct detached `ollama serve` spawn with the same env contract
  (OLLAMA_HOST / OLLAMA_MODELS=E:\models / RTX-3090 CUDA pin for 11434).
  Never kills or touches an existing listener.
  Exit codes: 0 ok (preserved/started) | 40 ollama.exe missing | 41 start failed.
#>
param(
  [int]$Port = 11434,
  [switch]$DryRun,
  [switch]$SkipStartupLinkCheck
)

$ErrorActionPreference = 'Continue'

$OllamaExe = if (([Environment]::GetEnvironmentVariable('Path', 'User') -split ';') -contains 'E:\Ollama\program') {
  'E:\Ollama\program\ollama.exe'
} else { Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe' }
$UnifiedLauncher = Join-Path $env:LOCALAPPDATA 'Ollama\Start-OllamaUnifiedEndpoints.ps1'
$StartupLnk = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\Ollama Unified E.lnk'
$ModelsRoot = 'E:\models'
$GpuByPort = @{
  11434 = 'GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586' # RTX 3090, main
  11435 = 'GPU-3d34d77c-1173-6bc7-a96d-c2d9b7c4e670' # RTX 3060, fast
}

function Log-Msg([string]$Level, [string]$Msg) {
  Write-Output ("[{0}][{1}] {2}" -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'), $Level, $Msg)
}

function Get-Listener([int]$P) {
  $c = @(Get-NetTCPConnection -State Listen -LocalPort $P -ErrorAction SilentlyContinue)
  if ($c.Count -eq 0) { return $null }
  return $c[0]
}

# --- 1. Runtime ensure -------------------------------------------------------
$existing = Get-Listener $Port
if ($null -ne $existing) {
  $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($existing.OwningProcess)" -ErrorAction SilentlyContinue
  $ownerName = if ($null -ne $owner) { $owner.Name } else { 'unknown' }
  Log-Msg 'PRESERVED' "Ollama LLM (Port $Port) is ALREADY RUNNING (PID $($existing.OwningProcess), $ownerName). Leaving it untouched."
}
else {
  Log-Msg 'WARN' "Ollama LLM (Port $Port) is STOPPED. Initiating auto-start..."
  if ($DryRun) {
    Log-Msg 'DRYRUN' "Would launch 'ollama serve' detached on 127.0.0.1:$Port."
  }
  elseif (-not (Test-Path -LiteralPath (Join-Path $ModelsRoot 'blobs') -PathType Container) -or
          -not (Test-Path -LiteralPath (Join-Path $ModelsRoot 'manifests') -PathType Container)) {
    Log-Msg 'ERROR' "Model store unavailable at $ModelsRoot"
    exit 41
  }
  elseif (-not (Test-Path -LiteralPath $OllamaExe)) {
    Log-Msg 'ERROR' "ollama.exe not found at $OllamaExe"
    exit 40
  }
  elseif ($Port -in @(11434, 11435, 11438) -and (Test-Path -LiteralPath $UnifiedLauncher)) {
    # Canonical boot path: reuse the registered unified launcher verbatim.
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $UnifiedLauncher -Ports $Port
    if ($LASTEXITCODE -ne 0) {
      Log-Msg 'ERROR' "unified launcher failed (exit $LASTEXITCODE)"
      exit 41
    }
    Log-Msg 'STARTED' "Ollama LLM (Port $Port) started via unified endpoints launcher."
  }
  else {
    $logDir = Join-Path $env:LOCALAPPDATA 'Ollama\runtime'
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $stem = Join-Path $logDir ("ollama-{0}-{1}" -f $Port, [Guid]::NewGuid().ToString('N'))
    # cmd owns the log handles so logging survives this script's exit.
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = Join-Path $env:SystemRoot 'System32\cmd.exe'
    $psi.Arguments = '/d /s /c ""' + $OllamaExe + '" serve 1>"' + $stem + '.out.log" 2>"' + $stem + '.err.log""'
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.EnvironmentVariables['OLLAMA_HOST'] = "127.0.0.1:$Port"
    $psi.EnvironmentVariables['OLLAMA_DEBUG'] = 'false'
    $psi.EnvironmentVariables['OLLAMA_MODELS'] = $ModelsRoot
    if ($GpuByPort.ContainsKey($Port)) {
      $psi.EnvironmentVariables['CUDA_VISIBLE_DEVICES'] = $GpuByPort[$Port]
      $psi.EnvironmentVariables['OLLAMA_VULKAN'] = '0'
      $psi.EnvironmentVariables['GGML_VK_VISIBLE_DEVICES'] = '-1'
    }
    $launcher = [System.Diagnostics.Process]::Start($psi)
    $deadline = (Get-Date).AddSeconds(30)
    $l = $null
    do {
      Start-Sleep -Milliseconds 500
      $l = Get-Listener $Port
    } while ($null -eq $l -and -not $launcher.HasExited -and (Get-Date) -lt $deadline)
    if ($null -eq $l) {
      Log-Msg 'ERROR' "listener never came up on port $Port (logs: $stem.*.log)"
      exit 41
    }
    Log-Msg 'STARTED' "Ollama LLM (Port $Port) started in background (PID $($l.OwningProcess), logs: $stem.*.log)."
  }
}

# --- 2. Startup-folder registration check (repair only when missing) ---------
if (-not $SkipStartupLinkCheck) {
  $lnkOk = $false
  if (Test-Path -LiteralPath $StartupLnk) {
    $sh = New-Object -ComObject WScript.Shell
    $sc = $sh.CreateShortcut($StartupLnk)
    if ($sc.Arguments -match '-File\s+"([^"]+)"' -and (Test-Path -LiteralPath $Matches[1])) { $lnkOk = $true }
  }
  if ($lnkOk) {
    Log-Msg 'INFO' "Startup registration OK: $StartupLnk"
  }
  elseif ($DryRun) {
    Log-Msg 'DRYRUN' "Startup link missing/broken; would create $StartupLnk"
  }
  else {
    $target = $UnifiedLauncher
    $extraArgs = ''
    if (-not (Test-Path -LiteralPath $UnifiedLauncher)) {
      $target = $PSCommandPath
      $extraArgs = ' -SkipStartupLinkCheck'
    }
    $sh = New-Object -ComObject WScript.Shell
    $sc = $sh.CreateShortcut($StartupLnk)
    $sc.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $sc.Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$target`"$extraArgs"
    $sc.WorkingDirectory = Split-Path -Parent $target
    $sc.WindowStyle = 7
    $sc.Save()
    Log-Msg 'REPAIRED' "Startup link recreated: $StartupLnk -> $target"
  }
}
exit 0
