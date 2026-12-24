# 격리 검사. 실제 예약 서비스와 작업자는 호출하지 않는다.
[CmdletBinding()]
param([switch]$Before)
$ErrorActionPreference = 'Stop'
$installer = Join-Path $PSScriptRoot 'install_vibe_chat_autorefresh_task.ps1'
$name = 'AWX-Chat-Source-Refresh'
$dir = Join-Path ([IO.Path]::GetTempPath()) ('awx chat ' + [guid]::NewGuid().ToString('N'))
$mockScripts = Join-Path $dir 'scripts'
$worker = Join-Path $mockScripts 'vibe_chat_autorefresh.py'
$entry = Join-Path $mockScripts 'windowless_task.py'
$helper = Join-Path $mockScripts 'owned_windows_process.py'
$child = Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent\venv\Scripts\pythonw.exe'
$gui = Join-Path $env:APPDATA 'uv\python\cpython-3.11.15-windows-x86_64-none\pythonw.exe'
$wrapped = '-I -S -B "{0}" "{1}" -B "{2}" tick' -f $entry,$child,$worker
$mySid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$box = @{changes=0; init=0; passed=0}

function Get-ScheduledTask {
    [CmdletBinding()] param($TaskPath,$TaskName)
    if ($TaskPath -ne '\' -or $TaskName -ne 'AWX-Chat-Source-Refresh') { throw 'unexpected-target' }
    if ($box.denied) { Write-Error 'mock-access-denied' -Category PermissionDenied; return }
    return $box.fake
}
function Register-ScheduledTask { $box.changes++; throw 'mock-register' }
function Set-ScheduledTask { $box.changes++; throw 'mock-set' }
function Unregister-ScheduledTask { $box.changes++; throw 'mock-unregister' }
function Start-ScheduledTask { $box.changes++; throw 'mock-start' }
function New-ScheduledTaskAction { $box.changes++; throw 'mock-create' }
function Invoke-FakePython { $box.init++; $global:LASTEXITCODE=0 }
function Get-Command {
    [CmdletBinding()] param([string]$Name)
    if ($Name -eq 'python.exe') { return [pscustomobject]@{Source='Invoke-FakePython'} }
    if ($Name -eq 'pythonw.exe') { return [pscustomobject]@{Source=$child} }
    throw 'unexpected-command'
}

function Test-ChatCase([string]$Id,[string]$Expect,[scriptblock]$Alter,[hashtable]$Options=@{}) {
    $box.denied=$false
    $box.init=0
    $box.changes=0
    $a=[pscustomobject]@{Execute=$gui;Arguments=$wrapped;WorkingDirectory=$dir.Replace('\','/')}
    $t=[pscustomobject]@{
        TaskName='AWX-Chat-Source-Refresh';TaskPath='\';Actions=@($a)
        Principal=[pscustomobject]@{RunLevel='Limited';LogonType='Interactive';UserId=$mySid}
        Settings=[pscustomobject]@{MultipleInstances='IgnoreNew';ExecutionTimeLimit='PT45M'}
        Triggers=@([pscustomobject]@{Repetition=[pscustomobject]@{Interval='PT1M'}})
    }
    & $Alter $t $a
    $box.fake=$t
    $text=''
    $rc=-1
    try {
        $text=(& $installer -Root $dir @Options 2>&1 | Out-String)
        $rc=$LASTEXITCODE
    } catch { $text=$_.Exception.Message }
    $result=if ($box.changes) {'WRITE'} elseif ($box.init) {'INIT'} elseif ($text -match 'LOOKUP_FAILED') {'DENIED'}
        elseif ($text -match 'foreign identity|unexpected existing task identity' -or $rc -eq 3) {'REFUSED'}
        elseif ($rc -eq 0 -and $text -match 'WINDOWLESS') {'GUI'}
        elseif ($rc -eq 0 -and $text -match 'matching task present') {'LEGACY'} else {'UNKNOWN'}
    if ($result -ne $Expect) { throw "$Id expected=$Expect actual=$result rc=$rc" }
    $box.passed++
    Write-Output "$Id=$result"
}

try {
    [void][IO.Directory]::CreateDirectory($mockScripts)
    foreach ($p in @($entry,$worker,$helper)) { [IO.File]::WriteAllText($p,'raise SystemExit(92)') }
    Test-ChatCase 'legacy' 'LEGACY' {param($t,$a) $a.Execute=$child;$a.Arguments='-B "{0}" tick' -f $worker} @{WhatIf=$true}
    if ($Before) {
        Test-ChatCase 'old-gui' 'REFUSED' {} @{WhatIf=$true}
        Test-ChatCase 'old-denied' 'WRITE' {$box.denied=$true}
    } else {
        Test-ChatCase 'gui-whatif' 'GUI' {} @{WhatIf=$true}
        Test-ChatCase 'gui-confirm' 'GUI' {}
        Test-ChatCase 'lookup-denied' 'DENIED' {$box.denied=$true}
        Test-ChatCase 'sid' 'REFUSED' {param($t,$a) $t.Principal.UserId='S-1-5-18'} @{WhatIf=$true}
        Test-ChatCase 'extra' 'REFUSED' {param($t,$a) $a.Arguments+=' --force'} @{WhatIf=$true}
        Test-ChatCase 'verb' 'REFUSED' {param($t,$a) $a.Arguments=$wrapped.Replace(' tick',' wake')} @{WhatIf=$true}
        Test-ChatCase 'wrong-child' 'REFUSED' {param($t,$a) $a.Arguments=$wrapped.Replace('pythonw.exe','python.exe')} @{WhatIf=$true}
        Test-ChatCase 'exe' 'REFUSED' {param($t,$a) $a.Execute=$child} @{WhatIf=$true}
        Test-ChatCase 'cwd' 'REFUSED' {param($t,$a) $a.WorkingDirectory=$mockScripts} @{WhatIf=$true}
        Test-ChatCase 'principal' 'REFUSED' {param($t,$a) $t.Principal.RunLevel='Highest'} @{WhatIf=$true}
        Test-ChatCase 'multiple' 'REFUSED' {param($t,$a) $t.Actions=@($a,$a)} @{WhatIf=$true}
        Test-ChatCase 'interval' 'REFUSED' {param($t,$a) $t.Triggers[0].Repetition.Interval='PT5M'} @{WhatIf=$true}
        Test-ChatCase 'policy' 'REFUSED' {param($t,$a) $t.Settings.MultipleInstances='Parallel'} @{WhatIf=$true}
        Test-ChatCase 'other-worker' 'REFUSED' {param($t,$a) $a.Arguments=$wrapped.Replace('vibe_chat_autorefresh.py','preview_runtime.py')} @{WhatIf=$true}
        Test-ChatCase 'uninstall' 'REFUSED' {} @{Uninstall=$true;WhatIf=$true}
    }
    # 부팅 설치기에서 목록을 구성하는 순수 함수만 꺼내 확인한다.
    $ast=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'install_post_boot_task.ps1'),[ref]$null,[ref]$null)
    $spec=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-PbtAuditTargetSpecs'},$true)
    if (!$spec -or $spec.Body.Find({param($n) $n -is [System.Management.Automation.Language.CommandAst]},$true)) { throw 'nonliteral-audit-specs' }
    $names=@(& $spec.Body.GetScriptBlock() | ForEach-Object { $_.name })
    if ($name -in $names -or 'AWX-PostBootRecovery' -notin $names) { throw 'watchdog-overlap' }
    "passed=$($box.passed) watchdogTargets=$($names.Count) chatInWatchdog=False"
} finally {
    foreach($p in @($entry,$worker,$helper)){if([IO.File]::Exists($p)){[IO.File]::Delete($p)}}
    if ([IO.Directory]::Exists($mockScripts)) { [IO.Directory]::Delete($mockScripts,$false) }
    if ([IO.Directory]::Exists($dir)) { [IO.Directory]::Delete($dir,$false) }
}
