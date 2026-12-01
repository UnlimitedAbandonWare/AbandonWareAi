"""Synthetic regression checks; no auth state, providers or Codex launches."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).parent

def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class FrictionTest(unittest.TestCase):
    def reviewed_fixture(self, root):
        """Execute the real dispatcher with synthetic admission/events only."""
        for path in ('scripts/friction_kit', 'scripts/orch/intent', 'bin', 'review'):
            (root / path).mkdir(parents=True)
        source = HERE / 'codex_dispatch.ps1'
        dispatch = root / 'scripts/friction_kit/codex_dispatch.ps1'
        dispatch.write_bytes(source.read_bytes())
        (root / 'scripts/synthetic.py').write_text('before\n', encoding='utf-8')
        brief = root / 'brief.txt'
        brief.write_text('# Synthetic approved dispatch\n- 수정 허용: scripts/synthetic.py\n', encoding='utf-8')
        (root / 'scripts/friction_kit/brief_preflight.py').write_text(
            "import pathlib,sys\np=pathlib.Path(__file__).parents[2]\n"
            "n=p/'admissions.txt'\nc=len(n.read_text().splitlines()) if n.exists() else 0\n"
            "n.open('a').write('admit\\n')\n"
            "sys.exit(1) if '--register' in sys.argv and c>0 else None\n"
            "sys.exit(3 if (p/'conflict').exists() or ((p/'conflict-second').exists() and c>0) else 0)\n", encoding='utf-8')
        (root / 'scripts/orch/intent/intent.py').write_text('pass\n', encoding='utf-8')
        (dispatch.parent / 'codex_run_summary.py').write_text('pass\n', encoding='utf-8')
        stub = root / 'bin/stub.py'
        stub.write_text(
            "import json,pathlib,sys,time\nr=pathlib.Path(__file__).parents[1]\n"
            "(r/'launches.txt').open('a').write('child\\n')\n"
            "args=sys.argv[1:]; last=pathlib.Path(args[args.index('-o')+1])\n"
            "(last.parent/'received.txt').write_text(sys.stdin.read(),encoding='utf-8')\n"
            "time.sleep(0.15)\n"
            "last.write_text('STATUS:DONE Acceptance PASS',encoding='utf-8')\n"
            "print(json.dumps({'type':'thread.started','thread_id':'synthetic-child-session'}))\n"
            "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'STATUS:DONE Acceptance PASS'}}))\n"
            "print(json.dumps({'type':'turn.completed'}))\n", encoding='utf-8')
        (root / 'bin/codex.cmd').write_text('@echo off\n"' + sys.executable + '" "' + str(stub) + '" %*\n', encoding='utf-8')
        digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
        command = ['python', '-B', '-m', 'unittest', 'synthetic.FocusTest']
        receipt = dict(schemaVersion=1, logicalTaskId='synthetic-task', reviewId='synthetic-review',
            reviewSessionId='synthetic-review-session', verdict='PASS', briefSha256=digest(brief),
            projectRoot=str(root.resolve()), targets=[dict(path='scripts/synthetic.py', sha256=digest(root/'scripts/synthetic.py'))],
            red=dict(description='synthetic RED assertion', command=command), greenCommand=command,
            conflict='PASS', safety='PASS', blockingFindings=[], notes=['cosmetic note'], remediationRequests=0)
        evidence = root / 'review/events.jsonl'
        evidence.write_text('\n'.join(json.dumps(e) for e in [
            dict(type='thread.started', thread_id=receipt['reviewSessionId']),
            dict(type='item.completed', item=dict(type='agent_message', text=json.dumps(receipt)))])+'\n', encoding='utf-8')
        receipt.update(evidencePath='review/events.jsonl', evidenceSha256=digest(evidence))
        (root / 'review/receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
        return receipt

    def bind_synthetic_review(self, root, receipt):
        decision={k:v for k,v in receipt.items() if k not in ('evidencePath','evidenceSha256')}
        evidence=root/'review/events.jsonl'
        evidence.write_text('\n'.join(json.dumps(e) for e in [
            dict(type='thread.started',thread_id=receipt['reviewSessionId']),
            dict(type='item.completed',item=dict(type='agent_message',text=json.dumps(decision)))])+'\n')
        receipt['evidenceSha256']=hashlib.sha256(evidence.read_bytes()).hexdigest()
        (root/'review/receipt.json').write_text(json.dumps(receipt))

    def reviewed_command(self, root, brief='brief.txt', force=False, wait=True):
        script = root / 'scripts/friction_kit/codex_dispatch.ps1'
        command = ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script),
                   '-Brief', str(root/brief), '-Root', str(root), '-Profile', 'none', '-Tag', 'synthetic']
        # Baseline must reach its actual launch path, rather than fail on a new parameter.
        if '[string]$ReviewReceipt' in script.read_text(encoding='utf-8'):
            original = root/'review/receipt.json'
            receipt = json.loads(original.read_text()) if original.exists() else {}
            command += ['-ReviewReceipt',str(original),'-LogicalTaskId','synthetic-task',
                        '-ApprovedBriefSha256',receipt.get('briefSha256','0'*64)]
        if force:
            command += ['-Force']
        if wait:
            command += ['-Wait']
        return command

    def reviewed_run(self, root, **kwargs):
        env = dict(os.environ, PATH=str(root/'bin')+os.pathsep+os.environ['PATH'])
        env['LOCALAPPDATA'] = str(root/'empty-localappdata')  # [WHY 2026-10-25] MODEL-SELFHEAL bundled codex.exe lookup must not shadow the PATH stub
        env['PSModulePath'] = str(Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/Modules') + os.pathsep + env.get('PSModulePath','')
        result = subprocess.run(self.reviewed_command(root, **kwargs), env=env, capture_output=True,
                                text=True, encoding='utf-8', timeout=20)
        return result

    def child_count(self, root):
        marker = root/'launches.txt'
        return len(marker.read_text().splitlines()) if marker.exists() else 0

    def test_reviewed_dispatch_gate(self):
        observed={}
        for mode in ('missing','verdict-only','non-pass','stale-brief','stale-source','wrong-task',
                     'wrong-root','wrong-scope','fake-evidence','conflict','conflict-second','changed-before-handoff',
                     'changed-after-admission','receipt-after-admission',
                     'unresolved-core','too-many-remediations','valid'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary); receipt=self.reviewed_fixture(root)
                receipt_path=root/'review/receipt.json'
                if mode=='missing': receipt_path.unlink()
                elif mode=='verdict-only': receipt_path.write_text('{"verdict":"PASS"}')
                elif mode=='stale-brief': (root/'brief.txt').write_text('changed\n')
                elif mode=='stale-source': (root/'scripts/synthetic.py').write_text('changed\n')
                elif mode in ('conflict','conflict-second'): (root/mode).touch()
                elif mode=='changed-before-handoff':
                    preflight=root/'scripts/friction_kit/brief_preflight.py'
                    preflight.write_text(preflight.read_text().replace('sys.exit(',"(p/'brief.txt').write_text('changed after gate')\nsys.exit("))
                elif mode in ('changed-after-admission','receipt-after-admission'):
                    dispatch=root/'scripts/friction_kit/codex_dispatch.ps1'
                    target='$Brief' if mode=='changed-after-admission' else '$ReviewReceipt'
                    dispatch.write_text(dispatch.read_text(encoding='utf-8').replace('$psi.UseShellExecute = $false',
                        '[IO.File]::WriteAllText('+target+",'changed after parent admission')\n$psi.UseShellExecute = $false"),encoding='utf-8')
                else:
                    changes={'non-pass':{'verdict':'HOLD'},'wrong-task':{'logicalTaskId':'another'},
                        'wrong-root':{'projectRoot':str(root/'elsewhere')},
                        'wrong-scope':{'targets':[dict(path='../outside.py',sha256='0'*64)]},
                        'fake-evidence':{'evidenceSha256':'0'*64},
                        'unresolved-core':{'blockingFindings':['core mismatch']},
                        'too-many-remediations':{'remediationRequests':2}}
                    receipt.update(changes.get(mode,{})); receipt_path.write_text(json.dumps(receipt))
                result=self.reviewed_run(root)
                observed[mode]=self.child_count(root)
                self.assertEqual(self.child_count(root),1 if mode=='valid' else 0,
                                 f'{mode}: unreviewed/stale input launched; {result.stdout} {result.stderr}')
                if mode=='valid': self.assertEqual(result.returncode,0,result.stderr)
        # A changed hash cannot reset the same logical task's single core rework request.
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); receipt=self.reviewed_fixture(root)
            receipt.update(verdict='HOLD',blockingFindings=['synthetic core finding'])
            self.bind_synthetic_review(root,receipt)
            first=self.reviewed_run(root)
            self.assertEqual(json.loads(first.stdout)['reason'],'review_core_rework_required')
            (root/'brief.txt').write_text('changed current brief\n')
            receipt['briefSha256']=hashlib.sha256((root/'brief.txt').read_bytes()).hexdigest()
            self.bind_synthetic_review(root,receipt)
            second=self.reviewed_run(root)
            self.assertEqual(json.loads(second.stdout)['reason'],'review_core_hold')
            self.assertEqual(self.child_count(root),0)
        print('FIXTURE observed gate child counts: '+json.dumps(observed,sort_keys=True))

    def test_reviewed_dispatch_single_task_dedupe(self):
        observed={}
        for state in ('LAUNCH_PENDING','ACTIVE','DONE','UNKNOWN','EXITED_UNVERIFIED','legacy','parallel'):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary); receipt=self.reviewed_fixture(root)
                locks=root/'var/grokbot-codex-runs/.locks'; locks.mkdir(parents=True)
                (root/'renamed.txt').write_bytes((root/'brief.txt').read_bytes())
                if state!='parallel':
                    name=receipt['briefSha256'][:16] if state=='legacy' else receipt['briefSha256']
                    row=dict(state=state,pid=99999999,briefHash=receipt['briefSha256'],runId='synthetic-old')
                    (locks/(name+'.lock.json')).write_text(json.dumps(row))
                    before=(locks/(name+'.lock.json')).read_bytes()
                    result=self.reviewed_run(root,brief='renamed.txt',force=True)
                    observed[state]=self.child_count(root)
                    self.assertEqual(self.child_count(root),0,f'{state}: duplicate launched {result.stdout}')
                    self.assertEqual((locks/(name+'.lock.json')).read_bytes(),before,'foreign lock changed')
                else:
                    env=dict(os.environ,PATH=str(root/'bin')+os.pathsep+os.environ['PATH'])
                    env['LOCALAPPDATA'] = str(root/'empty-localappdata')  # [WHY 2026-10-25] MODEL-SELFHEAL bundled codex.exe lookup must not shadow the PATH stub
                    env['PSModulePath'] = str(Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/Modules') + os.pathsep + env.get('PSModulePath','')
                    processes=[subprocess.Popen(self.reviewed_command(root,brief=b,force=True),env=env,
                        stdout=subprocess.PIPE,stderr=subprocess.PIPE) for b in ('brief.txt','renamed.txt')]
                    outputs=[p.communicate(timeout=20) for p in processes]
                    observed[state]=self.child_count(root)
                    self.assertEqual(self.child_count(root),1,str(outputs))
                    again=self.reviewed_run(root,force=True)
                    self.assertEqual(self.child_count(root),1,'exit-only run was relaunched: '+again.stdout)
        print('FIXTURE observed dedupe child counts: '+json.dumps(observed,sort_keys=True))

    def test_reviewed_dispatch_completion_requires_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); receipt=self.reviewed_fixture(root)
            result=self.reviewed_run(root)
            self.assertEqual(result.returncode,0,result.stderr)
            metas=list((root/'var/grokbot-codex-runs').glob('*/meta.json'))
            self.assertEqual(len(metas),1)
            meta=json.loads(metas[0].read_text(encoding='utf-8-sig'))
            self.assertEqual(meta.get('state'),'EXITED_UNVERIFIED','exit0/text was not classified conservatively')
            self.assertEqual(meta.get('sessionId'),'synthetic-child-session')
            self.assertEqual(meta.get('briefSha256'),receipt['briefSha256'])
            self.assertEqual(meta.get('reviewId'),receipt['reviewId'])
            self.assertEqual(meta.get('promptSha256'),hashlib.sha256((metas[0].parent/'BRIEF.txt').read_bytes()).hexdigest())
            self.assertEqual(self.child_count(root),1)
        print('FIXTURE completion: exit0/text -> EXITED_UNVERIFIED; synthetic session ID and exact payload hash bound')

    def test_second_instance_env_import_skips_directories_and_preserves_priority(self):
        source = HERE.parent / 'start_second_instance.ps1'
        harness = r'''
param($Source,$Fixture)
$ErrorActionPreference='Stop'
$ast=[System.Management.Automation.Language.Parser]::ParseFile($Source,[ref]$null,[ref]$null)
$loop=$ast.Find({param($n) $n -is [System.Management.Automation.Language.ForEachStatementAst] -and $n.Variable.VariablePath.UserPath -eq 'ef'},$true)
if(-not $loop){throw 'missing existing env import'}
$key='AWX_FRICTION_SYNTHETIC_ENV'; $previous=[Environment]::GetEnvironmentVariable($key)
try {
 $root=Join-Path $Fixture 'directory'; New-Item -ItemType Directory (Join-Path $root '.env.shared') -Force|Out-Null
 ($key+'=from-dotenv')|Set-Content -LiteralPath (Join-Path $root '.env')
 [Environment]::SetEnvironmentVariable($key,$null)
 Invoke-Expression $loop.Extent.Text
 if([Environment]::GetEnvironmentVariable($key) -ne 'from-dotenv'){throw 'directory blocked file import'}
 [Environment]::SetEnvironmentVariable($key,'inherited')
 Invoke-Expression $loop.Extent.Text
 if([Environment]::GetEnvironmentVariable($key) -ne 'inherited'){throw 'inherited value replaced'}
 $root=Join-Path $Fixture 'files'; New-Item -ItemType Directory $root|Out-Null
 ($key+'=from-shared')|Set-Content -LiteralPath (Join-Path $root '.env.shared')
 ($key+'=from-dotenv')|Set-Content -LiteralPath (Join-Path $root '.env')
 [Environment]::SetEnvironmentVariable($key,$null)
 Invoke-Expression $loop.Extent.Text
 if([Environment]::GetEnvironmentVariable($key) -ne 'from-shared'){throw 'shared priority lost'}
 $root=Join-Path $Fixture 'absent'; New-Item -ItemType Directory $root|Out-Null
 [Environment]::SetEnvironmentVariable($key,$null)
 Invoke-Expression $loop.Extent.Text
 if([Environment]::GetEnvironmentVariable($key)){throw 'absent env imported'}
 'PASS env files only, inherited and shared priority retained'
} finally { [Environment]::SetEnvironmentVariable($key,$previous) }
'''
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / 'test.ps1'; script.write_text(harness,encoding='utf-8')
            run = subprocess.run(['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(script),str(source),temporary],capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(run.returncode,0,run.stderr)

    def test_second_instance_runtime_options_are_unique(self):
        source = HERE.parent / 'start_second_instance.ps1'
        harness = r'''
param($Source)
$ErrorActionPreference='Stop'
$ast=[System.Management.Automation.Language.Parser]::ParseFile($Source,[ref]$null,[ref]$null)
$f=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Set-SecondRuntimeOptions'},$true)
if(-not $f){throw 'missing runtime option normalizer'}
Invoke-Expression $f.Extent.Text
$args2=Set-SecondRuntimeOptions '-cp synthetic.jar --spring.profiles.active=local,meta-display --server.port=18180 --management.server.port=18181 --awx.runtime.run-id=main --local-llm.enabled=true' 18190 'second-synthetic'
foreach($key in @('server.port','management.server.port','awx.runtime.run-id','local-llm.enabled')){
 if([regex]::Matches($args2,'--'+[regex]::Escape($key)+'=').Count -ne 1){throw 'duplicate option'}
}
if($args2 -notmatch '--server.port=18190' -or $args2 -notmatch '--spring.profiles.active=local,meta-display'){throw 'runtime option lost'}
'PASS unique runtime options'
'''
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / 'test.ps1'; script.write_text(harness,encoding='utf-8')
            run = subprocess.run(['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(script),str(source)],capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(run.returncode,0,run.stderr)

    def test_second_instance_snapshot_cleanup_is_scoped_and_unowned_stop_refused(self):
        source = HERE.parent / 'start_second_instance.ps1'
        harness = r'''
param($Source,$Fixture)
$ErrorActionPreference='Stop'
$ast=[System.Management.Automation.Language.Parser]::ParseFile($Source,[ref]$null,[ref]$null)
$functions=$ast.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -in @('Remove-SecondSnapshot','Stop-SecondInstance')},$true)
if($functions.Count -ne 2){throw 'missing lifecycle functions'}
foreach($f in $functions){Invoke-Expression $f.Extent.Text}
function Listening($p){return $false}
function Get-CimInstance {return $null}
$snap=Join-Path $Fixture 'db-18190'; New-Item -ItemType Directory $snap -Force|Out-Null
'synthetic'|Set-Content (Join-Path $snap 'lmsdb.mv.db')
$other=Join-Path $Fixture 'db-18191'; New-Item -ItemType Directory $other -Force|Out-Null
Remove-SecondSnapshot $Fixture 18190
if(Test-Path $snap){throw 'snapshot remains'}
if(-not (Test-Path $other)){throw 'other snapshot removed'}
$refused=$false; try{Remove-SecondSnapshot $Fixture 18180}catch{$refused=$true}
if(-not $refused){throw 'main port cleanup accepted'}
$refused=$false; try{Stop-SecondInstance $Fixture 18191}catch{$refused=$true}
if(-not $refused){throw 'unowned stop accepted'}
'PASS lifecycle cleanup scope'
'''
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / 'test.ps1'; script.write_text(harness,encoding='utf-8')
            run = subprocess.run(['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(script),str(source),temporary],capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(run.returncode,0,run.stderr)

    def test_stall_boundary_ack_and_new_event_clear(self):
        replay = module('friction_replay')
        rows = [dict(timestamp='2026-10-11T01:00:00Z', payload=dict(type='function_call', name='collaboration.send_message', call_id='1', arguments=json.dumps({'target':'/root','message':'synthetic'})))]
        self.assertFalse(replay.scan_events(rows, 1791681299)['stalled'])
        self.assertTrue(replay.scan_events(rows, 1791681300)['stalled'])
        rows.append(dict(timestamp='2026-10-11T01:00:01Z', payload=dict(type='function_call_output', call_id='1', output='ack')))
        self.assertTrue(replay.scan_events(rows, 1791681301)['stalled'])
        rows.append(dict(timestamp='2026-10-11T01:01:00Z', payload=dict(type='message', role='assistant')))
        self.assertFalse(replay.scan_events(rows, 1791682300)['stalled'])

    def test_unrelated_target_and_malformed_arguments_do_not_stall(self):
        replay = module('friction_replay')
        for name, arguments in [('some_other_tool', '{"target":"/root"}'), ('collaboration.send_message', '{')]:
            rows = [dict(timestamp='2026-10-11T01:00:00Z', payload=dict(type='function_call', name=name, arguments=arguments))]
            self.assertFalse(replay.scan_events(rows, 1791682300)['stalled'])

    def test_telemetry_preserves_wait_but_completed_task_clears_it(self):
        replay = module('friction_replay')
        rows = [dict(timestamp='2026-10-11T01:00:00Z', payload=dict(type='function_call',name='send_message',call_id='1',arguments='{"target":"/root"}')),
                dict(timestamp='2026-10-11T01:00:01Z',type='event_msg',payload=dict(type='item_completed')),
                dict(timestamp='2026-10-11T01:00:02Z',payload=dict(type='function_call_output',call_id='1',output='ack'))]
        self.assertTrue(replay.scan_events(rows,1791681302)['stalled'])
        rows.append(dict(timestamp='2026-10-11T01:00:03Z',type='event_msg',payload=dict(type='task_complete')))
        self.assertFalse(replay.scan_events(rows,1791681400)['stalled'])

    def test_broadcast_publication_is_idempotent_and_no_kill(self):
        replay = module('friction_replay')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            row = {'session':'synthetic-id','state':'STALL_WAITING_ORCH','lastEventAt':'2026-10-11T01:00:00Z','idleMinutes':16}
            replay.publish_stalls(root, [row])
            replay.publish_stalls(root, [row])
            text = (root / 'data/agent-queue/BROADCAST.md').read_text(encoding='utf-8')
            self.assertEqual(text.count('STALL_WAITING_ORCH'), 1)

    def test_dispatch_preview_appends_budget_and_does_not_launch(self):
        with tempfile.TemporaryDirectory() as temporary:
            brief = Path(temporary) / 'brief.txt'
            brief.write_text('# Repair synthetic script\n- 수정 허용: scripts/synthetic.py\n', encoding='utf-8')
            run = subprocess.run(['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(HERE / 'codex_dispatch.ps1'),'-Brief',str(brief),'-Root',temporary,'-Profile','none','-Preview'],capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(run.returncode,0,run.stderr)
            result = json.loads(run.stdout)
            self.assertIn('120',result['briefText'])
            self.assertIn('compaction 3',result['briefText'])
            self.assertIn('PARTIAL/HOLD',result['briefText'])
            self.assertFalse((Path(temporary) / 'var').exists())


if __name__ == '__main__':
    unittest.main()
