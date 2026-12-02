# demo-1 두 번째 검증 인스턴스 (Grok Bot 2026-10-11)
# 메인 18180과 같은 클래스패스·프로필(local,meta-display)로 18190~18199 빈 포트에 띄운다.
# 원인: 세션마다 만든 임시 런처가 meta-display 프로필을 빼서 chatgpt_oauth 카탈로그 없음(backend_unavailable)·PROTO_OPEN false(Neo4j 403).
# 사용: -Action start [-MainPort 18180] | status | stop -Port 1819x
param([ValidateSet('start','status','stop')][string]$Action='start',[int]$MainPort=18180,[int]$Port=0,[switch]$IsolatedMemory)
$ErrorActionPreference='Stop'
$root='C:\AbandonWare\demo-1\demo-1\src'; $dir=Join-Path $root 'var\second-instance'; New-Item -ItemType Directory -Force $dir | Out-Null
function Listening($p){ [bool](Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) }
function Set-SecondRuntimeOptions([string]$Arguments, [int]$InstancePort, [string]$RunId, [bool]$UseMemory=$false) {
  if($InstancePort -lt 18190 -or $InstancePort -gt 18197){throw 'second-instance-port-refused'}
  $keys='server\.port|management\.server\.port|netty\.port|awx\.runtime\.run-id|awx\.runtime\.role|server\.address|management\.server\.address|local-llm\.enabled|local-llm\.autostart|dev\.reload\.watch\.enabled'
  if($UseMemory){$keys+='|spring\.datasource\.url'}
  $clean=$Arguments -replace ('(?:^|\s)"?--(?:'+$keys+')=(?:"[^"]*"|\S+)'),''
  $memory=if($UseMemory){" --spring.datasource.url=jdbc:h2:mem:$RunId;MODE=MariaDB;DB_CLOSE_DELAY=-1;DATABASE_TO_UPPER=false"}else{''}
  return $clean.Trim()+" --server.port=$InstancePort --management.server.port=$($InstancePort+1) --netty.port=$($InstancePort+2) --awx.runtime.run-id=$RunId --awx.runtime.role=verify --server.address=127.0.0.1 --management.server.address=127.0.0.1 --local-llm.enabled=false --local-llm.autostart=false --dev.reload.watch.enabled=false"+$memory
}
function Remove-SecondSnapshot($RunDirectory, [int]$InstancePort) {
  if($InstancePort -lt 18190 -or $InstancePort -gt 18197){ throw 'second-instance-port-refused' }
  $base=[IO.Path]::GetFullPath($RunDirectory).TrimEnd('\')
  $snap=[IO.Path]::GetFullPath((Join-Path $base "db-$InstancePort"))
  if(-not $snap.StartsWith($base+'\',[StringComparison]::OrdinalIgnoreCase)){ throw 'snapshot-path-refused' }
  if(Test-Path -LiteralPath $snap){
    if((Get-Item -LiteralPath $snap).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'snapshot-link-refused'}
    Remove-Item -LiteralPath $snap -Recurse -Force
  }
}
function Stop-SecondInstance($RunDirectory, [int]$InstancePort) {
  if($InstancePort -lt 18190 -or $InstancePort -gt 18197){throw 'second-instance-port-refused'}
  $receipt=Join-Path $RunDirectory "$InstancePort.runtime.json"
  if(-not(Test-Path -LiteralPath $receipt)){throw 'second-instance-owner-evidence-needed'}
  $owned=Get-Content -LiteralPath $receipt -Raw|ConvertFrom-Json
  $process=Get-CimInstance Win32_Process -Filter "ProcessId=$($owned.pid)"
  if($process){
    if($process.ExecutablePath -ne $owned.executable -or $process.CreationDate.ToUniversalTime() -ne ([datetime]$owned.startedUtc).ToUniversalTime() -or $process.CommandLine -notmatch [regex]::Escape("--awx.runtime.run-id=$($owned.runId)")){throw 'second-instance-owner-mismatch'}
    Stop-Process -Id $owned.pid -Force
    for($j=0;$j -lt 20 -and (Listening $InstancePort);$j++){Start-Sleep -Milliseconds 250}
  }
  if(Listening $InstancePort){throw 'second-instance-port-still-open'}
  Remove-SecondSnapshot $RunDirectory $InstancePort
  Remove-Item -LiteralPath $receipt -Force
  $pidFile=Join-Path $RunDirectory "$InstancePort.pid"
  if(Test-Path -LiteralPath $pidFile){Remove-Item -LiteralPath $pidFile -Force}
}
if($Action -eq 'status'){ Get-ChildItem $dir -Filter '*.pid' | % { $pp=[int]$_.BaseName; $id=[int](Get-Content $_.FullName); "port=$pp pid=$id alive=$([bool](Get-Process -Id $id -ErrorAction SilentlyContinue)) listen=$(Listening $pp)" }; return }
if($Action -eq 'stop'){ Stop-SecondInstance $dir $Port; "stopped port=$Port listen=$(Listening $Port) snapshotCleaned=True"; return }
$mainPid=(Get-NetTCPConnection -LocalPort $MainPort -State Listen -ErrorAction Stop | Select -First 1).OwningProcess
$cmd=(Get-CimInstance Win32_Process -Filter "ProcessId=$mainPid").CommandLine
if($cmd -notmatch 'spring\.profiles\.active=\S*meta-display'){ throw "main profile lacks meta-display" }
if($Port -eq 0){ $Port=(18190..18197 | ? { -not (Listening $_) -and -not (Listening ($_+1)) -and -not (Listening ($_+2)) } | Select -First 1) }
if(-not $Port){ throw 'no free port in 18190..18199' }
if($Port -lt 18190 -or $Port -gt 18197 -or (Listening $Port) -or (Listening ($Port+1)) -or (Listening ($Port+2))){throw 'second-instance-port-refused'}
$exe=(Get-CimInstance Win32_Process -Filter "ProcessId=$mainPid").ExecutablePath
$args2=$cmd.Substring($cmd.IndexOf($exe)+$exe.Length).Trim().TrimStart('"').Trim()
$runId="second-$Port-$([guid]::NewGuid().ToString('N'))"
$args2=Set-SecondRuntimeOptions $args2 $Port $runId $IsolatedMemory.IsPresent
# .env.shared -> .env 순서로 프로세스 env에 적재(값 출력 금지, 이미 있는 env는 유지)
foreach($ef in @('.env.shared','.env')){ $fp=Join-Path $root $ef; if(Test-Path $fp -PathType Leaf){ foreach($ln in Get-Content $fp -Encoding utf8){ if($ln -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$'){ $k=$Matches[1]; $v=$Matches[2].Trim().Trim('"').Trim("'"); if(-not [Environment]::GetEnvironmentVariable($k)){ [Environment]::SetEnvironmentVariable($k,$v) } } } } }
# local-llm disabled on second instances -> local OpenAI-compat utility beans (chat/fast/explore/
# high/judge/coder/mini/vision) would hang on the dead 11434 endpoint. Point the whole compat layer
# at the API endpoint only when the operator has not already supplied an override.
if([Environment]::GetEnvironmentVariable('OPENAI_API_KEY')){
  if(-not [Environment]::GetEnvironmentVariable('LLM_API_KEY')){ [Environment]::SetEnvironmentVariable('LLM_API_KEY',[Environment]::GetEnvironmentVariable('OPENAI_API_KEY')) }
  foreach($kv in @{ 'LLM_BASE_URL'='https://api.openai.com/v1'; 'LLM_HIGH_BASE_URL'='https://api.openai.com/v1';
    'LLM_CHAT_MODEL'='gpt-4o-mini'; 'LLM_HIGH_MODEL'='gpt-4o-mini'; 'LLM_JUDGE_MODEL'='gpt-4o-mini';
    'LLM_CODER_MODEL'='gpt-4o-mini'; 'LLM_MINI_MODEL'='gpt-4o-mini'; 'LLM_FAST_MODEL'='gpt-4o-mini';
    'LLM_EXPLORE_MODEL'='gpt-4o-mini'; 'LLM_VISION_MODEL'='gpt-4o-mini' }.GetEnumerator()){
    if(-not [Environment]::GetEnvironmentVariable($kv.Key)){ [Environment]::SetEnvironmentVariable($kv.Key,$kv.Value) }
  }
  foreach($kv in @{ 'LLM_PROVIDER_GUARD_ALLOW_PRIVATE_REMOTE'='true'; 'LLM_PROVIDER_GUARD_ALLOWED_HOSTS'='api.openai.com' }.GetEnumerator()){
    if(-not [Environment]::GetEnvironmentVariable($kv.Key)){ [Environment]::SetEnvironmentVariable($kv.Key,$kv.Value) }
  }
}
# H2 파일 DB 잠금 회피: 메인이 쓰는 jdbc:h2:file DB는 공유 불가(Database may be already in use) -> 포트별 스냅샷 사본으로 교체
$u=[Environment]::GetEnvironmentVariable('LMS_DB_URL')
if(-not $IsolatedMemory -and $u -and $u -match 'jdbc:h2:file:([^;]+)'){ $src=$Matches[1]; $snap=Join-Path $dir "db-$Port"; New-Item -ItemType Directory -Force $snap | Out-Null
  $leaf=Split-Path $src -Leaf; $srcDir=Split-Path $src -Parent; if(-not [IO.Path]::IsPathRooted($srcDir)){ $srcDir=Join-Path $root $srcDir }
  Get-ChildItem $srcDir -Filter "$leaf.*" -ErrorAction SilentlyContinue | ? { $_.Extension -ne '.lock' -and $_.Name -notlike '*.lock.db' } | % { Copy-Item $_.FullName (Join-Path $snap $_.Name) -Force }
  $dst=(Join-Path $snap $leaf) -replace '\\','/'; [Environment]::SetEnvironmentVariable('LMS_DB_URL',($u -replace [regex]::Escape($src),$dst)); "db=snapshot $snap" }
# [fixloop-2105] keep second instances on the same heap policy as the 18180 main:
# the cloned command line carries no env, so re-assert JAVA_TOOL_OPTIONS -Xmx12g
# unless an operator -Xmx already exists (never invent -Xms).
$jtoPrior=[Environment]::GetEnvironmentVariable('JAVA_TOOL_OPTIONS','Process')
$jdkPrior=[Environment]::GetEnvironmentVariable('JDK_JAVA_OPTIONS','Process')
if(($jtoPrior -notmatch '(?:^|\s)-Xmx') -and ($jdkPrior -notmatch '(?:^|\s)-Xmx')){ [Environment]::SetEnvironmentVariable('JAVA_TOOL_OPTIONS',('-Xmx12g '+[string]$jtoPrior).Trim(),'Process'); "heap=JAVA_TOOL_OPTIONS -Xmx12g applied" } else { "heap=operator -Xmx preserved" }
$log=Join-Path $dir "$Port.log"
$p=Start-Process -FilePath $exe -ArgumentList $args2 -WorkingDirectory $root -RedirectStandardOutput $log -RedirectStandardError "$log.err" -WindowStyle Hidden -PassThru
$process=Get-CimInstance Win32_Process -Filter "ProcessId=$($p.Id)"
@{pid=$p.Id;executable=$exe;startedUtc=$process.CreationDate.ToUniversalTime().ToString('o');runId=$runId}|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $dir "$Port.runtime.json") -Encoding UTF8
$p.Id | Set-Content (Join-Path $dir "$Port.pid")
$ok=$false; for($i=0;$i -lt 120;$i++){ Start-Sleep 2; if($p.HasExited){break}; if(Listening $Port){$ok=$true;break} }
"port=$Port pid=$($p.Id) up=$ok log=$log"
if(-not $ok){Stop-SecondInstance $dir $Port; exit 1}
