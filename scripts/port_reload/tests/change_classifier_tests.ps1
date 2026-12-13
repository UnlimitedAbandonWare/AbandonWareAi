#requires -Version 5.1
# change_classifier_tests.ps1 - prl-03 lane (D03), PORT-AWARE-RELOAD-CONTRACT section 3.
# Offline unit tests for Get-ChangeImpact. No ports, no servers, no Gradle, no git.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$clfPath = [IO.Path]::GetFullPath((Join-Path $here '..\ChangeClassifier.ps1'))
$root = [IO.Path]::GetFullPath((Join-Path $here '..\..\..'))

$dotSourced = $false
$dotErr = ''
try { . $clfPath; $dotSourced = $true } catch { $dotErr = $_.Exception.Message }

$script:Pass = 0; $script:Fail = 0; $script:Skip = 0
function Check([string]$name, [bool]$cond, [string]$detail) {
    if ($cond) { $script:Pass++; Write-Output ("PASS {0}" -f $name) }
    else { $script:Fail++; Write-Output ("FAIL {0} :: {1}" -f $name, $detail) }
}
function Has-All($actual, [string[]]$want) {
    foreach ($w in $want) { if (@($actual) -notcontains $w) { return $false } }
    return $true
}

# case shape: name, paths, tier, svc(@), ownerSvc(@), restart(@), lanes(@), holdMatch($null|regex), target(''|'dev'|'main'), allowMain(bool), ignoredMin(int), reasonMatch($null|regex), registry($null|obj), skipIfNoRegistry(switch)
function Run-Case($c) {
    if (-not $dotSourced) { Check $c.name $false ("dot-source failed: " + $dotErr); return }
    if ($c.skipIfNoRegistry -and $null -eq $script:RealRegistry) { $script:Skip++; Write-Output ("SKIP {0} (registry unavailable)" -f $c.name); return }
    $reg = $c.registry
    if ($c.useRealRegistry) { $reg = $script:RealRegistry }
    try {
        $r = $null
        $callArgs = @{ Paths = $c.paths }
        if ($null -ne $reg) { $callArgs.Registry = $reg }
        if ($c.target) { $callArgs.Target = [string]$c.target }
        if ($c.allowMain) { $callArgs.AllowMainRestart = $true }
        $r = Get-ChangeImpact @callArgs
    } catch { Check $c.name $false ("threw: " + $_.Exception.Message); return }
    if ($null -eq $r) { Check $c.name $false 'returned $null'; return }
    $det = @()
    if ($r.tier -ne $c.tier) { $det += ("tier={0} want={1}" -f $r.tier, $c.tier) }
    if ($c.svc -and -not (Has-All $r.serviceIds $c.svc)) { $det += ("serviceIds=[{0}] missing [{1}]" -f ($r.serviceIds -join ','), ($c.svc -join ',')) }
    if ($c.ownerSvc -and -not (Has-All $r.ownerServiceIds $c.ownerSvc)) { $det += ("ownerServiceIds=[{0}] missing [{1}]" -f ($r.ownerServiceIds -join ','), ($c.ownerSvc -join ',')) }
    if ($null -ne $c.restart) {
        if (-not (Has-All $r.restartServiceIds $c.restart)) { $det += ("restartServiceIds=[{0}] missing [{1}]" -f ($r.restartServiceIds -join ','), ($c.restart -join ',')) }
        if ($c.restart.Count -eq 0 -and @($r.restartServiceIds).Count -ne 0) { $det += ("restartServiceIds=[{0}] want empty" -f ($r.restartServiceIds -join ',')) }
        if ($c.forbidMainRestart -and (@($r.restartServiceIds) -contains 'meta-display-spring')) { $det += 'meta-display-spring must not be in restartServiceIds' }
    }
    if ($null -ne $c.lanes -and -not (Has-All $r.staticLanes $c.lanes)) { $det += ("staticLanes=[{0}] missing [{1}]" -f ($r.staticLanes -join ','), ($c.lanes -join ',')) }
    if ($null -ne $c.ignoredMin -and @($r.ignored).Count -lt $c.ignoredMin) { $det += ("ignored={0} want>={1}" -f @($r.ignored).Count, $c.ignoredMin) }
    if ($c.reasonMatch -and -not (@($r.reasons) -match $c.reasonMatch)) { $det += ("reasons=[{0}] none match /{1}/" -f (($r.reasons) -join ' | '), $c.reasonMatch) }
    if ($c.holdMatch -and -not (@($r.holdReasons) -match $c.holdMatch)) { $det += ("holdReasons=[{0}] none match /{1}/" -f (($r.holdReasons) -join ' | '), $c.holdMatch) }
    Check $c.name ($det.Count -eq 0) ($det -join ' ; ')
}

# mock registry: proves -Registry pathGlobs drive serviceIds/restartServiceIds
$mockReg = [pscustomobject]@{
    services = @(
        [pscustomobject]@{ id='gen-svc';      restartPolicy='RESTART_ALLOWED'; pathGlobs=@('modules\**\*.gen') }
        [pscustomobject]@{ id='vendor-static'; restartPolicy='STATIC_ONLY';     pathGlobs=@('main\resources\static\vendor\**') }
        [pscustomobject]@{ id='frozen-svc';   restartPolicy='NEVER_RESTART';   pathGlobs=@('frozen\**\*.java') }
    )
}

$script:RealRegistry = $null
$regPath = [IO.Path]::GetFullPath((Join-Path $here '..\PortRegistry.ps1'))
if (Test-Path -LiteralPath $regPath) {
    try {
        . $regPath
        $g = Get-PortRegistry
        if ($g.ok) { $script:RealRegistry = $g }
    } catch { $script:RealRegistry = $null }
}

$hex32 = '0123456789abcdef0123456789abcdef'
$absJava = Join-Path $root 'main\java\com\example\lms\service\ChatService.java'
$absStatic = Join-Path $root 'main\resources\static\assets\g2-display\app.js'
$absNext = Join-Path $root 'frontend\package.json'

$cases = @(
    # Default development mode (no -Target => Target='dev', default port 18190, 0 main restarts)
    @{ name='java-rel-spring';            paths=@('main\java\com\example\lms\service\ChatService.java'); tier='SPRING'; svc=@('spring-dev'); ownerSvc=@('meta-display-spring','spring-dev'); restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='java-abs-spring';            paths=@($absJava); tier='SPRING'; svc=@('spring-dev'); ownerSvc=@('meta-display-spring','spring-dev'); restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='java-fwdslash-upper-spring'; paths=@('MAIN/JAVA/COM/EXAMPLE/FOO.JAVA'); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='yaml-app-spring';            paths=@('main\resources\application-llm.yaml'); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='yml-app-fwdslash-spring';    paths=@('main/resources/application-meta-display.yml'); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='properties-spring';          paths=@('main\resources\application.properties'); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='static-js-static';           paths=@('main\resources\static\js\chat-model-picker.js'); tier='STATIC'; svc=@('spring-dev'); restart=@(); lanes=@('spring-dev'); ignoredMin=0 }
    @{ name='g2display-js-static-lane';   paths=@('main\resources\static\assets\g2-display\js\app.js'); tier='STATIC'; svc=@('g2-display-static'); restart=@(); lanes=@('g2-display-static'); ignoredMin=0 }
    @{ name='g2display-css-fwdslash';     paths=@('main/resources/static/assets/g2-display/css/g2.css'); tier='STATIC'; lanes=@('g2-display-static'); restart=@(); ignoredMin=0 }
    @{ name='docs-md-none';               paths=@('docs\agents-rules\PORT-AWARE-RELOAD-CONTRACT.md'); tier='NONE'; restart=@(); ignoredMin=0 }
    @{ name='root-md-none';               paths=@('README.md'); tier='NONE'; restart=@(); ignoredMin=0 }
    @{ name='txt-none';                   paths=@('notes\scratch.txt'); tier='NONE'; restart=@(); ignoredMin=0 }
    @{ name='script-ps1-none';            paths=@('scripts\dev_reload_watch.ps1'); tier='NONE'; restart=@(); ignoredMin=0; reasonMatch='script' }
    @{ name='nested-script-ps1-none';     paths=@('main/resources/tools/scripts/check.ps1'); tier='NONE'; restart=@(); reasonMatch='script-nonruntime' }
    @{ name='next-source-owned-separately'; paths=@('frontend/src/app/page.jsx'); tier='NONE'; restart=@(); reasonMatch='next-owner' }
    @{ name='next-absolute-owned-separately'; paths=@($absNext); tier='NONE'; restart=@(); reasonMatch='next-owner' }
    @{ name='python-worker-owner-required'; paths=@('scripts/rationale_hub/hub_server.py'); tier='NONE'; restart=@(); reasonMatch='python-worker-owner' }
    @{ name='python-node-tools-on-demand'; paths=@('scripts/stack_fit_guard.py','scripts/chat_public_browser_verify.mjs'); tier='NONE'; restart=@(); reasonMatch='script-nonruntime' }
    @{ name='next-plus-spring-static';    paths=@('frontend/src/app/page.jsx','main/resources/static/js/chat.js'); tier='STATIC'; restart=@() }
    @{ name='python-plus-java';           paths=@('scripts/rationale_hub/hub_server.py','main/java/com/example/Foo.java'); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; reasonMatch='python-worker-owner' }
    @{ name='test-dir-java-none';         paths=@('src\test\java\com\example\FooTest.java'); tier='NONE'; restart=@(); ignoredMin=0 }
    @{ name='tests-dir-ps1-none';         paths=@('scripts\port_reload\tests\change_classifier_tests.ps1'); tier='NONE'; restart=@(); ignoredMin=0 }
    @{ name='no-ext-none';                paths=@('LICENSE'); tier='NONE'; restart=@(); ignoredMin=0 }
    @{ name='dir-path-none';              paths=@('main\java\com\example\lms'); tier='NONE'; restart=@(); ignoredMin=0 }
    # ignored bucket
    @{ name='build-ignored';              paths=@('build\generated\Foo.java'); tier='NONE'; ignoredMin=1 }
    @{ name='git-ignored';                paths=@('.git\hooks\pre-commit'); tier='NONE'; ignoredMin=1 }
    @{ name='var-ignored';                paths=@('var\dev-reload\dev-reload.log'); tier='NONE'; ignoredMin=1 }
    @{ name='out-ignored';                paths=@('out\production\Foo.java'); tier='NONE'; ignoredMin=1 }
    @{ name='node-modules-ignored';       paths=@('node_modules\pkg\index.js'); tier='NONE'; ignoredMin=1 }
    @{ name='gradle-cache-ignored';       paths=@('.gradle\caches\modules-2\x.lock'); tier='NONE'; ignoredMin=1 }
    @{ name='project-cache-ignored';      paths=@('project-cache\abc\Foo.java'); tier='NONE'; ignoredMin=1 }
    @{ name='bak-suffix-ignored';         paths=@('scripts\x.ps1.bak'); tier='NONE'; ignoredMin=1 }
    @{ name='bak-dash-ignored';           paths=@('scripts\port_reload\ChangeClassifier.ps1.bak-prl-20261110'); tier='NONE'; ignoredMin=1 }
    @{ name='tmp-class-jar-ignored';      paths=@('a\tmp\x.tmp','a\b\Y.class','a\c\Z.jar'); tier='NONE'; ignoredMin=3 }
    @{ name='all-ignored-none';           paths=@('build\x.java','y.ps1.bak-old'); tier='NONE'; restart=@(); ignoredMin=2 }
    # .apply suffix (dev-reload.log real pattern: <file>.<md5-32hex>.apply)
    @{ name='apply-java-spring';          paths=@("main\java\com\example\Prompt.java.$hex32.apply"); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='apply-yaml-spring';          paths=@("main\resources\application-llm.yaml.$hex32.apply"); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='apply-staticjs-static';      paths=@("main\resources\static\js\chat-model-picker.js.$hex32.apply"); tier='STATIC'; restart=@(); ignoredMin=0 }
    @{ name='apply-upper-spring';         paths=@("MAIN\JAVA\FOO.JAVA.$($hex32.ToUpper()).APPLY"); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='apply-bare-spring';          paths=@('main\java\com\example\X.java.apply'); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    # tier precedence + held unknown/unmapped/outside-root paths (0 automatic restarts!)
    @{ name='mixed-spring-beats-static';  paths=@('main\resources\static\js\a.js','main\java\B.java','docs\x.md'); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0 }
    @{ name='mixed-static-beats-none';    paths=@('docs\x.md','main\resources\static\css\c.css','notes\t.txt'); tier='STATIC'; restart=@(); ignoredMin=0 }
    @{ name='mixed-none-only';            paths=@('docs\x.md','README.md','scripts\z.ps1'); tier='NONE'; restart=@(); ignoredMin=0 }
    @{ name='mixed-ignore-plus-spring';   paths=@('build\x.java','main\java\Y.java'); tier='SPRING'; restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=1 }
    @{ name='unknown-ext-held-no-restart'; paths=@('main\resources\data\schema.avro'); tier='SPRING'; restart=@(); forbidMainRestart=$true; ignoredMin=0; reasonMatch='unknown-ext'; holdMatch='unknown-extension:\.avro' }
    @{ name='map-outside-static-held';    paths=@('main\java\gen\bundle.map'); tier='SPRING'; restart=@(); forbidMainRestart=$true; ignoredMin=0; holdMatch='unknown-extension:\.map' }
    @{ name='badpath-unknown';            paths=@('main\java\bad<name>.java'); tier='UNKNOWN'; restart=@(); ignoredMin=0; reasonMatch='error'; holdMatch='invalid-path' }
    @{ name='empty-paths-none';           paths=@(); tier='NONE'; restart=@(); ignoredMin=0 }
    @{ name='outside-root-held-no-restart'; paths=@('C:\other\place\X.java'); tier='UNKNOWN'; restart=@(); forbidMainRestart=$true; ignoredMin=0; holdMatch='outside-root' }
    @{ name='unmapped-config-held-no-restart'; paths=@('configs\agent-test-model-policy.yaml'); tier='SPRING'; restart=@(); forbidMainRestart=$true; holdMatch='unmapped-path:configs\\agent-test-model-policy\.yaml'; useRealRegistry=$true; skipIfNoRegistry=$true }
    @{ name='prod-release-artifact-protected'; paths=@('run\g2-runtime\releases\boot-c31807ff610861f4cb59\app.jar'); tier='UNKNOWN'; restart=@(); forbidMainRestart=$true; holdMatch='production-artifact-protected' }
    # -Registry provided: pathGlobs drive serviceIds (D01 shape)
    @{ name='reg-custom-restart';         paths=@('modules\m1\driver.gen'); tier='SPRING'; svc=@('gen-svc'); restart=@('gen-svc'); lanes=@(); ignoredMin=0; registry=$mockReg }
    @{ name='reg-static-only-lane';       paths=@('main\resources\static\vendor\lib.js'); tier='STATIC'; svc=@('vendor-static'); restart=@(); lanes=@('vendor-static'); ignoredMin=0; registry=$mockReg }
    @{ name='reg-never-restart';          paths=@('frozen\core\Keep.java'); tier='SPRING'; svc=@('frozen-svc'); restart=@(); lanes=@(); ignoredMin=0; registry=$mockReg }
    @{ name='reg-real-java-default-dev';  paths=@('main\java\com\example\lms\Foo.java'); tier='SPRING'; svc=@('spring-dev'); ownerSvc=@('meta-display-spring','spring-dev'); restart=@('spring-dev'); forbidMainRestart=$true; lanes=@(); ignoredMin=0; useRealRegistry=$true; skipIfNoRegistry=$true }
    @{ name='reg-real-g2-static';         paths=@($absStatic); tier='STATIC'; svc=@('g2-display-static'); restart=@(); lanes=@('g2-display-static'); ignoredMin=0; useRealRegistry=$true; skipIfNoRegistry=$true }
    @{ name='reg-real-chat-and-meta-static'; paths=@('main\resources\static\js\chat.js','main\resources\static\assets\display\meta\index.html','main\resources\static\assets\g2-connect\index.html'); tier='STATIC'; svc=@('spring-dev','meta-display-static','g2-connect-static'); restart=@(); forbidMainRestart=$true; lanes=@('spring-dev','meta-display-static','g2-connect-static'); useRealRegistry=$true; skipIfNoRegistry=$true }
    # Explicit main mode preservation + hold-blocking under explicit main intent
    @{ name='explicit-main-authorized-java'; paths=@('main\java\com\example\lms\Foo.java'); tier='SPRING'; svc=@('meta-display-spring'); ownerSvc=@('meta-display-spring','spring-dev'); restart=@('meta-display-spring'); target='main'; allowMain=$true; useRealRegistry=$true; skipIfNoRegistry=$true }
    @{ name='explicit-main-without-allow-flag-held'; paths=@('main\java\com\example\lms\Foo.java'); tier='SPRING'; svc=@('meta-display-spring'); restart=@(); forbidMainRestart=$true; target='main'; allowMain=$false; holdMatch='main-restart-authorization-required'; useRealRegistry=$true; skipIfNoRegistry=$true }
    @{ name='explicit-main-outside-root-still-blocked'; paths=@('C:\other\place\X.java'); tier='UNKNOWN'; restart=@(); forbidMainRestart=$true; target='main'; allowMain=$true; holdMatch='outside-root'; useRealRegistry=$true; skipIfNoRegistry=$true }
    @{ name='explicit-main-unmapped-config-still-blocked'; paths=@('configs\agent-test-model-policy.yaml'); tier='SPRING'; restart=@(); forbidMainRestart=$true; target='main'; allowMain=$true; holdMatch='unmapped-path'; useRealRegistry=$true; skipIfNoRegistry=$true }
    @{ name='explicit-main-mixed-outside-blocks-main'; paths=@('main\java\com\example\lms\Foo.java','C:\other\place\X.java'); tier='SPRING'; restart=@(); forbidMainRestart=$true; target='main'; allowMain=$true; holdMatch='main-restart-blocked-by-held-paths'; useRealRegistry=$true; skipIfNoRegistry=$true }
)

foreach ($c in $cases) { Run-Case $c }

Write-Output ("RESULT pass={0} fail={1} skip={2} total={3}" -f $script:Pass, $script:Fail, $script:Skip, $cases.Count)
if ($script:Fail -gt 0) { exit 1 }
exit 0
