#Requires -Version 5.1
<#
.SYNOPSIS
    Idempotent patcher for Start-Demo1ExistingService.ps1 (Demo1-ExistingService-AtLogon).

.DESCRIPTION
    Applies the reboot-resilience hardening to the logon-startup script:
      1. Caddy 443 ready-wait loop extended from 40*250ms (10s) to 120*500ms (60s)
         so early-boot network-interface bind delay no longer aborts the backend start.
      2. Backend port-occupancy guard (18180/18181/182 already listening -> SKIP exit 0)
         is kept and gains a best-effort check_and_autostart_services.ps1 call.
      3. Same best-effort check call added after a fresh backend launcher start.

    The patcher is line-anchored and idempotent: each item is detected as
    OK_ALREADY / WILL_PATCH / MISSING. If any anchor is missing (file drifted),
    nothing is written and the script exits 2. -Apply performs the edit with a
    timestamped .bak backup; without -Apply it is a read-only preview.
    No process is started, stopped, or killed by this script.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\patch_demo1_startup_script.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\patch_demo1_startup_script.ps1 -Apply
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\patch_demo1_startup_script.ps1 -Target <copy> -Apply
#>
[CmdletBinding()]
param(
    [string]$Target = (Join-Path $env:LOCALAPPDATA 'AbandonWareAI\startup\Start-Demo1ExistingService.ps1'),
    [switch]$Apply,
    [switch]$NoBackup
)

$ErrorActionPreference = 'Stop'
$checkLine = "try { & (Join-Path `$root 'scripts\check_and_autostart_services.ps1') } catch {}"

if (-not (Test-Path -LiteralPath $Target)) { Write-Error "Target not found: $Target"; exit 1 }

$raw = [IO.File]::ReadAllText($Target)
$trailing = if ($raw.EndsWith("`r`n")) { "`r`n" } elseif ($raw.EndsWith("`n")) { "`n" } else { '' }
$body = $raw.Substring(0, $raw.Length - $trailing.Length)
$nl = if ([regex]::Matches($body, "\r\n").Count -gt [regex]::Matches($body, "(?<!\r)\n").Count) { "`r`n" } else { "`n" }
$lines = [System.Collections.Generic.List[string]]@($body -split "\r?\n")

# --- Item status detection ---------------------------------------------------
$items = @()

# Item 1: Caddy wait loop 40*250ms -> 120*500ms
$oldLoop = 'for($i=0;$i -lt 40;$i++) { Start-Sleep -Milliseconds 250;'
$newLoop = 'for($i=0;$i -lt 120;$i++) { Start-Sleep -Milliseconds 500;'
$items += [pscustomobject]@{ Name = 'CaddyWait60s'; State = 'MISSING'; Index = -1 }
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i].Contains($oldLoop)) { $items[0].State = 'WILL_PATCH'; $items[0].Index = $i; break }
    if ($lines[$i].Contains($newLoop)) { $items[0].State = 'OK_ALREADY'; $items[0].Index = $i; break }
}

# Item 2: occupied-ports SKIP block -> multi-line + autostart check
$items += [pscustomobject]@{ Name = 'OccupiedSkipCheck'; State = 'MISSING'; Index = -1 }
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match "if\(\`$occupied\.Count -gt 0\) \{") {
        if ($lines[$i] -match 'exit 0 }') { $items[1].State = 'WILL_PATCH'; $items[1].Index = $i }
        elseif ($i + 2 -lt $lines.Count -and $lines[$i + 2].Trim() -eq $checkLine) { $items[1].State = 'OK_ALREADY'; $items[1].Index = $i }
        break
    }
}

# Item 3: autostart check before WaitForExit after fresh launcher start
$items += [pscustomobject]@{ Name = 'PostLaunchCheck'; State = 'MISSING'; Index = -1 }
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match 'WaitForExit\(\); Note "Backend launcher exit=') {
        if ($i -gt 0 -and $lines[$i - 1].Trim() -eq $checkLine) { $items[2].State = 'OK_ALREADY' }
        elseif ($i -gt 0 -and $lines[$i - 1] -match 'Backend launcher started pid=') { $items[2].State = 'WILL_PATCH' }
        $items[2].Index = $i
        break
    }
}

foreach ($it in $items) { Write-Host ("{0}: {1}" -f $it.State, $it.Name) }

$missing = @($items | Where-Object State -eq 'MISSING')
if ($missing.Count -gt 0) {
    Write-Host ("MISSING anchor(s) - file drifted, refusing to patch: " + (($missing | ForEach-Object Name) -join ', '))
    Write-Host 'RESULT: REFUSED'
    exit 2
}

$todo = @($items | Where-Object State -eq 'WILL_PATCH')
if ($todo.Count -eq 0) { Write-Host 'RESULT: ALREADY_PATCHED'; exit 0 }
if (-not $Apply) { Write-Host ("RESULT: PREVIEW ({0} item(s) would change; rerun with -Apply)" -f $todo.Count); exit 0 }

# --- Apply edits (descending line order keeps indices stable) -----------------
foreach ($it in ($todo | Sort-Object Index -Descending)) {
    switch ($it.Name) {
        'CaddyWait60s'     { $lines[$it.Index] = $lines[$it.Index].Replace($oldLoop, $newLoop) }
        'OccupiedSkipCheck' {
            $indent = ($lines[$it.Index] -replace '^(\s*).*', '$1')
            $lines.RemoveAt($it.Index)
            $lines.InsertRange($it.Index, [string[]]@(
                "${indent}if(`$occupied.Count -gt 0) {",
                "$indent    Note 'SKIP backend ports already occupied; no second instance or restart'",
                "$indent    $checkLine",
                "$indent    exit 0",
                "${indent}}"))
        }
        'PostLaunchCheck'  {
            $indent = ($lines[$it.Index] -replace '^(\s*).*', '$1')
            $lines.Insert($it.Index, "$indent$checkLine")
        }
    }
    Write-Host ("PATCHED: {0}" -f $it.Name)
}

# --- Verify + write -----------------------------------------------------------
$newText = ($lines -join $nl) + $trailing
$errs = $null; $null = [System.Management.Automation.Language.Parser]::ParseInput($newText, [ref]$null, [ref]$errs)
if ($errs -and $errs.Count -gt 0) { Write-Error ("Post-patch syntax check failed: " + ($errs | ForEach-Object Message | Select-Object -First 3)); exit 1 }
foreach ($needle in @($newLoop, $checkLine)) {
    if (-not $newText.Contains($needle)) { Write-Error "Post-patch verify failed, missing: $needle"; exit 1 }
}
if (-not $NoBackup) {
    $bak = "$Target.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    [IO.File]::Copy($Target, $bak)
    Write-Host "BACKUP: $bak"
}
$head = [IO.File]::ReadAllBytes($Target) | Select-Object -First 3
$hasBom = ($head.Count -ge 3 -and $head[0] -eq 0xEF -and $head[1] -eq 0xBB -and $head[2] -eq 0xBF)
$utf8 = [System.Text.UTF8Encoding]::new($hasBom)
[IO.File]::WriteAllText($Target, $newText, $utf8)
Write-Host ("RESULT: PATCHED ({0} item(s)) -> {1}" -f $todo.Count, $Target)
exit 0
