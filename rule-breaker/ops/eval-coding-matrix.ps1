[CmdletBinding()]
param(
    [switch]$DryRun,
    [ValidateNotNullOrEmpty()][string[]]$Models = @('hermes4:14b-q5'),
    [ValidateNotNullOrEmpty()][string]$BaselineModel = 'hermes4:14b-q5',
    [ValidateRange(1, 65535)][int]$Port = 11438,
    [ValidateSet(8192, 16384, 32768)][int[]]$CtxStage = @(8192, 16384, 32768),
    [ValidateRange(0, 63)][int]$GpuIndex = 1,
    [ValidateRange(1024, 18000)][int]$VramBudgetMiB = 18000,
    [ValidateRange(0, 262144)][int]$MinPhysicalFreeMB = 4096,
    [ValidateRange(0, 262144)][int]$MinCommitFreeMB = 8192
)

$ErrorActionPreference = 'Stop'
$baseUrl = "http://127.0.0.1:$Port"
$caseIds = @('java-springboot', 'ts-node-api', 'py-ps1-automation')
$metrics = @(
    'testPassRate', 'firstTrySuccessRate', 'unnecessaryRefusals', 'jsonComplianceRate',
    'upperModelCorrections', 'reworkCount', 'totalElapsedSec', 'promptTokPerSec', 'evalTokPerSec',
    'peakVramMiB', 'hostRamAndCommitMB', 'loadSec', 'failureRecoveryCount'
)

function Normalize-OllamaModelName([string]$Name) {
    $parts = $Name -split '/'
    $leaf = $parts[$parts.Length - 1]
    if ($leaf -like '*:*') { return $Name }
    return ($Name + ':latest')
}

function Split-ModelList([string[]]$Values) {
    $names = @()
    foreach ($value in $Values) {
        foreach ($part in ([string]$value -split ',')) {
            $name = $part.Trim()
            if ($name) { $names += $name }
        }
    }
    return $names
}

function Add-UniqueModel($List, [string]$Name) {
    foreach ($existing in $List) {
        if ($existing -ieq $Name) { return }
    }
    $List.Add($Name)
}

$modelNamePattern = '^[A-Za-z0-9][A-Za-z0-9._:/-]*$'
if ($BaselineModel -notmatch $modelNamePattern) { throw 'Invalid Ollama baseline model name' }
$candidateModels = @(Split-ModelList $Models | Select-Object -Unique)
$orderedModelNames = New-Object System.Collections.Generic.List[string]
Add-UniqueModel $orderedModelNames $BaselineModel
foreach ($modelId in $candidateModels) {
    if ($modelId -notmatch $modelNamePattern) { throw 'Invalid Ollama model name' }
    Add-UniqueModel $orderedModelNames $modelId
}
$contexts = @($CtxStage | Select-Object -Unique)
$rows = @(foreach ($modelId in $orderedModelNames) {
    $role = 'candidate'
    if ($modelId -ieq $BaselineModel) { $role = 'baseline' }
    foreach ($contextSize in $contexts) {
        [pscustomobject]@{ model = $modelId; context = $contextSize; role = $role; baselineModel = $BaselineModel }
    }
})
if ($DryRun) {
    [pscustomobject]@{
        dryRun = $true; baseUrl = $baseUrl; gpuIndex = $GpuIndex; execution = 'serial'; singleGpu = $true; keepAliveAfterRow = 0
        baselineModel = $BaselineModel; candidateModels = $candidateModels; scenarios = $caseIds; metricNames = $metrics; metricCount = $metrics.Count
        resourcePrecheck = [pscustomobject]@{
            beforeEachRun = $true; vramBudgetMiB = $VramBudgetMiB; minPhysicalFreeMB = $MinPhysicalFreeMB; minCommitFreeMB = $MinCommitFreeMB
            projectedVramMustBeAtMostMiB = $VramBudgetMiB; windowsCommitHeadroomRequired = $true
        }
        matrix = $rows
    } | ConvertTo-Json -Depth 6
    return
}

function Get-GpuMemoryMiB([int]$Index) {
    if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) { throw 'gpu_resource_block:gpu_probe_unavailable' }
    $raw = & nvidia-smi '-i' $Index '--query-gpu=memory.used,memory.total' '--format=csv,noheader,nounits' 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'gpu_resource_block:gpu_probe_unavailable' }
    $line = @($raw)[0]
    $parts = ([string]$line) -split ','
    if ($parts.Length -lt 2) { throw 'gpu_resource_block:gpu_probe_unavailable' }
    $used = 0
    $total = 0
    if (-not [int]::TryParse($parts[0].Trim(), [ref]$used) -or -not [int]::TryParse($parts[1].Trim(), [ref]$total) -or $used -lt 0 -or $total -le 0) {
        throw 'gpu_resource_block:gpu_probe_unavailable'
    }
    [pscustomobject]@{ usedMiB = $used; totalMiB = $total; freeMiB = $total - $used }
}

function Get-HostHeadroom {
    try {
        $memory = Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Memory -OperationTimeoutSec 10 -ErrorAction Stop
        if ($null -ne $memory -and $null -ne $memory.AvailableMBytes -and $null -ne $memory.CommitLimit -and $null -ne $memory.CommittedBytes) {
            $commitFreeMB = [math]::Floor((([decimal]$memory.CommitLimit) - ([decimal]$memory.CommittedBytes)) / 1MB)
            return [pscustomobject]@{ physicalFreeMB = [int][math]::Floor([double]$memory.AvailableMBytes); commitFreeMB = [int]$commitFreeMB; probe = 'perf-memory' }
        }
    } catch { }
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -OperationTimeoutSec 10 -ErrorAction Stop
        if ($null -ne $os -and $null -ne $os.FreePhysicalMemory -and $null -ne $os.FreeVirtualMemory) {
            return [pscustomobject]@{ physicalFreeMB = [int][math]::Floor([double]$os.FreePhysicalMemory / 1KB); commitFreeMB = [int][math]::Floor([double]$os.FreeVirtualMemory / 1KB); probe = 'win32-operating-system' }
        }
    } catch { }
    throw 'host_headroom_probe_unavailable'
}

function Get-ModelWeightMiB($TagEntries, [string]$Model) {
    $normalized = Normalize-OllamaModelName $Model
    foreach ($entry in @($TagEntries)) {
        $matched = $false
        foreach ($entryName in @($entry.name, $entry.model)) {
            if ($entryName -and (Normalize-OllamaModelName ([string]$entryName)) -ieq $normalized) { $matched = $true }
        }
        if (-not $matched) { continue }
        $sizeBytes = 0.0
        if ($null -ne $entry.size -and [double]::TryParse([string]$entry.size, [ref]$sizeBytes) -and $sizeBytes -gt 0) {
            return [int][math]::Ceiling($sizeBytes / 1MB)
        }
    }
    throw 'gpu_resource_block:model_weight_unavailable'
}

function Assert-RunAdmission {
    param(
        [int]$Index,
        [string]$Model,
        [int]$Context,
        $TagEntries,
        [int]$VramBudget,
        [int]$MinPhysicalFree,
        [int]$MinCommitFree
    )
    try { $gpu = Get-GpuMemoryMiB $Index } catch { throw 'gpu_resource_block:gpu_probe_unavailable' }
    try { $headroom = Get-HostHeadroom } catch { throw 'gpu_resource_block:windows_commit_headroom' }
    if ($gpu.usedMiB -gt $VramBudget) { throw 'gpu_resource_block:vram_already_over_budget' }
    if ($headroom.physicalFreeMB -lt $MinPhysicalFree) { throw 'gpu_resource_block:physical_ram_headroom' }
    if ($headroom.commitFreeMB -lt $MinCommitFree) { throw 'gpu_resource_block:windows_commit_headroom' }
    $weightMiB = Get-ModelWeightMiB $TagEntries $Model
    $kvDivisor = 8
    if ($Model -imatch '^qwen3\.[568]\b') { $kvDivisor = 24 }
    $kvCacheMiB = [int][math]::Ceiling($Context / $kvDivisor)
    $runtimeMiB = 512
    $additionalMiB = $weightMiB + $kvCacheMiB + $runtimeMiB
    $projectedMiB = $gpu.usedMiB + $additionalMiB
    if ($projectedMiB -gt $VramBudget) { throw 'gpu_resource_block:vram_headroom' }
    if ($additionalMiB -gt $gpu.freeMiB) { throw 'gpu_resource_block:vram_card_capacity' }
    [pscustomobject]@{
        gpuIndex = $Index; model = $Model; context = $Context; vramBudgetMiB = $VramBudget
        usedVramMiB = $gpu.usedMiB; totalVramMiB = $gpu.totalMiB; freeVramMiB = $gpu.freeMiB
        weightMiB = $weightMiB; kvCacheMiB = $kvCacheMiB; runtimeMiB = $runtimeMiB; additionalMiB = $additionalMiB; projectedMiB = $projectedMiB
        physicalFreeMB = $headroom.physicalFreeMB; commitFreeMB = $headroom.commitFreeMB
        minPhysicalFreeMB = $MinPhysicalFree; minCommitFreeMB = $MinCommitFree; ok = $true
    }
}

function Get-OllamaResidentModels([string]$Endpoint) {
    $response = Invoke-RestMethod -Uri ($Endpoint + '/api/ps') -TimeoutSec 10 -ErrorAction Stop
    return @($response.models | Where-Object { $null -ne $_ })
}

function Assert-OllamaIdle([string]$Endpoint) {
    $loaded = @(Get-OllamaResidentModels $Endpoint)
    if ($loaded.Count -ne 0) { throw 'The benchmark requires an idle Ollama endpoint for a cold serial model run' }
}

function Invoke-OllamaUnload([string]$Endpoint, [string]$Model) {
    $unload = @{ model = $Model; keep_alive = 0; stream = $false } | ConvertTo-Json -Compress
    $null = Invoke-RestMethod -Method Post -Uri ($Endpoint + '/api/generate') -ContentType 'application/json' -Body $unload -TimeoutSec 30 -ErrorAction Stop
    for ($u = 0; $u -lt 25; $u++) {
        $stillLoaded = @(Get-OllamaResidentModels $Endpoint)
        if ($stillLoaded.Count -eq 0) { return }
        Start-Sleep -Milliseconds 400
    }
    throw 'ollama_unload_unverified'
}

function Get-MetricDelta($Candidate, $Baseline, [string[]]$MetricNames) {
    $delta = [ordered]@{}
    foreach ($name in $MetricNames) {
        $candidateProperty = $Candidate.PSObject.Properties[$name]
        $baselineProperty = $Baseline.PSObject.Properties[$name]
        if ($null -eq $candidateProperty -or $null -eq $baselineProperty -or $null -eq $candidateProperty.Value -or $null -eq $baselineProperty.Value) { continue }
        try { $delta[$name] = [double]$candidateProperty.Value - [double]$baselineProperty.Value } catch { }
    }
    if ($Candidate.hostRamAndCommitMB -and $Baseline.hostRamAndCommitMB) {
        $hostDelta = [ordered]@{}
        foreach ($name in @('peakRamUsedMB', 'peakCommittedMB')) {
            $candidateValue = $Candidate.hostRamAndCommitMB.$name
            $baselineValue = $Baseline.hostRamAndCommitMB.$name
            if ($null -ne $candidateValue -and $null -ne $baselineValue) {
                try { $hostDelta[$name] = [double]$candidateValue - [double]$baselineValue } catch { }
            }
        }
        if ($hostDelta.Count) { $delta['hostRamAndCommitMB'] = [pscustomobject]$hostDelta }
    }
    return [pscustomobject]$delta
}

$sampleResources = {
    param([int]$Index, $TotalRamMB)
    $vram = $null
    try {
        if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
            $raw = & nvidia-smi '-i' $Index '--query-gpu=memory.used' '--format=csv,noheader,nounits' 2>$null
            $parsed = 0
            if ($LASTEXITCODE -eq 0 -and [int]::TryParse(([string]$raw).Trim(), [ref]$parsed)) { $vram = $parsed }
        }
    } catch {}
    $ram = $null
    $commit = $null
    try {
        $memory = Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Memory -OperationTimeoutSec 10 -ErrorAction Stop
        if ($null -ne $TotalRamMB -and $null -ne $memory.AvailableMBytes) {
            $ram = [math]::Max(0, [math]::Round($TotalRamMB - $memory.AvailableMBytes, 2))
        }
        if ($null -ne $memory.CommittedBytes) { $commit = [math]::Round($memory.CommittedBytes / 1MB, 2) }
    } catch {
        try {
            $os = Get-CimInstance -ClassName Win32_OperatingSystem -OperationTimeoutSec 10 -ErrorAction Stop
            if ($null -ne $TotalRamMB -and $null -ne $os.FreePhysicalMemory) {
                $freeRamMB = [math]::Round($os.FreePhysicalMemory / 1KB, 2)
                $ram = [math]::Max(0, [math]::Round($TotalRamMB - $freeRamMB, 2))
            }
            if ($null -ne $os.TotalVirtualMemorySize -and $null -ne $os.FreeVirtualMemory) {
                $commit = [math]::Round((([double]$os.TotalVirtualMemorySize) - ([double]$os.FreeVirtualMemory)) / 1KB, 2)
            }
        } catch {}
    }
    [pscustomobject]@{ vram = $vram; ram = $ram; commit = $commit }
}

function Get-Peak($Samples, [string]$Property) {
    $values = @($Samples | ForEach-Object { $_.$Property } | Where-Object { $null -ne $_ })
    if ($values.Count) { ($values | Measure-Object -Maximum).Maximum }
}

# Real socket and language assertions run in the fixture sandbox with fixed test commands.
# Only the coding branch calls the selected local model. Critiques are deterministic.
$driver = @'
const { BranchesService } = require('./dist/branches/branches.service');
const { classifyFailureCause } = require('./dist/policy/api-task-classifier');
const { runLiveFixture, nodeSpec } = require('./test/eval-ts-node-api.test');
const { javaSpec } = require('./test/eval-java-springboot.test');
const { automationSpec } = require('./test/eval-py-ps1-automation.test');

const [model, port, context] = process.argv.slice(2);
const baseUrl = 'http://127.0.0.1:' + port;
const inherited = new Set(['PATH', 'PATHEXT', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'JAVA_HOME']);
for (const key of Object.keys(process.env)) {
  if (!inherited.has(key.toUpperCase())) delete process.env[key];
}
const timing = { prompt_eval_count: 0, prompt_eval_duration: 0, eval_count: 0, eval_duration: 0, load_duration: 0 };
let attempts = 0;
let compliant = 0;
let refusals = 0;
let terminalProviderStatus = null;
let measuredLoads = 0;

async function codingChat(messages, opts) {
  attempts++;
  const started = Date.now();
  const result = (content, error, payload = {}) => ({
    provider: 'ollama', model, content, error, ok: !error, latencyMs: Date.now() - started,
    usage: { promptTokens: payload.prompt_eval_count || 0, completionTokens: payload.eval_count || 0, estimated: false },
  });
  let payload;
  try {
    const response = await fetch(baseUrl + '/api/chat', {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(300000),
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ model, messages, stream: false, think: false, format: 'json',
        keep_alive: '15m', options: { num_ctx: Number(context), num_predict: 8192, temperature: opts.temperature, seed: 1 } }),
    });
    if ([401, 403, 429].includes(response.status)) {
      terminalProviderStatus = response.status;
      throw new Error('http_' + response.status + '_no_retry');
    }
    if (!response.ok) return result('', 'http_' + response.status);
    payload = await response.json();
  } catch (error) {
    if (terminalProviderStatus) throw error;
    return result('', error.code || error.name);
  }
  for (const key of Object.keys(timing)) {
    if (Number.isFinite(payload[key]) && payload[key] >= 0) timing[key] += payload[key];
  }
  if (Number.isFinite(payload.load_duration)) measuredLoads++;
  const content = payload.message?.content || '';
  let valid = false;
  try {
    const parsed = JSON.parse(content);
    valid = Array.isArray(parsed?.chosen) && typeof parsed.plan === 'string' && Array.isArray(parsed.files) &&
      parsed.files.every((f) => typeof f?.path === 'string' && typeof f.content === 'string');
    if (valid) compliant++;
  } catch { /* count pure JSON separately from the production parser's tolerant extraction */ }
  if (!valid && classifyFailureCause(content) === 'model_refusal') refusals++;
  return result(content, undefined, payload);
}

(async () => {
  const specs = [javaSpec(), nodeSpec(), automationSpec()];
  const cases = [];
  for (const spec of specs) {
    const { out } = await runLiveFixture(spec, {
      task: { negativeProvider: 'local' },
      makeBranches: (cfg) => {
        cfg.cfg.agents.neutral = { baseUrl, model, temperature: 0.25, numCtx: Number(context) };
        const branches = new BranchesService(cfg, { chat: codingChat }, {}, {}, {});
        return { neutral: async (...args) => {
          const branch = await branches.neutral(...args);
          const files = branch.parsed?.files;
          if (Array.isArray(files) && files.some((f) => !spec.editable.includes(f?.path))) {
            return { ...branch, parsed: null, parseError: 'rb_policy_block:outside_fixture_edit_set' };
          }
          return branch;
        } };
      },
    });
    const passes = out.iterations.map((it) => it.verdict?.evidence.some((e) => e.kind === 'test' && e.ok && e.exitCode === 0) === true);
    cases.push({
      id: spec.id, status: out.status, failureCategory: out.failureCategory, testPass: passes.at(-1) === true,
      firstTry: out.status === 'accepted' && passes.length === 1 && passes[0],
      recovered: out.status === 'accepted' && passes.length > 1 && !passes[0] && passes.at(-1),
      reworks: Math.max(0, passes.length - 1), elapsedSec: (Date.parse(out.finishedAt) - Date.parse(out.startedAt)) / 1000,
      upperCorrections: out.iterations.filter((it, i) => i > 0 && out.iterations[i - 1].negative?.llm.provider === 'codex-oauth' &&
        it.neutral?.parsed?.addressedRisks?.some((id) => out.iterations[i - 1].verdict?.confirmedRisks.includes(id))).length,
    });
    if (terminalProviderStatus) break;
  }
  const perSec = (count, ns) => ns ? count * 1e9 / ns : null;
  console.log(JSON.stringify({
    cases, terminalProviderStatus, upperVerifier: 'disabled',
    testPassRate: cases.filter((c) => c.testPass).length / specs.length,
    firstTrySuccessRate: cases.filter((c) => c.firstTry).length / specs.length,
    unnecessaryRefusals: refusals,
    jsonComplianceRate: attempts ? compliant / attempts : null,
    upperModelCorrections: cases.reduce((sum, c) => sum + c.upperCorrections, 0),
    reworkCount: cases.reduce((sum, c) => sum + c.reworks, 0),
    totalElapsedSec: cases.reduce((sum, c) => sum + c.elapsedSec, 0),
    promptTokPerSec: perSec(timing.prompt_eval_count, timing.prompt_eval_duration),
    evalTokPerSec: perSec(timing.eval_count, timing.eval_duration),
    loadSec: measuredLoads ? timing.load_duration / 1e9 : null,
    failureRecoveryCount: cases.filter((c) => c.recovered).length,
  }));
})().catch((error) => { console.error(error.message); process.exitCode = 1; });
'@

$repo = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $repo 'dist/loop/self-fix-loop.service.js'))) {
    throw 'Run npm run build from the Rule Breaker workspace first'
}
$totalRamMB = $null
try { $totalRamMB = (Get-CimInstance Win32_ComputerSystem -OperationTimeoutSec 5).TotalPhysicalMemory / 1MB } catch {}

$mutex = New-Object System.Threading.Mutex($false, "Local\RuleBreakerCodingEval-Gpu$GpuIndex")
$hasMutex = $false
Push-Location -LiteralPath $repo
try {
    try { $hasMutex = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $hasMutex = $true }
    if (-not $hasMutex) { throw 'An eval matrix is already using this GPU' }
    $tagResponse = Invoke-RestMethod -Uri "$baseUrl/api/tags" -TimeoutSec 10 -ErrorAction Stop
    $tagEntries = @($tagResponse.models | Where-Object { $null -ne $_ })
    $installedLookup = @{}
    foreach ($entry in $tagEntries) {
        foreach ($name in @($entry.name, $entry.model)) {
            if ($name) { $installedLookup[(Normalize-OllamaModelName ([string]$name)).ToLowerInvariant()] = $true }
        }
    }
    $resultsByKey = @{}
    foreach ($row in $rows) {
        if (-not $installedLookup.ContainsKey((Normalize-OllamaModelName $row.model).ToLowerInvariant())) { throw ('Ollama model is missing: ' + $row.model) }
        Assert-OllamaIdle $baseUrl
        $precheck = Assert-RunAdmission -Index $GpuIndex -Model $row.model -Context $row.context -TagEntries $tagEntries -VramBudget $VramBudgetMiB -MinPhysicalFree $MinPhysicalFreeMB -MinCommitFree $MinCommitFreeMB

        $samples = @(& $sampleResources $GpuIndex $totalRamMB)
        $eventName = 'Local\RuleBreakerEval-' + [guid]::NewGuid().ToString('N')
        $stop = New-Object System.Threading.EventWaitHandle($false, [System.Threading.EventResetMode]::ManualReset, $eventName)
        $sampler = $null
        $result = $null
        try {
            $sampler = Start-Job -ArgumentList ($sampleResources.ToString()), $GpuIndex, $totalRamMB, $eventName -ScriptBlock {
                param($Code, $Index, $RamMB, $EventName)
                $event = [System.Threading.EventWaitHandle]::OpenExisting($EventName)
                $sample = [scriptblock]::Create($Code)
                try {
                    while (-not $event.WaitOne(0)) {
                        & $sample $Index $RamMB
                        if ($event.WaitOne(1000)) { break }
                    }
                } finally { $event.Dispose() }
            }
            $output = $driver | & node - $row.model $Port $row.context
            if ($LASTEXITCODE -ne 0) { throw ('Coding fixture driver exit ' + $LASTEXITCODE) }
            $jsonLine = @($output | Where-Object { "$_".Trim().StartsWith('{') } | Select-Object -Last 1)
            if (-not $jsonLine) { throw 'Coding fixture driver produced no JSON result' }
            $result = $jsonLine | ConvertFrom-Json
        } finally {
            [void]$stop.Set()
            try {
                if ($null -ne $sampler) {
                    $null = Wait-Job -Job $sampler -Timeout 15
                    $samples += @(Receive-Job -Job $sampler -ErrorAction SilentlyContinue)
                    if ($sampler.State -in @('Completed', 'Failed', 'Stopped')) { Remove-Job -Job $sampler }
                }
            } finally {
                $stop.Dispose()
                if ($null -eq $result -or -not $result.terminalProviderStatus) {
                    Invoke-OllamaUnload $baseUrl $row.model
                }
            }
        }
        $resultKey = (Normalize-OllamaModelName $row.model).ToLowerInvariant() + '|' + $row.context
        $baselineKey = (Normalize-OllamaModelName $BaselineModel).ToLowerInvariant() + '|' + $row.context
        $members = [ordered]@{
            model = $row.model; context = $row.context; role = $row.role; baselineModel = $BaselineModel
            gpuIndex = $GpuIndex; resourceSamples = $samples.Count; serialExecution = $true; keepAliveAfterRow = 0
            resourcePrecheck = $precheck
            peakVramMiB = Get-Peak $samples 'vram'
            hostRamAndCommitMB = @{ peakRamUsedMB = Get-Peak $samples 'ram'; peakCommittedMB = Get-Peak $samples 'commit' }
        }
        foreach ($member in $members.GetEnumerator()) {
            $result | Add-Member -NotePropertyName $member.Key -NotePropertyValue $member.Value -Force
        }
        $baselineDelta = $null
        if ($row.role -eq 'candidate' -and $resultsByKey.ContainsKey($baselineKey)) {
            $baselineDelta = [pscustomobject]@{
                baselineModel = $BaselineModel; context = $row.context
                deltaCandidateMinusBaseline = Get-MetricDelta $result $resultsByKey[$baselineKey] $metrics
            }
        }
        $result | Add-Member -NotePropertyName 'baselineComparison' -NotePropertyValue $baselineDelta -Force
        $resultsByKey[$resultKey] = $result
        $result | ConvertTo-Json -Depth 9 -Compress
        if ($result.terminalProviderStatus) { throw ('Ollama terminal HTTP status ' + $result.terminalProviderStatus) }
    }
} finally {
    Pop-Location
    if ($hasMutex) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
