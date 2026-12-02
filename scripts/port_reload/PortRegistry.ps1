# PortRegistry.ps1 - awx.port-registry.v1 loader/validator (prl-01 lane, PORT-AWARE-RELOAD-CONTRACT section 3)
# PowerShell 5.1, dot-source. All functions return pscustomobject; ok/reason fields instead of exceptions.

$script:KnownRestartPolicies = @('RESTART_ALLOWED','STATIC_ONLY','NEVER_RESTART','NEVER_KILL_FOREIGN','CONFLICT','UNKNOWN')
$script:KnownVerifiedStates  = @('VERIFIED','UNKNOWN','CONFLICT','NOT_LISTENING')

function script:Get-PRProp($obj, [string]$name) {
    if ($null -eq $obj) { return $null }
    if ($obj -is [System.Collections.IDictionary]) {
        if ($obj.Contains($name)) { return $obj[$name] }
        return $null
    }
    $p = $obj.PSObject.Properties[$name]
    if ($null -ne $p) { return $p.Value }
    return $null
}

function script:Test-PRProp($obj, [string]$name) {
    if ($null -eq $obj) { return $false }
    if ($obj -is [System.Collections.IDictionary]) { return $obj.Contains($name) }
    return ($null -ne $obj.PSObject.Properties[$name])
}

function Get-PortRegistry {
    param([string]$Path)
    if (-not $Path) { $Path = Join-Path $PSScriptRoot 'port_registry.json' }
    if (-not (Test-Path -LiteralPath $Path)) {
        return [pscustomobject]@{ ok=$false; reason="registry-not-found:$Path"; schema=$null; services=@(); raw=$null }
    }
    try {
        $raw = [System.IO.File]::ReadAllText($Path)
        $obj = $raw | ConvertFrom-Json
    } catch {
        return [pscustomobject]@{ ok=$false; reason="registry-parse-error:$($_.Exception.Message)"; schema=$null; services=@(); raw=$null }
    }
    [pscustomobject]@{
        ok=$true; reason='ok'; path=$Path
        schema=(Get-PRProp $obj 'schema')
        services=@(Get-PRProp $obj 'services')
        raw=$obj
    }
}

function Get-PortService {
    param(
        [Parameter(Mandatory=$true)][string]$Id,
        $Registry
    )
    if ($null -eq $Registry) {
        $g = Get-PortRegistry
        if (-not $g.ok) { return [pscustomobject]@{ ok=$false; reason="registry-load-failed:$($g.reason)"; service=$null } }
        $Registry = $g
    }
    $svcs = $null
    if (Test-PRProp $Registry 'services') { $svcs = Get-PRProp $Registry 'services' }
    elseif (Test-PRProp $Registry 'raw') { $svcs = Get-PRProp (Get-PRProp $Registry 'raw') 'services' }
    foreach ($s in @($svcs)) {
        if ((Get-PRProp $s 'id') -eq $Id) {
            return [pscustomobject]@{ ok=$true; reason='ok'; service=$s }
        }
    }
    [pscustomobject]@{ ok=$false; reason="service-not-found:$Id"; service=$null }
}

function Test-PortRegistry {
    param($Registry)
    if ($null -eq $Registry) {
        $g = Get-PortRegistry
        if (-not $g.ok) { return [pscustomobject]@{ ok=$false; errors=@("registry-load-failed:$($g.reason)") } }
        $Registry = $g.raw
    } elseif ((Test-PRProp $Registry 'raw') -and -not (Test-PRProp $Registry 'services')) {
        $Registry = Get-PRProp $Registry 'raw'
    }

    $errors = @()

    $schema = Get-PRProp $Registry 'schema'
    if ($schema -ne 'awx.port-registry.v1') {
        $errors += "schema: expected awx.port-registry.v1, got '$schema'"
    }

    $services = Get-PRProp $Registry 'services'
    if ($null -eq $services) {
        $errors += 'missing-field: services'
        return [pscustomobject]@{ ok=$false; errors=$errors }
    }
    $services = @($services)
    if ($services.Count -eq 0) { $errors += 'services: empty array' }

    $seenIds = @{}
    $portOwners = @{}   # port -> list of service ids
    $svcList = @()

    foreach ($svc in $services) {
        $svcList += $svc
        foreach ($f in @('id','ports','restartPolicy','verified')) {
            if (-not (Test-PRProp $svc $f)) { $errors += "missing-field: $f (service index $($svcList.Count))" }
        }
        $id = Get-PRProp $svc 'id'
        if ($id) {
            if ($seenIds.ContainsKey($id)) { $errors += "duplicate-id: $id" }
            else { $seenIds[$id] = $true }

            $policy = Get-PRProp $svc 'restartPolicy'
            if ($null -ne $policy -and $script:KnownRestartPolicies -notcontains $policy) {
                $errors += "restartPolicy: unknown '$policy' (service $id)"
            }
            $ver = Get-PRProp $svc 'verified'
            if ($null -ne $ver -and $script:KnownVerifiedStates -notcontains $ver) {
                $errors += "verified: unknown state '$ver' (service $id)"
            }
            if ($ver -eq 'VERIFIED') {
                $ev = Get-PRProp $svc 'evidence'
                if (-not $ev) { $errors += "evidence: VERIFIED but empty/missing (service $id)" }
            }
            $portsObj = Get-PRProp $svc 'ports'
            if ($null -ne $portsObj) {
                $portNums = @()
                if ($portsObj -is [System.Collections.IDictionary]) { $portNums = @($portsObj.Values) }
                else { $portNums = @($portsObj.PSObject.Properties | ForEach-Object { $_.Value }) }
                foreach ($pn in $portNums) {
                    if ($pn -isnot [int] -and $pn -isnot [long]) { $errors += "ports: non-integer value '$pn' (service $id)"; continue }
                    if (-not $portOwners.ContainsKey([int]$pn)) { $portOwners[[int]$pn] = @() }
                    $portOwners[[int]$pn] += $id
                }
            }
            $health = Get-PRProp $svc 'health'
            if ($null -ne $health) {
                foreach ($h in @($health)) {
                    if (-not (Test-PRProp $h 'url')) { $errors += "health: missing url (service $id)" }
                    if (-not (Test-PRProp $h 'expect')) { $errors += "health: missing expect (service $id)" }
                }
            }
        }
    }

    foreach ($pn in $portOwners.Keys) {
        $owners = @($portOwners[$pn] | Select-Object -Unique)
        if ($owners.Count -gt 1) {
            $hasConflict = $false
            foreach ($oid in $owners) {
                $osvc = $svcList | Where-Object { (Get-PRProp $_ 'id') -eq $oid } | Select-Object -First 1
                if ((Get-PRProp $osvc 'restartPolicy') -eq 'CONFLICT') { $hasConflict = $true }
            }
            if (-not $hasConflict) {
                $errors += "duplicate-port: $pn owned by $($owners -join ',') (no CONFLICT declaration)"
            }
        }
    }

    [pscustomobject]@{ ok = ($errors.Count -eq 0); errors = $errors }
}
