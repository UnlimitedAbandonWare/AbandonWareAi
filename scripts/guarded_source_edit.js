'use strict';

// One invocation owns begin -> verify -> edit -> end. Inject the real Codex
// exec_command/apply_patch tools; do not call apply_patch separately afterwards.
// This is cooperative orchestration, not a sandbox for other tools/processes.
const quote = value => "'" + String(value).replace(/'/g, "''") + "'";
const tail = (value, max = 400) => String(value == null ? '' : value).slice(-max);
const failureLine = text => {
  const line = String(text || '').split(/\r?\n/).reverse()
    .find(l => l.includes('source-edit-child-'));
  return line ? tail(line.trim(), 600) : '';
};
const transientTransport = error => ['ECONNRESET', 'EPIPE', 'ETIMEDOUT'].includes(error?.code);
function canonical(value) {
  const p = String(value).replace(/\\/g, '/');
  if (!p || p.startsWith('/') || p.includes(':') || p.split('/').some(x => !x || x === '.' || x === '..'))
    throw new Error('invalid-patch-path');
  return p.toLowerCase();
}
function patchPaths(patch) {
  if (!patch.startsWith('*** Begin Patch\n') || !patch.trimEnd().endsWith('*** End Patch'))
    throw new Error('invalid-patch');
  const paths = [...patch.matchAll(/^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$/gm)]
    .map(match => canonical(match[1]));
  if (!paths.length) throw new Error('empty-patch');
  return paths;
}
function command(options, action, fingerprint, expectedInputDigest) {
  const script = options.root.replace(/\\/g, '/') + '/__patch_drop__/source_edit_session.ps1';
  const ownerPid = action === 'begin' ? options.ownerProcessId : undefined;
  const candidatePid = action === 'begin' && ownerPid == null ? options.ownerProcessCandidateId : undefined;
  for (const pid of [ownerPid, candidatePid]) {
    if (pid != null && (!Number.isInteger(pid) || pid < 1 || pid > 2147483647)) {
      throw new Error('invalid-owner-process-id');
    }
  }
  const resume = options.resume;
  const resumeChild = action === 'resume-check' ? '& python -B '
    + quote(options.root.replace(/\\/g,'/') + '/scripts/lease_resume_check.py')
    + ' --gate --before ' + quote(resume.beforePath) + ' --before-sha256 ' + quote(resume.beforeSha256)
    + ' --root ' + quote(options.root) + ' --task ' + quote(options.task)
    + ' --goal-revision ' + quote(resume.goalRevision) + ' --plan-revision ' + quote(resume.planRevision)
    + ' --receipt-base64 ' + quote(Buffer.from(JSON.stringify(fingerprint),'utf8').toString('base64'))
    + ' --patch-sha256 ' + quote(require('node:crypto').createHash('sha256').update(options.patch,'utf8').digest('hex'))
    + ' --decision-base64 ' + quote(Buffer.from(JSON.stringify(resume.decision || null),'utf8').toString('base64'))
    + (expectedInputDigest ? ' --expected-input-digest ' + quote(expectedInputDigest) : '')
    + '; exit $LASTEXITCODE' : null;
  const child = resumeChild || "$ProgressPreference='SilentlyContinue'; Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1') -Force; & "
    + quote(script) + ' -Action ' + action + ' -Root ' + quote(options.root)
    + ' -Role desktop -Topic ' + quote(options.topic) + ' -OwnerId ' + quote(options.owner)
    + ' -TargetManifest ' + quote(options.manifest)
    + (options.task ? ' -TaskId ' + quote(options.task) : '')
    + (ownerPid == null ? '' : ' -OwnerProcessId ' + ownerPid)
    + (candidatePid == null ? '' : ' -OwnerProcessCandidateId ' + candidatePid)
    + (fingerprint ? ' -LeaseFingerprint ' + quote(fingerprint) : '')
    + (options.acquisitionId && (action === 'begin' || (action === 'end' && !fingerprint))
      ? ' -GuardedAcquisitionId ' + quote(options.acquisitionId) : '')
    + (action === 'verify' ? ' -RequireAbsentTargets' : '')
    + (action === 'begin' ? ' -Json' : '') + '; exit $LASTEXITCODE';
  // Read the actual child Process.ExitCode, never an inherited LASTEXITCODE in
  // the calling shell. Explicit timeout is independent of native-error settings.
  return `$child=${quote(child)}
$p=[Diagnostics.Process]::new()
$p.StartInfo.FileName='powershell.exe'
$p.StartInfo.Arguments='-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand '+[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($child))
$p.StartInfo.UseShellExecute=$false
$p.StartInfo.CreateNoWindow=$true
$p.StartInfo.RedirectStandardOutput=$true
$p.StartInfo.RedirectStandardError=$true
$p.StartInfo.EnvironmentVariables.Remove('PSModulePath')
try {
  ${action === 'end' && options.leaseId && fingerprint ? `# Revoke this thread's proof even when the native release refuses or times out.
  $revokeFailed = $false
  if ($env:CODEX_THREAD_ID) {
    $guard = Join-Path (Get-Location) 'scripts/devin_pre_edit_guard.py'
    if (Test-Path -LiteralPath $guard) {
      try {
        & python.exe -B $guard --release-desktop ${quote(fingerprint)}
        $revokeFailed = $LASTEXITCODE -ne 0
      } catch { $revokeFailed = $true }
    }
  }` : ''}
  [void]$p.Start()
  $stdout=$p.StandardOutput.ReadToEndAsync()
  $stderr=$p.StandardError.ReadToEndAsync()
  $errTail=''
  if(-not $p.WaitForExit(25000)) {
    try { $p.Kill() } catch { }
    [void]$p.WaitForExit(5000)
    if($stderr.IsCompleted) { try { $errTail=$stderr.Result } catch { } }
    $errTail=($errTail -replace '[A-Za-z0-9+/_=-]{24,}','<redacted>' -replace '\\r?\\n',' ')
    if($errTail.Length -gt 400){$errTail=$errTail.Substring($errTail.Length-400)}
    [Console]::Error.WriteLine('source-edit-child-timeout exitCode=124 stderrTail=' + $errTail)
    exit 124
  }
  $code=$p.ExitCode
  [Console]::Out.Write($stdout.GetAwaiter().GetResult())
  ${action === 'end' && options.leaseId && fingerprint ? 'if ($revokeFailed -and $code -eq 0) { exit 1 }' : ''}
  ${action === 'verify' && options.leaseId && fingerprint ? `if ($code -eq 0 -and $env:CODEX_THREAD_ID) {
    $guard = Join-Path (Get-Location) 'scripts/devin_pre_edit_guard.py'
    if (Test-Path -LiteralPath $guard) {
      ${quote(options.acquisitionId)} | & python.exe -B $guard --verified-desktop ${quote(options.topic)} ${quote(options.leaseId)} ${quote(fingerprint)} ${quote(options.manifest)}
      if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
  }` : ''}
  if($code -ne 0) {
    if($stderr.IsCompleted) { try { $errTail=$stderr.Result } catch { } }
    $errTail=($errTail -replace '[A-Za-z0-9+/_=-]{24,}','<redacted>' -replace '\\r?\\n',' ')
    if($errTail.Length -gt 400){$errTail=$errTail.Substring($errTail.Length-400)}
    [Console]::Error.WriteLine('source-edit-child-failed exitCode=' + $code + ' stderrTail=' + $errTail)
  }
  exit $code
} finally { $p.Dispose() }`;
}
async function guardedSourceEdit(tools, options) {
  options = {...options, resume: options.resume && JSON.parse(JSON.stringify(options.resume))};
  if (options.ownerProcessId == null && typeof process !== 'undefined' && process.versions?.node) {
    // A local adapter may spawn the shell itself. The native lease checks that
    // ancestry, so a bridge process on a different execution path stays unbound.
    options.ownerProcessCandidateId = process.pid;
  }
  const root = String(options.root || '').replace(/\\/g,'/').replace(/\/+$/,'');
  if (!/^[a-zA-Z0-9_.-]+$/.test(options.topic) || !options.owner || !options.manifest
    || !/^[a-zA-Z]:\//.test(root)
    || root.slice(3).split('/').some(part => part === '.' || part === '..' || !part))
    throw new Error('invalid-edit-options');
  const paths = patchPaths(options.patch);
  const result = {status: 'hold', phase: 'begin', editCalls: 0, released: false};
  if ((options.waited || options.resume) && (!options.resume || !options.task
      || !options.resume.beforePath || !/^[a-f0-9]{64}$/.test(options.resume.beforeSha256 || '')
      || !options.resume.goalRevision || !options.resume.planRevision)) {
    result.reason = 'resume-baseline-required';
    return result;
  }
  let receipt, acquisitionUncertain = false;
  let renewalTimer, renewalInFlight, stopped = false, renewalPaused = false, renewalFailure = null, renewalCount = 0;
  const interval = options.renewIntervalMs ?? 30000;
  if (!Number.isFinite(interval) || interval < 10) throw new Error('invalid-renewal-interval');
  const now = options.now || (() => performance.now());
  let lastRenewal = now();
  const cancelled = () => options.signal?.aborted === true;
  function writable() {
    if (cancelled()) { result.reason = 'caller-cancelled'; return false; }
    if (renewalFailure != null) { result.reason = 'lease-renewal-failed'; result.renewExitCode = renewalFailure; return false; }
    return true;
  }
  async function renewIfDue() {
    if (renewalInFlight) { await renewalInFlight; return; }
    if (stopped || cancelled() || renewalFailure != null || now() - lastRenewal < interval) return;
    renewalInFlight = (async () => {
      try {
        const renewed = await completed('heartbeat', receipt.fingerprint);
        if (renewed.exit_code !== 0) renewalFailure = renewed.exit_code ?? 'unknown';
        else { lastRenewal = now(); renewalCount++; }
      } catch { renewalFailure = 'tool-error'; }
    })();
    try { await renewalInFlight; } finally { renewalInFlight = null; }
  }
  function scheduleRenewal() {
    if (stopped || renewalPaused || cancelled() || renewalFailure != null) return;
    renewalTimer = setTimeout(async () => {
      if (renewalPaused || stopped) return;
      await renewIfDue();
      scheduleRenewal();
    }, interval);
    renewalTimer.unref?.();
  }
  async function run(action, fingerprint, expectedInputDigest) {
    return await tools.exec_command({cmd: command(options, action, fingerprint, expectedInputDigest), workdir: options.root,
      yield_time_ms: 1000, max_output_tokens: 2000});
  }
  async function completed(action, fingerprint, expectedInputDigest) {
    let r = await run(action, fingerprint, expectedInputDigest);
    const parts = [r.output || ''];
    chunks.push(r.output || '');
    // PTY session IDs are ongoing commands, never successful acquisition.
    while (r.session_id && r.exit_code == null) {
      r = await tools.write_stdin({session_id: r.session_id, chars: '', yield_time_ms: 1000, max_output_tokens: 2000});
      // Receipt output must be retained across yields.
      chunks.push(r.output || '');
      parts.push(r.output || '');
    }
    // Output chunks can split a JSON line; do not insert bytes into the stream.
    return {...r, output: parts.join('')};
  }
  async function resumeGate(expectedInputDigest) {
    const checked = await completed('resume-check', receipt, expectedInputDigest);
    const row = String(checked.output || '').split(/\r?\n/).reverse()
      .find(line => line.startsWith('{') && line.includes('resumeAllowed'));
    let proof;
    try { proof = row ? JSON.parse(row) : null; } catch { proof = null; }
    result.resume = proof;
    const allowed = checked.exit_code === 0 && proof?.resumeAllowed === true
      && ['APPLY','SKIP_ALREADY_DONE'].includes(proof.status)
      && /^[a-f0-9]{64}$/.test(proof.inputDigest || '')
      && proof.leaseId === receipt.leaseId && proof.fingerprint === receipt.fingerprint;
    if (!allowed) {
      result.status = proof?.status === 'REPLAN_REQUIRED' ? 'replan-required' : 'hold';
      result.reason = proof?.reason || 'resume-gate-unproven';
    }
    return allowed ? proof : null;
  }
  let chunks = [];
  try {
    if (!writable()) return result;
    // Pick the cleanup identity before the subprocess can publish a lease.
    if (typeof process !== 'undefined' && process.versions?.node) {
      options.acquisitionId = require('node:crypto').randomUUID().replace(/-/g, '');
    } else {
      const id = await tools.exec_command({cmd: "[guid]::NewGuid().ToString('N')", workdir: root,
        yield_time_ms: 10000, max_output_tokens: 100});
      options.acquisitionId = id.exit_code === 0 ? (id.output || '').trim() : '';
    }
    if (!/^[a-f0-9]{32}$/.test(options.acquisitionId)) {
      result.reason = 'acquisition-identity-unavailable';
      return result;
    }
    if (!writable()) return result;
    let begun;
    try {
      begun = await completed('begin');
    } catch (error) {
      if (!transientTransport(error)) throw error;
      acquisitionUncertain = true;
      result.reason = 'acquisition-transport-unconfirmed';
      return result;
    }
    result.beginExitCode = begun.exit_code ?? null;
    if (begun.exit_code !== 0) {
      result.timedOut = begun.exit_code === 124;
      acquisitionUncertain = result.timedOut;
      result.outputTail = tail(chunks.join(''));
      result.failureLine = failureLine(chunks.join(''));
      return result;
    }
    const row = begun.output.split(/\r?\n/).find(line => line.startsWith('{') && line.includes('awx.source-edit-acquired.v1'));
    try { receipt = row ? JSON.parse(row) : null; } catch { receipt = null; }
    if (!receipt || receipt.acquired !== true || receipt.topic !== options.topic
      || !/^[a-f0-9]{32}$/.test(receipt.leaseId)
      || String(receipt.root || '').replace(/\\/g,'/').replace(/\/+$/,'').toLowerCase()
        !== options.root.replace(/\\/g,'/').replace(/\/+$/,'').toLowerCase()
      || receipt.taskId !== (options.task || '')
      || !Array.isArray(receipt.writePaths)
      || !/^[a-f0-9]{64}$/.test(receipt.fingerprint) || !/^[a-f0-9]{64}$/.test(receipt.manifestHash)) {
      receipt = null;
      result.reason = 'fresh-acquisition-receipt-missing';
      return result;
    }
    options.leaseId = receipt.leaseId;
    result.phase = 'scope';
    const allowed = new Set(receipt.writePaths.map(canonical));
    if (paths.some(path => !allowed.has(path))) { result.reason = 'patch-outside-declared-targets'; return result; }
    lastRenewal = now();
    scheduleRenewal();
    if (!writable()) return result;
    let resumeProof;
    if (options.resume) {
      result.phase = 'resume';
      resumeProof = await resumeGate();
      if (!resumeProof) return result;
    }
    result.phase = 'verify';
    const renewalBeforeVerify = renewalCount;
    const verified = await completed('verify', receipt.fingerprint);
    result.verifyExitCode = verified.exit_code ?? null;
    if (verified.exit_code !== 0) {
      result.timedOut = verified.exit_code === 124;
      result.outputTail = tail(chunks.join(''));
      result.failureLine = failureLine(chunks.join(''));
      return result;
    }
    if (!writable()) return result;
    // Serialize the final renewal/check/write-entry boundary. No timer may
    // renew between this strict verification and invoking the edit tool.
    renewalPaused = true;
    clearTimeout(renewalTimer);
    if (renewalInFlight) await renewalInFlight;
    await renewIfDue();
    if (!writable()) return result;
    // Renewal only extends our generation; it never substitutes for a fresh
    // strict preimage/owner/manifest verification before the write.
    if (renewalCount !== renewalBeforeVerify) {
      const fresh = await completed('verify', receipt.fingerprint);
      result.verifyExitCode = fresh.exit_code ?? null;
      if (fresh.exit_code !== 0) return result;
    }
    if (resumeProof) {
      result.phase = 'resume-final';
      resumeProof = await resumeGate(resumeProof.inputDigest);
      if (!resumeProof) return result;
      if (resumeProof.status === 'SKIP_ALREADY_DONE') {
        result.status = 'skipped-already-done';
        return result;
      }
    }
    if (renewalInFlight) await renewalInFlight;
    if (!writable()) return result;
    result.phase = 'edit';
    result.editCalls++;
    renewalPaused = false;
    scheduleRenewal();
    // [WHY 2026-10-25] A bare 'edit-tool-failed' hid denied vs failed vs
    // transport-unknown and dropped the tool's detail text; record outcome +
    // exit code on result and attach it to the thrown error for caller/finally.
    try {
      const edited = await tools.apply_patch(options.patch);
      result.editExitCode = Number.isInteger(edited?.exit_code) ? edited.exit_code : null;
      const denied = edited?.status === 'denied';
      if (denied || edited?.isError || (edited?.exit_code != null && edited.exit_code !== 0)) {
        result.editOutcome = denied ? 'denied' : 'failed';
        const detail = [edited?.message, edited?.output,
          ...(Array.isArray(edited?.content) ? edited.content
            .filter(item => item?.type === 'text').map(item => item.text) : [])]
          .filter(value => typeof value === 'string' && value).join('\n');
        throw new Error(detail || 'edit-tool-failed', {cause: edited});
      }
      // A resolved call is the edit API's success acknowledgement; it may be {}.
      result.editOutcome = 'success';
    } catch (error) {
      // A thrown transport/tool error does not prove whether the edit happened.
      result.editOutcome ||= 'unknown';
      result.editExitCode ??= null;
      result.reason = 'edit-tool-' + result.editOutcome;
      const failure = error instanceof Error ? error : new Error(String(error), {cause: error});
      failure.editResult = result; // finally also records the release outcome.
      throw failure;
    }
    result.editCompleted = true;
    if (renewalInFlight) await renewalInFlight;
    if (!writable()) return result;
    result.status = 'applied';
    return result;
  } finally {
    stopped = true;
    clearTimeout(renewalTimer);
    if (renewalInFlight) await renewalInFlight;
    if (result.editCompleted && !writable()) result.status = 'hold';
    if (receipt || acquisitionUncertain || result.beginExitCode === 0) {
      const end = () => completed('end', receipt?.fingerprint);
      let ended;
      try {
        try { ended = await end(); }
        catch (error) {
          if (!transientTransport(error)) throw error;
          ended = await end();
        }
      } catch { result.releaseReason = 'release-transport-unconfirmed'; }
      result.releaseExitCode = ended?.exit_code ?? null;
      // For an unsettled begin, absence during cleanup cannot exclude a late begin.
      result.released = ended?.exit_code === 0 && (!acquisitionUncertain
        || ended.output.includes('source-edit-locks=0'));
      if (!result.released) result.status = 'hold';
    }
  }
}
module.exports = {guardedSourceEdit, command, patchPaths};
