# Isolated Even quality instance. No builds, .env loading, or main-JVM mutation.
[CmdletBinding()]
param(
    [ValidateSet('plan','prepare','start','status','stop')][string]$Action='plan',
    [ValidateSet('before','after')][string]$Label='after',
    [string[]]$Props=@(),
    [switch]$IsolatedMemory=$true,
    [switch]$LiveAuthorized,
    [switch]$NoReseed,
    [string]$CredentialsPath='var\g2-owner-test\credentials.json',
    [ValidateRange(0,300)][int]$WaitS1Seconds=0,
    [ValidateRange(1,300)][int]$HealthTimeoutSeconds=180
)
$ErrorActionPreference='Stop'
$root=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$runDir=Join-Path $root 'var\even3-quality\instance'
$receiptPath=Join-Path $runDir '18190.runtime.json'
$utf8=[Text.UTF8Encoding]::new($false)

function Write-JsonFile([string]$Path, $Value) {
    [IO.File]::WriteAllText($Path,($Value|ConvertTo-Json -Depth 8),$utf8)
}
function Listening([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}
function Assert-PlainPath([string]$Path) {
    $item=[IO.Path]::GetFullPath($Path)
    if(-not $item.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'test-path-outside-root'}
    while($item -and $item.Length -ge $root.Length){
        if((Test-Path -LiteralPath $item) -and ((Get-Item -LiteralPath $item).Attributes -band [IO.FileAttributes]::ReparsePoint)){throw 'test-path-link-refused'}
        $item=Split-Path $item -Parent
    }
}
function Stop-Owned {
    if(-not(Test-Path -LiteralPath $receiptPath)){throw 'test-instance-owner-evidence-needed'}
    $owned=Get-Content -LiteralPath $receiptPath -Raw -Encoding UTF8|ConvertFrom-Json
    if($owned.port -ne 18190 -or $owned.root -ne $root -or $owned.runId -notmatch '^even3-quality-[a-f0-9]{32}$'){throw 'test-instance-receipt-refused'}
    $proc=Get-CimInstance Win32_Process -Filter "ProcessId=$($owned.pid)"
    if($proc){
        if($proc.ExecutablePath -ne $owned.executable -or
            $proc.CreationDate.ToUniversalTime() -ne ([datetime]$owned.startedUtc).ToUniversalTime() -or
            $proc.CommandLine -notmatch [regex]::Escape("--awx.runtime.run-id=$($owned.runId)")){
            throw 'test-instance-owner-mismatch'
        }
        Stop-Process -Id $owned.pid -Force
        for($i=0;$i -lt 40 -and (Get-Process -Id $owned.pid -ErrorAction SilentlyContinue);$i++){Start-Sleep -Milliseconds 250}
        if(Get-Process -Id $owned.pid -ErrorAction SilentlyContinue){throw 'test-instance-stop-unconfirmed'}
    }
    if((Listening 18190) -or (Listening 18191) -or (Listening 18192)){throw 'test-instance-port-still-open'}
    Remove-Item -LiteralPath $receiptPath -Force
}
function Get-AgentOptions {
    $options=[ordered]@{}
    foreach($property in @($Props | ForEach-Object {$_ -split ';'})){
        $value=$property -replace '^--',''
        if($value -notmatch '^awx\.g2\.agent\.(?:model|(?:cli|memory)\.[a-z0-9.-]+)=[A-Za-z0-9_.,/\\:-]*$'){
            throw 'test-agent-property-refused'
        }
        $equals=$value.IndexOf('=')
        $options[$value.Substring(0,$equals)]=$value.Substring($equals+1)
    }
    # Apply fixed baseline values last so a label cannot misrepresent its mode.
    if($Label -eq 'before'){
        $options['awx.g2.agent.cli.enabled']='false'
        $options['awx.g2.agent.memory.enabled']='false'
        $options['awx.g2.agent.model']=''
    }
    # Spring joins duplicate command-line values; emit each property exactly once.
    return @($options.Keys | ForEach-Object {'--'+$_+'='+$options[$_]})
}

try {
    Assert-PlainPath $runDir
    Assert-PlainPath $receiptPath
    Assert-PlainPath (Join-Path $root $CredentialsPath)
    $credentialsFile=$CredentialsPath -replace '\\','/'
    $agentOptions=@(Get-AgentOptions)
    if(-not $IsolatedMemory){throw 'in-memory-database-required'}
    if($Action -eq 'plan'){
        @{schemaVersion='awx.even3.instance-plan.v1';label=$Label;ports=@(18190,18191,18192);
            isolatedMemory=$true;props=$agentOptions;credentialsFile=$credentialsFile;
            trustedHeaders=@{Host='abandonwareai.kro.kr';'X-Forwarded-Host'='abandonwareai.kro.kr';
                'X-Forwarded-Proto'='https';'X-Forwarded-For'='203.0.113.10'};status='NOT_RUN'}|ConvertTo-Json -Depth 5 -Compress
        exit 0
    }
    if($Action -eq 'status'){
        $identity=$false;$runId=$null
        if(Test-Path -LiteralPath $receiptPath){
            $saved=Get-Content -LiteralPath $receiptPath -Raw -Encoding UTF8|ConvertFrom-Json
            $proc=Get-CimInstance Win32_Process -Filter "ProcessId=$($saved.pid)"
            $identity=$proc -and $saved.root -eq $root -and $saved.port -eq 18190 -and
                $proc.ExecutablePath -eq $saved.executable -and
                $proc.CreationDate.ToUniversalTime() -eq ([datetime]$saved.startedUtc).ToUniversalTime() -and
                $proc.CommandLine -match [regex]::Escape("--awx.runtime.run-id=$($saved.runId)")
            if($identity){$runId=$saved.runId}
        }
        @{schemaVersion='awx.even3.instance-status.v1';hasReceipt=(Test-Path -LiteralPath $receiptPath);
            listening=(Listening 18190);identityMatch=[bool]$identity;runId=$runId}|ConvertTo-Json -Compress
        exit 0
    }
    if($Action -eq 'stop'){Stop-Owned;@{status='STOPPED';port=18190}|ConvertTo-Json -Compress;exit 0}
    if((Listening 18190) -or (Listening 18191) -or (Listening 18192) -or (Test-Path -LiteralPath $receiptPath)){
        throw 'test-ports-or-receipt-in-use'
    }
    if($Action -eq 'start'){
        if(-not $LiveAuthorized){throw 'grok-go-required'}
        $s1=Join-Path $root 'var\codex-briefs\even3-0645\out\S1-token.md'
        $deadline=[datetime]::UtcNow.AddSeconds($WaitS1Seconds)
        do {
            $ready=(Test-Path -LiteralPath $s1) -and ((Get-Content -LiteralPath $s1 -Raw -Encoding UTF8) -match '(?m)^RESULT:\s*(?:PASS|PARTIAL)\b')
            if($ready -or [datetime]::UtcNow -ge $deadline){break}
            Start-Sleep -Seconds 2
        } while($true)
        if(-not $ready){throw 'S1-persistence-and-18190-transport-NOT_RUN'}
    }
    if($NoReseed){
        # Reuse the existing hashed credential snapshot; never rewrite it here.
        if(-not(Test-Path -LiteralPath (Join-Path $root $CredentialsPath))){throw 'test-credentials-missing'}
        if($Action -eq 'prepare'){
            @{schemaVersion='awx.even3.instance-prepare.v1';status='REUSED';credentialsFile=$credentialsFile}|ConvertTo-Json -Compress
            exit 0
        }
    } else {
        $seed=& python -B (Join-Path $PSScriptRoot 'run_harness.py') --seed-file (Join-Path $root $CredentialsPath)
        if($LASTEXITCODE -ne 0){throw 'test-seed-failed'}
        if($Action -eq 'prepare'){$seed;exit 0}
    }
    # Clone the current compiled classpath/profile, as start_second_instance.ps1 does.
    # Only inherited process environment is used; secret files are never loaded here.
    $mainPid=(Get-NetTCPConnection -LocalPort 18180 -State Listen|Select-Object -First 1).OwningProcess
    $main=Get-CimInstance Win32_Process -Filter "ProcessId=$mainPid"
    if(-not $main -or $main.CommandLine -notmatch [regex]::Escape($root) -or
        $main.CommandLine -notmatch 'spring\.profiles\.active=\S*meta-display'){throw 'main-build-identity-unconfirmed'}
    $arguments=$main.CommandLine -replace '^\s*(?:"[^"]+"|\S+)\s*',''
    $keys='server\.port|management\.server\.port|netty\.port|awx\.runtime\.run-id|awx\.runtime\.role|server\.address|management\.server\.address|spring\.datasource\.url|local-llm\.enabled|local-llm\.autostart|dev\.reload\.watch\.enabled|awx\.g2\.owner\.(?:persist|credentials-file)|logging\.file\.name|awx\.g2\.agent\.[a-z0-9.-]+'
    $arguments=($arguments -replace ('(?:^|\s)"?--(?:'+$keys+')=(?:"[^"]*"|\S*)'), '').Trim()
    $runId='even3-quality-'+[guid]::NewGuid().ToString('N')
    New-Item -ItemType Directory -Path $runDir -Force|Out-Null
    $stdout=Join-Path $runDir ($runId+'.out.log')
    $stderr=Join-Path $runDir ($runId+'.err.log')
    $springLog=(Join-Path $runDir ($runId+'.spring.log')) -replace '\\','/'
    $fixed=@('--server.port=18190','--management.server.port=18191','--netty.port=18192',
        '--server.address=127.0.0.1','--management.server.address=127.0.0.1',
        '--local-llm.enabled=false','--local-llm.autostart=false','--dev.reload.watch.enabled=false',
        '--awx.g2.owner.persist=true',('--awx.g2.owner.credentials-file='+$credentialsFile),
        '--awx.runtime.role=verify',"--awx.runtime.run-id=$runId",('"--logging.file.name='+$springLog+'"'),
        ('"--spring.datasource.url=jdbc:h2:mem:'+($runId -replace '-','')+';MODE=MariaDB;DB_CLOSE_DELAY=-1;DATABASE_TO_UPPER=false"'))
    $arguments+=' '+(($fixed+$agentOptions) -join ' ')
    $child=Start-Process -FilePath $main.ExecutablePath -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    # Retain the owned Process handle if receipt creation fails before Stop-Owned is usable.
    try {
        $owned=Get-CimInstance Win32_Process -Filter "ProcessId=$($child.Id)"
        if(-not $owned){throw 'test-instance-exited-before-receipt'}
    $receipt=@{schemaVersion='awx.even3.instance.v1';root=$root;port=18190;pid=$child.Id;runId=$runId;
        executable=$main.ExecutablePath;startedUtc=$owned.CreationDate.ToUniversalTime().ToString('o');label=$Label;
        healthy=$false;credentialsFile=$credentialsFile;props=$agentOptions;
        logs=@($stdout,$stderr,(Join-Path $root 'var\g2-agent\failover.ndjson'));healthPath='/actuator/health'}
    Write-JsonFile $receiptPath $receipt
    } catch {
        if(-not $child.HasExited){$child.Kill();[void]$child.WaitForExit(10000)}
        throw
    }
    $deadline=[datetime]::UtcNow.AddSeconds($HealthTimeoutSeconds)
    try {
        do {
            if($child.HasExited){throw 'test-instance-exited'}
            try {
                $health=Invoke-RestMethod -Uri 'http://127.0.0.1:18191/actuator/health' -TimeoutSec 2 -MaximumRedirection 0
                if($health.status -eq 'UP' -and (Listening 18190)){$receipt.healthy=$true;break}
            } catch [System.Net.WebException] {
                # even3: the main app's management health is routinely 503 (optional indicators DOWN) while serving; treat 503 + listening app port as ready.
                if($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 503 -and (Listening 18190)){$receipt.healthy=$true;break}
                if($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -in @(401,403,429)){
                    throw 'test-instance-health-access-denied'
                }
            }
            Start-Sleep -Seconds 2
        } while([datetime]::UtcNow -lt $deadline)
        if(-not $receipt.healthy){throw 'test-instance-health-timeout'}
        Write-JsonFile $receiptPath $receipt
    } catch {Stop-Owned;throw}
    @{schemaVersion='awx.even3.instance-start.v1';status='HEALTHY';port=18190;label=$Label;receipt=$receiptPath}|ConvertTo-Json -Compress
} catch {
    # Fixed reason codes only; never emit JVM command lines, seed data, or exception payloads.
    $reason=if($_.Exception.Message -match '^[A-Za-z0-9_.-]+$'){$_.Exception.Message}else{'test-instance-operation-failed'}
    @{status='NOT_RUN';reason=$reason}|ConvertTo-Json -Compress
    exit 2
}
