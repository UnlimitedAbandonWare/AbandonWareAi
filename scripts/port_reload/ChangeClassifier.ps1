#requires -Version 5.1
# ChangeClassifier.ps1 - awx change-impact classifier (prl-03 lane, PORT-AWARE-RELOAD-CONTRACT section 3)
# PowerShell 5.1, dot-source. Tier semantics copied from scripts\dev_reload_watch.ps1:67-95
# (Test-IgnoredPath/Get-ReloadTier) plus the service mapping this contract adds. Do not edit that file.

$script:CCStaticExts = @('.js','.css','.html','.htm','.svg','.png','.jpg','.jpeg','.webp','.woff','.woff2','.map')

function script:Get-CCProp($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    if ($obj -is [System.Collections.IDictionary]) {
        if ($obj.Contains($name)) { return $obj[$name] }
        return $null
    }
    $p = $obj.PSObject.Properties[$name]
    if ($null -ne $p) { return $p.Value }
    return $null
}

function script:Convert-CCGlobToRegex([string]$glob) {
    if ([string]::IsNullOrWhiteSpace($glob)) { return $null }
    $g = $glob.Replace('/','\').ToLowerInvariant()
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('^')
    $i = 0
    while ($i -lt $g.Length) {
        $ch = $g[$i]
        if ($ch -eq '*') {
            if (($i + 1) -lt $g.Length -and $g[$i + 1] -eq '*') { [void]$sb.Append('.*'); $i += 2 }
            else { [void]$sb.Append('[^\\]*'); $i += 1 }
        } elseif ($ch -eq '?') {
            [void]$sb.Append('[^\\]'); $i += 1
        } else {
            [void]$sb.Append([regex]::Escape([string]$ch)); $i += 1
        }
    }
    [void]$sb.Append('$')
    return $sb.ToString()
}

function script:Test-CCIgnored([string]$rel) {
    # Contract section 3 ignore list. dev_reload_watch.ps1:70 intends the same set;
    # its var\\/out\\ alternation only matches a doubled backslash, so the contract
    # wording (var and out are ignored) is followed here.
    if ($rel -match '(^|\\)(build|\.git|var|out|node_modules|\.gradle|project-cache)\\') { return 'ignored-segment' }
    if ($rel -match '\.(bak|tmp|swp|class|jar)$') { return 'ignored-ext' }
    if ($rel -match '\.bak-') { return 'ignored-bak-suffix' }
    return $null
}

function script:Get-CCPathKind([string]$rel) {
    $ext = [IO.Path]::GetExtension($rel).ToLowerInvariant()
    # NONE rules (contract: docs/**, *.md, *.txt, tests, runtime-idle scripts/*.ps1)
    if ($rel -match '(^|\\)docs\\') { return [pscustomobject]@{ kind='NONE'; rule='doc-dir'; lane=$null } }
    if ($rel -match '(^|\\)tests?\\') { return [pscustomobject]@{ kind='NONE'; rule='test-dir'; lane=$null } }
    if ($ext -in '.md','.txt') { return [pscustomobject]@{ kind='NONE'; rule='doc-ext'; lane=$null } }
    if ($rel -match '^frontend\\') { return [pscustomobject]@{ kind='NONE'; rule='next-owner'; lane=$null } }
    if ($rel -match '^scripts\\rationale_hub\\' -and $ext -eq '.py') {
        return [pscustomobject]@{ kind='NONE'; rule='python-worker-owner'; lane=$null }
    }
    if (($rel -match '(^|\\)scripts\\' -and $ext -eq '.ps1') -or
        ($rel -match '^scripts\\' -and $ext -in '.py','.js','.cjs','.mjs')) {
        return [pscustomobject]@{ kind='NONE'; rule='script-nonruntime'; lane=$null }
    }
    # SPRING rules (dev_reload_watch parity: java/config/other-ext)
    if ($ext -eq '.java') { return [pscustomobject]@{ kind='SPRING'; rule='java-ext'; lane=$null } }
    if ($ext -in '.yml','.yaml','.properties') { return [pscustomobject]@{ kind='SPRING'; rule='config-ext'; lane=$null } }
    # STATIC rule (dev_reload_watch: \static\ segment + served asset ext)
    if (($rel -match '\\static\\') -and ($script:CCStaticExts -contains $ext)) {
        $lane = $null
        if ($rel -match '\\g2-display\\') { $lane = 'g2-display-static' }
        return [pscustomobject]@{ kind='STATIC'; rule='static-asset'; lane=$lane }
    }
    if ([string]::IsNullOrEmpty($ext)) { return [pscustomobject]@{ kind='NONE'; rule='no-ext'; lane=$null } }
    return [pscustomobject]@{ kind='SPRING'; rule="unknown-ext:$ext"; lane=$null }
}

function script:Get-CCServices($Registry) {
    if ($null -eq $Registry) { return @() }
    $svcs = Get-CCProp $Registry 'services'
    if ($null -eq $svcs) { $svcs = Get-CCProp (Get-CCProp $Registry 'raw') 'services' }
    if ($null -eq $svcs -and ($Registry -is [System.Collections.IEnumerable]) -and -not ($Registry -is [string])) { $svcs = $Registry }
    return @($svcs)
}

function Get-ChangeImpact {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory=$false)][string[]]$Paths = @(),
        $Registry
    )
    $root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..')).ToLowerInvariant().TrimEnd('\')
    $ignored = @(); $reasons = @(); $errors = @(); $classified = @()
    foreach ($raw in @($Paths)) {
        $p = [string]$raw
        if ([string]::IsNullOrWhiteSpace($p)) { $ignored += '<empty>'; $reasons += '<empty> => ignored (empty-path)'; continue }
        $n = $p.Trim().Replace('/','\').ToLowerInvariant()
        $n = [regex]::Replace($n, '\\+', '\')
        # .apply stamp suffix (dev-reload.log pattern: <file>.<md5-32hex>.apply) = same as the source file
        $applyNote = ''
        if ($n -match '\.[0-9a-f]{6,64}\.apply$') { $n = $n -replace '\.[0-9a-f]{6,64}\.apply$', ''; $applyNote = ' apply-suffix' }
        elseif ($n.EndsWith('.apply')) { $n = $n.Substring(0, $n.Length - 6); $applyNote = ' apply-suffix' }
        try {
            if ([IO.Path]::IsPathRooted($n)) { $full = [IO.Path]::GetFullPath($n).ToLowerInvariant() }
            else { $full = [IO.Path]::GetFullPath((Join-Path $root $n)).ToLowerInvariant() }
            if ($full.StartsWith($root + '\')) { $rel = $full.Substring($root.Length + 1) } else { $rel = $full }
        } catch {
            $errors += $n
            $reasons += ("{0} => error (normalize-error: {1})" -f $n, $_.Exception.Message)
            continue
        }
        $ig = Test-CCIgnored $rel
        if ($null -ne $ig) { $ignored += $n; $reasons += ("{0} => ignored ({1})" -f $n, $ig); continue }
        $k = Get-CCPathKind $rel
        $classified += [pscustomobject]@{ rel=$rel; kind=$k.kind; lane=$k.lane }
        $reasons += ("{0} => {1} ({2}{3})" -f $n, $k.kind, $k.rule, $applyNote)
    }

    $hasSpring = (@($classified | Where-Object { $_.kind -eq 'SPRING' }).Count -gt 0)
    $hasStatic = (@($classified | Where-Object { $_.kind -eq 'STATIC' }).Count -gt 0)
    $tier = 'NONE'
    if ($hasSpring) { $tier = 'SPRING' }
    elseif ($errors.Count -gt 0) { $tier = 'UNKNOWN' }
    elseif ($hasStatic) { $tier = 'STATIC' }

    $serviceIds = @(); $restartIds = @(); $staticLanes = @()
    $services = Get-CCServices $Registry
    foreach ($c in @($classified)) {
        if ($c.kind -ne 'SPRING' -and $c.kind -ne 'STATIC') { continue }
        $matched = @()
        if ($services.Count -gt 0) {
            foreach ($svc in $services) {
                foreach ($g in @(Get-CCProp $svc 'pathGlobs')) {
                    $gx = Convert-CCGlobToRegex ([string]$g)
                    if ($gx -and ($c.rel -match $gx)) { $matched += $svc; break }
                }
            }
        }
        if ($matched.Count -eq 0) {
            # Built-in minimal mapping (contract: works before D01 registry exists):
            # any impacted path belongs to meta-display-spring; g2-display keeps its lane.
            $matched += [pscustomobject]@{ id='meta-display-spring'; restartPolicy='RESTART_ALLOWED' }
            if ($c.kind -eq 'STATIC' -and $c.lane) { $staticLanes += $c.lane; $serviceIds += $c.lane }
        }
        foreach ($svc in $matched) {
            $sid = [string](Get-CCProp $svc 'id')
            if (-not $sid) { continue }
            $serviceIds += $sid
            $pol = [string](Get-CCProp $svc 'restartPolicy')
            if ($c.kind -eq 'SPRING' -and $pol -eq 'RESTART_ALLOWED') { $restartIds += $sid }
            if ($pol -eq 'STATIC_ONLY') { $staticLanes += $sid }
        }
    }

    [pscustomobject]@{
        tier = $tier
        serviceIds = @($serviceIds | Select-Object -Unique | Sort-Object)
        restartServiceIds = @($restartIds | Select-Object -Unique | Sort-Object)
        staticLanes = @($staticLanes | Select-Object -Unique | Sort-Object)
        ignored = @($ignored)
        reasons = @($reasons)
    }
}
