import { spawn } from 'node:child_process';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const launcher = fileURLToPath(new URL('./polyai.ps1', import.meta.url));
const modes = new Set(['status', 'audio-status', 'auth', 'smoke', 'smoke-audio', 'text', 'wav', 'voice', 'draft']);

/** Start the local PowerShell launcher with the caller's standard streams. */
export function launchPolyAI(mode = 'status', { wav, knowledge, seconds, show = false, enable = false } = {}) {
  if (!modes.has(mode)) throw new TypeError('Invalid PolyAI mode');
  if (seconds !== undefined && (!Number.isInteger(seconds) || seconds < 5 || seconds > 60)) {
    throw new TypeError('Invalid PolyAI duration');
  }
  const args = ['-NoProfile', '-File', launcher, '-Action', mode];
  if (wav) args.push('-Wav', wav);
  if (knowledge) args.push('-Knowledge', knowledge);
  if (seconds !== undefined) args.push('-Seconds', String(seconds));
  if (show) args.push('-Show');
  if (enable === true) args.push('-Enable');
  return spawn('powershell.exe', args, { shell: false, stdio: 'inherit' });
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  try {
    const { values, positionals } = parseArgs({
      allowPositionals: true,
      options: {
        wav: { type: 'string' },
        knowledge: { type: 'string' },
        seconds: { type: 'string' },
        show: { type: 'boolean' },
        enable: { type: 'boolean' },
      },
    });
    if (positionals.length > 1) throw new TypeError('Expected one mode');
    const { seconds, ...options } = values;
    const child = launchPolyAI(positionals[0], { ...options, seconds: seconds === undefined ? undefined : Number(seconds) });
    child.once('error', () => {
      console.error('{"status":"error","code":"launcher_start_failed"}');
      process.exitCode = 1;
    });
    child.once('exit', code => { process.exitCode = code ?? 1; });
  } catch {
    console.error('{"status":"error","code":"invalid_mode"}');
    process.exitCode = 2;
  }
}
