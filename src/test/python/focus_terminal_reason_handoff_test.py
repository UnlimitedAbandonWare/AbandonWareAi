"""New-question terminal reason boundary through full actual Focus State.

Virtual time; no microphone, model, device, HTTP, Gradle/JAR, or production Policy.
"""
from pathlib import Path
import argparse,ast,datetime,hashlib,json,subprocess,sys

PROBE=r'''package com.example.lms.assist;
import java.util.*;
public class FocusTerminalReasonProbe {
 static int pass,fail,checks;static void check(boolean b,String why){checks++;if(!b)throw new AssertionError(why);}static void test(String name,Runnable run){try{run.run();pass++;System.out.println("PASS "+name);}catch(AssertionError e){fail++;System.out.println("FAIL "+name+" "+e.getMessage());}}
 static NovaFocusState state(){var d=NovaFocusSettings.defaults();var s=new NovaFocusState("test-server",new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation()));s.open(0,"fold");return s;}
 static ConversateQuestionPolicy.Utterance u(String id,String text){return new ConversateQuestionPolicy.Utterance(id,id,1,true,text);}
 public static void main(String[] args){
  test("new_confirmed_question_clears_old_failure_only_after_capacity_acceptance",()->{var s=state();s.input(u("dg-1","first failed question"),0);var failed=s.tick(1200);s.accepted(failed,"old-turn");s.failed(failed,"llm_failed_unknown");check(s.active()&&s.view(1300).reason().equals("llm_failed_unknown"),"failed request context lost");s.input(u("dg-2","fresh question"),1400);check(s.view(1400).reason().equals("llm_failed_unknown"),"unconfirmed timing cleared error too early");check(s.tick(2600,false)==null&&!s.inFlight(),"capacity false accepted request");check(s.view(2600).reason().equals("llm_failed_unknown"),"waiting for capacity erased old failure");var fresh=s.tick(2600,true);check(fresh!=null&&!fresh.requestId().equals(failed.requestId())&&fresh.question().equals("fresh question"),"fresh request identity changed");s.accepted(fresh,"fresh-turn");System.out.println("OBS phase="+s.view(2600).phase()+" reason="+s.view(2600).reason()+" request="+fresh.requestId());check(s.view(2600).reason().isEmpty(),"accepted fresh question still carries previous terminal failure");});
  test("capture_failure_same_pending_question_keeps_its_own_reason",()->{var s=state();s.input(u("dg-1","데빈 photo question"),0);check(s.tick(1200)==null,"camera bypassed capture wait");var command=s.pendingCommand(1200,0);check(command!=null,"camera command missing");check(s.claimSnapshot(command.requestId(),command.captureId(),"phone",1201)==NovaFocusState.CLAIM_GRANTED,"camera claim failed");check(s.failSnapshot(command.requestId(),command.captureId(),"phone","camera_unavailable",1202),"capture failure not accepted");var fallback=s.tick(1202);check(fallback!=null&&fallback.requestId().equals(command.requestId())&&fallback.images().isEmpty(),"capture failure changed logical request");check(s.view(1202).reason().equals("camera_unavailable"),"same-request text fallback lost current capture failure reason");check(s.diagnostics().get("textFallbacks").equals(1),"capture fallback repeated");});
  System.out.println("RESULT {\"pass\":"+pass+",\"fail\":"+fail+",\"assertions\":"+checks+"}");if(fail>0)System.exit(1);
 }
}'''

parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--out',required=True);parser.add_argument('--state');args=parser.parse_args()
root=Path(args.root).resolve();out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False);classes=out/'classes';classes.mkdir();sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
fixture=root/'src/test/python/nova_focus_close_history_test.py';assert sha(fixture)=='573646be98d7d99fe9fb2b033168d06bf739434fff14de41a80cd9bd0afd2e0c'
tree=ast.parse(fixture.read_text(encoding='utf-8'));facades=next(ast.literal_eval(n.value)for n in tree.body if isinstance(n,ast.Assign)and isinstance(n.targets[0],ast.Name)and n.targets[0].id=='FACADES')
# This literal projection collaborator does not test formatting. The full State view selection executes.
facades['com/example/lms/assist/NovaFocusAnswerService.java']='package com.example.lms.assist;public class NovaFocusAnswerService{static String userAnswerText(String s,boolean done){return s;}static String lensText(String s,boolean done){return s;}}'
files=[];inputs={str(fixture):sha(fixture)}
def write(rel,body):
 p=out/'src'/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(body if isinstance(body,bytes)else body.encode('utf-8'));files.append(p);return p
for name in ['NovaFocusState','NovaFocusSettings','NovaFocusTurnAssembler','NovaWakeMatcher','NovaFocusLensMode']:
 p=Path(args.state).resolve()if name=='NovaFocusState'and args.state else root/'main/java/com/example/lms/assist'/(name+'.java');inputs[str(p)]=sha(p);write('com/example/lms/assist/'+name+'.java',p.read_bytes())
for rel,body in facades.items():write(rel,body)
oracle=write('com/example/lms/assist/FocusTerminalReasonProbe.java',PROBE);inputs[str(oracle)]=sha(oracle)
quote=lambda p:'"'+str(p).replace('\\','/')+'"';argfile=out/'compile.args';argfile.write_text('\n'.join(['-proc:none','-encoding','UTF-8','-classpath',quote(classes),'-d',quote(classes),*map(quote,files)]),encoding='utf-8')
commands=[];result=None;code=0
for label,argv in [('compile',[r'C:\jdk\jdk-17.0.13\bin\javac.exe','@'+str(argfile)]),('run',[r'C:\jdk\jdk-17.0.13\bin\java.exe','-Dfile.encoding=UTF-8','-cp',str(classes),'com.example.lms.assist.FocusTerminalReasonProbe'])]:
 p=subprocess.run(argv,cwd=root,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=40);log=p.stdout+p.stderr;(out/(label+'.log')).write_text(log,encoding='utf-8');commands.append({'label':label,'argv':argv,'exit':p.returncode});print(label,p.returncode,log[-4200:],flush=True);code=p.returncode
 for line in log.splitlines():
  if line.startswith('RESULT '):result=json.loads(line[7:])
 if code:break
receipt={'runId':out.name,'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'commands':commands,'result':result,'oracleSha256':sha(oracle),'runnerSha256':sha(Path(__file__)),'inputsSha256':inputs,'stable':all(sha(Path(p))==h for p,h in inputs.items()),'scope':'Full actual State/Settings/TurnAssembler/WakeMatcher/LensMode. Already admitted synthetic ASR DTOs and virtual clock; original denied Policy not read. Literal history/metadata and identity formatting collaborator. No Session/Bridge/Service worker, actual ASR/model/provider, browser/device, Gradle/JAR or operational request.'}
(out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in receipt.items()if k not in ['commands','inputsSha256']}));sys.exit(code)
