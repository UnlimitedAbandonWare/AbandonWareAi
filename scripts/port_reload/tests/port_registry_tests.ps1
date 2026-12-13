# port_registry_tests.ps1 - prl-01 lane (PORT-AWARE-RELOAD-CONTRACT D01)
# Mock/temp fixtures only (ports 25000-25999); no live server touch. PS 5.1.
$ErrorActionPreference = 'Stop'
$rootDir = Split-Path $PSScriptRoot -Parent
$modPath = Join-Path $rootDir 'PortRegistry.ps1'

$script:pass = 0; $script:fail = 0; $script:names = @()
function T([string]$name, [scriptblock]$body) {
    try { & $body; $script:pass++; $script:names += "PASS $name"; Write-Output "PASS $name" }
    catch { $script:fail++; $script:names += "FAIL $name :: $($_.Exception.Message)"; Write-Output "FAIL $name :: $($_.Exception.Message)" }
}
function Assert($cond, [string]$msg) { if (-not $cond) { throw $msg } }

if (Test-Path -LiteralPath $modPath) { . $modPath }

function New-Svc([hashtable]$over) {
    $h = @{
        id='svc-a'; ports=@{server=25001}; ownerScript='x.bat'; restartCmd=''; stopCmd='';
        health=@(@{url='http://127.0.0.1:25001/';expect=200}); restartPolicy='RESTART_ALLOWED';
        pathGlobs=@('main\java\**'); verified='VERIFIED'; evidence='test:1'
    }
    if ($over) { foreach ($k in $over.Keys) { $h[$k] = $over[$k] } }
    return $h
}
function New-Reg($services) { @{ schema='awx.port-registry.v1'; services=@($services) } }
function New-TempJson($obj, [bool]$bom) {
    $p = Join-Path $env:TEMP ("prl01-" + [guid]::NewGuid().ToString('N') + ".json")
    $json = $obj | ConvertTo-Json -Depth 8
    [IO.File]::WriteAllText($p, $json, (New-Object System.Text.UTF8Encoding($bom)))
    return $p
}

T 'load-default-registry' {
    $g = Get-PortRegistry
    Assert ($g.ok) "load failed: $($g.reason)"
    Assert ($g.schema -eq 'awx.port-registry.v1') "schema=$($g.schema)"
    Assert (@($g.services).Count -ge 8) "services=$(@($g.services).Count)"
}
T 'default-registry-validates' {
    $g = Get-PortRegistry
    $t = Test-PortRegistry -Registry $g.raw
    Assert ($t.ok) "errors: $($t.errors -join '; ')"
}
T 'get-service-by-id' {
    $r = Get-PortService -Id 'meta-display-spring'
    Assert ($r.ok) "reason=$($r.reason)"
    Assert ($r.service.ports.server -eq 18180) "port=$($r.service.ports.server)"
}
T 'get-service-unknown-id' {
    $r = Get-PortService -Id 'nope-svc'
    Assert (-not $r.ok) "expected not-ok"
    Assert ($r.reason -match 'not-found') "reason=$($r.reason)"
}
T 'missing-file-load-fails-soft' {
    $g = Get-PortRegistry -Path (Join-Path $env:TEMP 'prl01-no-such-file.json')
    Assert (-not $g.ok) "expected not-ok"
    Assert ($g.reason -match 'not-found') "reason=$($g.reason)"
}
T 'duplicate-id-detected' {
    $reg = New-Reg @((New-Svc), (New-Svc))
    $t = Test-PortRegistry -Registry $reg
    Assert (-not $t.ok) "expected errors"
    Assert (($t.errors -join ';') -match 'duplicate-id') "errors=$($t.errors -join ';')"
}
T 'duplicate-port-detected' {
    $b = New-Svc @{id='svc-b'; ports=@{server=25001}}
    $reg = New-Reg @((New-Svc), $b)
    $t = Test-PortRegistry -Registry $reg
    Assert (-not $t.ok) "expected errors"
    Assert (($t.errors -join ';') -match 'duplicate-port') "errors=$($t.errors -join ';')"
}
T 'duplicate-port-conflict-allowed' {
    $b = New-Svc @{id='svc-b'; ports=@{server=25001}; restartPolicy='CONFLICT'; verified='CONFLICT'; evidence=''}
    $reg = New-Reg @((New-Svc), $b)
    $t = Test-PortRegistry -Registry $reg
    Assert ($t.ok) "errors: $($t.errors -join '; ')"
}
T 'missing-field-id-detected' {
    $s = New-Svc; $s.Remove('id')
    $reg = New-Reg @($s)
    $t = Test-PortRegistry -Registry $reg
    Assert (-not $t.ok) "expected errors"
    Assert (($t.errors -join ';') -match 'missing-field') "errors=$($t.errors -join ';')"
}
T 'unknown-restart-policy-detected' {
    $s = New-Svc @{restartPolicy='BOGUS'}
    $reg = New-Reg @($s)
    $t = Test-PortRegistry -Registry $reg
    Assert (-not $t.ok) "expected errors"
    Assert (($t.errors -join ';') -match 'restartPolicy') "errors=$($t.errors -join ';')"
}
T 'verified-without-evidence-detected' {
    $s = New-Svc @{evidence=''}
    $reg = New-Reg @($s)
    $t = Test-PortRegistry -Registry $reg
    Assert (-not $t.ok) "expected errors"
    Assert (($t.errors -join ';') -match 'evidence') "errors=$($t.errors -join ';')"
}
T 'json-with-bom-loads' {
    $p = New-TempJson (New-Reg @((New-Svc))) $true
    $g = Get-PortRegistry -Path $p
    Assert ($g.ok) "load failed: $($g.reason)"
    Assert (@($g.services).Count -eq 1) "services=$(@($g.services).Count)"
}
T 'json-without-bom-loads' {
    $p = New-TempJson (New-Reg @((New-Svc))) $false
    $g = Get-PortRegistry -Path $p
    Assert ($g.ok) "load failed: $($g.reason)"
}
T 'bad-schema-detected' {
    $reg = @{ schema='wrong.v9'; services=@((New-Svc)) }
    $t = Test-PortRegistry -Registry $reg
    Assert (-not $t.ok) "expected errors"
    Assert (($t.errors -join ';') -match 'schema') "errors=$($t.errors -join ';')"
}
T 'g2-conflict-service-marked' {
    $r = Get-PortService -Id 'g2-preview-18790'
    Assert ($r.ok) "reason=$($r.reason)"
    Assert ($r.service.restartPolicy -eq 'CONFLICT') "policy=$($r.service.restartPolicy)"
}
T 'unknown-verified-state-detected' {
    $s = New-Svc @{verified='MAYBE'}
    $reg = New-Reg @($s)
    $t = Test-PortRegistry -Registry $reg
    Assert (-not $t.ok) "expected errors"
    Assert (($t.errors -join ';') -match 'verified') "errors=$($t.errors -join ';')"
}
T 'spring-dev-enrolled-on-18190-and-main-requires-explicit-intent' {
    $d = Get-PortService -Id 'spring-dev'
    Assert ($d.ok) "spring-dev missing: $($d.reason)"
    Assert ($d.service.ports.server -eq 18190 -and $d.service.ports.management -eq 18191) "dev ports=$($d.service.ports)"
    Assert ($d.service.restartPolicy -eq 'RESTART_ALLOWED') "dev policy=$($d.service.restartPolicy)"
    Assert ($d.service.restartCmd -match 'rag_bat_controller_bridge\.py restart --target dev') "dev restartCmd=$($d.service.restartCmd)"
    Assert (@($d.service.pathGlobs).Count -ge 4) "dev pathGlobs=$(@($d.service.pathGlobs).Count)"
    $m = Get-PortService -Id 'meta-display-spring'
    Assert ($m.ok -and $m.service.ports.server -eq 18180 -and [bool]$m.service.requiresExplicitMainIntent) 'main explicit intent flag missing'
}

Write-Output "RESULT pass=$script:pass fail=$script:fail"
if ($script:fail -gt 0) { exit 1 } else { exit 0 }
