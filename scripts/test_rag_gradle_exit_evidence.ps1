param([string]$Root=(Join-Path $PSScriptRoot '..'))
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$Root=[IO.Path]::GetFullPath($Root)
$source=Join-Path $Root 'scripts\chat_ui_vibe_lifecycle.ps1'
$tokens=$null;$parseErrors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($source,[ref]$tokens,[ref]$parseErrors)
if($parseErrors.Count -ne 0){throw 'lifecycle-parse-error'}
$matches=@($ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Invoke-AwxGradleVerification'},$true))
if($matches.Count -ne 1){throw 'verification-function-not-unique'}
$definition=[ScriptBlock]::Create($matches[0].Extent.Text)
. $definition
$allowed=@('Where-Object','Select-Object','Test-Path','New-Item','Start-Process','ConvertTo-AwxRelativePath','Out-Null','Split-Path')
$commands=@($matches[0].FindAll({param($n) $n -is [Management.Automation.Language.CommandAst]},$true))
foreach($command in $commands){if($command.GetCommandName() -notin $allowed){throw 'unexpected-verification-boundary'}}
$script:FakeExitCode=$null
$script:Starts=0;$script:Waits=0;$script:Refreshes=0;$script:DirectoryWrites=0
function Test-Path { param($LiteralPath,$PathType) return $true }
function New-Item { param($ItemType,$Force,$Path) $script:DirectoryWrites++;throw 'real-directory-write-forbidden' }
function ConvertTo-AwxRelativePath { param($Root,$Path) return 'fixture-log' }
function Start-Process {
    param($FilePath,$ArgumentList,$WorkingDirectory,[switch]$PassThru,$RedirectStandardOutput,$RedirectStandardError,$WindowStyle)
    if($FilePath -ne (Join-Path $Root 'gradlew.bat') -or $WorkingDirectory -ne $Root -or $WindowStyle -ne 'Hidden'){throw 'unexpected-launch-contract'}
    $script:Starts++
    $process=[pscustomobject]@{ExitCode=$script:FakeExitCode}
    $process|Add-Member -MemberType ScriptMethod -Name WaitForExit -Value {[void]($script:Waits++)}
    $process|Add-Member -MemberType ScriptMethod -Name Refresh -Value {[void]($script:Refreshes++)}
    return $process
}
$cases=@(
    [pscustomobject]@{Name='int32-zero';Raw=[int]0;Exit=0;Status='verification-passed'},
    [pscustomobject]@{Name='int32-nonzero';Raw=[int]37;Exit=37;Status='verification-failed'},
    [pscustomobject]@{Name='null-unavailable';Raw=$null;Exit=3;Status='verification-launch-failed'},
    [pscustomobject]@{Name='string-zero';Raw='0';Exit=3;Status='verification-launch-failed'},
    [pscustomobject]@{Name='int64-zero';Raw=[long]0;Exit=3;Status='verification-launch-failed'},
    [pscustomobject]@{Name='boolean-false';Raw=$false;Exit=3;Status='verification-launch-failed'},
    [pscustomobject]@{Name='double-zero';Raw=[double]0;Exit=3;Status='verification-launch-failed'},
    [pscustomobject]@{Name='object-invalid';Raw=[pscustomobject]@{Value=0};Exit=3;Status='verification-launch-failed'}
)
$passed=0;$failed=0
foreach($case in $cases){
    $script:FakeExitCode=$case.Raw
    $result=Invoke-AwxGradleVerification -Root $Root -GradlePath (Join-Path $Root 'gradlew.bat') -Tasks @('compileJava') -ProjectCacheDir (Join-Path $Root 'fixture-cache') -OutLog (Join-Path $Root 'fixture-out.log') -ErrLog (Join-Path $Root 'fixture-err.log')
    $ok=($null -ne $result -and $result.exitCode -eq $case.Exit -and $result.status -eq $case.Status)
    if($ok){$passed++;Write-Output ('PASS '+$case.Name)}else{$failed++;Write-Output ('FAIL '+$case.Name+' observedExit='+$result.exitCode+' observedStatus='+$result.status)}
}
if($script:Starts -ne $cases.Count -or $script:Waits -ne $cases.Count -or $script:Refreshes -ne $cases.Count -or $script:DirectoryWrites -ne 0){throw 'fixture-boundary-count-mismatch'}
Write-Output ('RESULT pass='+$passed+' fail='+$failed+' nativeStarts=0 actualBuilds=0 fileWrites=0')
if($failed -gt 0){exit 1}
