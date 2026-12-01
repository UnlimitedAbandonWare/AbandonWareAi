"""Offline actual-State recovery/presentation snapshot contract."""
import argparse,ast,datetime,hashlib,json,subprocess,sys
from pathlib import Path

ROOT=Path(r'C:\AbandonWare\demo-1\demo-1\src')
PREFIX=Path('main/java/com/example/lms/assist')
FRAMEWORK=Path('src/test/python/nova_focus_close_history_test.py')
PROBE=r'''
package com.example.lms.assist;
import java.util.*;
public class RecoveredPresentation {
 static int pass,fail,checks;static List<String> errors;
 static final NovaFocusSettings.Presentation OLD=new NovaFocusSettings.Presentation(true,80,4,true,2000,400);
 static final NovaFocusSettings.Presentation NEXT=new NovaFocusSettings.Presentation(false,160,8,false,15000,1000);
 interface Test {void run();}
 static void expect(boolean value,String name){checks++;if(!value)errors.add(name);}
 static void require(boolean value,String name){if(!value)throw new AssertionError("HARNESS "+name);}
 static void run(String name,Test test){errors=new ArrayList<>();try{test.run();}catch(Throwable x){errors.add(x.toString());x.printStackTrace(System.out);}
  if(errors.isEmpty()){pass++;System.out.println("PASS "+name);}else{fail++;System.out.println("FAIL "+name+" "+errors);}}
 static NovaFocusSettings settings(NovaFocusSettings.Presentation p){return new NovaFocusSettings(true,"Nova",500,20000,3000,p);}
 static ConversateQuestionPolicy.Utterance u(String id,String text){return new ConversateQuestionPolicy.Utterance(id,id,1,true,text);}
 record Fixture(NovaFocusState state,NovaFocusState.View original,NovaFocusState.Request next){}
 static Fixture fixture(){
  var s=new NovaFocusState("recovery-test",settings(OLD));s.open(0,"fold");s.input(u("q1","first question"),0);
  var first=s.tick(500);require(first!=null,"first request ready");s.accepted(first,"turn-1");s.answer(first,"turn-1","old answer","old-ticket",600);
  var original=s.view(600);require(OLD.equals(original.presentation()),"old answer has its accepted snapshot");
  s.configure(settings(NEXT),700);s.input(u("q2","second question"),800);var next=s.tick(1300);
  require(next!=null,"second request ready");s.accepted(next,"turn-2");
  require(s.view(1300).answerText().equals("old answer")&&OLD.equals(s.view(1300).presentation()),"thinking exposes retained old pair with old snapshot");
  return new Fixture(s,original,next);
 }
 static void recovered(String mode){
  var f=fixture();var s=f.state();long now=1400;
  if(mode.equals("failure"))s.failed(f.next(),"synthetic_generation_failure");
  else if(mode.equals("timeout")){now=91300;s.tick(now);}
  else s.suspend("output_lost");
  var restored=s.view(now);
  expect(restored.active()&&!s.inFlight(),"failed request leaves active idle conversation");
  expect(restored.answerText().equals(f.original().answerText())&&restored.questionText().equals(f.original().questionText()),"old question and answer restored");
  expect(restored.turnId().equals(f.original().turnId())&&restored.answerVersion()==f.original().answerVersion(),"old answer identity restored");
  expect(restored.presentation().equals(f.original().presentation()),"restored answer keeps its accepted presentation snapshot");
  expect(s.settings.effectivePresentation().equals(NEXT),"saved next-question settings are not rolled back");
  if(!mode.equals("suspend"))s.suspend("output_lost");
  s.resume("resumed-ticket",now+10);var resumed=s.view(now+10);
  expect(resumed.presentation().equals(OLD),"transport resume keeps old answer presentation");
  expect(!s.receipt(resumed.serverInstanceId(),resumed.activationId(),resumed.turnId(),resumed.answerVersion(),"old-ticket","first_visible",now+20),"pre-resume ticket remains stale");
  expect(s.receipt(resumed.serverInstanceId(),resumed.activationId(),resumed.turnId(),resumed.answerVersion(),"resumed-ticket","first_visible",now+20),"new first-visible accepted");
  expect(s.receipt(resumed.serverInstanceId(),resumed.activationId(),resumed.turnId(),resumed.answerVersion(),"resumed-ticket","presentation_done",now+20),"new done accepted");
  s.tick(now+20+1999);expect(s.view(now+2019).phase().equals("PRESENTING"),"original hold not ended early");
  s.tick(now+20+2000);expect(s.view(now+2020).phase().equals("WAITING"),"restored answer uses original 2000ms hold rather than failed request 15000ms");
  System.out.println("OBSERVATION "+mode+" recoveredHold="+restored.presentation().tailHoldMs()+" expectedHold=2000 phaseAtOldDeadline="+s.view(now+2020).phase());
  s.input(u("q3","third question"),now+2100);var third=s.tick(now+2600);expect(third!=null,"new final question proceeds after recovery");
  if(third!=null){s.accepted(third,"turn-3");s.answer(third,"turn-3","third answer","third-ticket",now+2601);
   expect(s.view(now+2601).presentation().equals(NEXT),"a successful new answer still uses saved NEXT settings");}
 }
 static void successfulNext(){var f=fixture();var s=f.state();s.answer(f.next(),"turn-2","new answer","new-ticket",1400);var v=s.view(1400);
  expect(v.answerText().equals("new answer")&&v.turnId().equals("turn-2"),"successful next answer replaces retained pair");
  expect(v.presentation().equals(NEXT),"successful next answer uses its accepted new snapshot");expect(s.active()&&!s.inFlight(),"success remains active and frees model slot");}
 static void noRetained(){var s=new NovaFocusState("recovery-test",settings(NEXT));s.open(0,"fold");s.input(u("first","first question"),0);var r=s.tick(500);require(r!=null,"first request ready");s.accepted(r,"first-turn");s.failed(r,"synthetic_failure");
  expect(s.view(600).answerText().isEmpty(),"no previous answer is invented");expect(s.view(600).presentation().equals(NEXT),"no-retained failure keeps current snapshot");expect(s.active()&&!s.inFlight(),"no-retained failure stays ready for new speech");}
 public static void main(String[] args){for(String mode:List.of("failure","timeout","suspend"))run("recovered-"+mode,()->recovered(mode));run("successful-next-control",RecoveredPresentation::successfulNext);run("no-retained-control",RecoveredPresentation::noRetained);
  System.out.println("RESULT {\"pass\":"+pass+",\"fail\":"+fail+",\"assertions\":"+checks+"}");if(fail>0)System.exit(1);}
}
'''

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def main(args):
 root=Path(args.root).resolve();out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False)
 classes=out/'classes';classes.mkdir();source=out/'src';files=[];inputs=[]
 framework=root/FRAMEWORK;tree=ast.parse(framework.read_text(encoding='utf-8'));framework_sha=sha(framework)
 facades=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='FACADES')
 def write(rel,raw):
  p=source/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw if isinstance(raw,bytes) else raw.encode('utf-8'));files.append(p)
 for name in ['NovaFocusState','NovaFocusSettings','NovaFocusTurnAssembler','NovaWakeMatcher','NovaFocusLensMode']:
  p=Path(args.state).resolve() if name=='NovaFocusState' and args.state else root/PREFIX/(name+'.java')
  raw=p.read_bytes();inputs.append({'path':str(p),'sha256':hashlib.sha256(raw).hexdigest()});write('com/example/lms/assist/'+name+'.java',raw)
 for rel,body in facades.items():write(rel,body)
 write('com/example/lms/assist/RecoveredPresentation.java',PROBE)
 inputs.append({'path':str(framework),'sha256':framework_sha})
 quote=lambda p:'"'+str(p).replace('\\','/')+'"'
 argfile=out/'compile.args';argfile.write_text('\n'.join(['-proc:none','-encoding','UTF-8','-classpath',quote(classes),'-d',quote(classes),*map(quote,files)]),encoding='utf-8')
 commands=[];result_data=None;code=0
 for name,argv in [('compile',[r'C:\jdk\jdk-17.0.13\bin\javac.exe','@'+str(argfile)]),('run',[r'C:\jdk\jdk-17.0.13\bin\java.exe','-cp',str(classes),'com.example.lms.assist.RecoveredPresentation'])]:
  start=datetime.datetime.now(datetime.timezone.utc).isoformat();p=subprocess.run(argv,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=40)
  log=p.stdout+p.stderr;(out/(name+'.log')).write_text(log,encoding='utf-8');commands.append({'name':name,'argv':argv,'exit':p.returncode,'startedUtc':start,'endedUtc':datetime.datetime.now(datetime.timezone.utc).isoformat()});code=p.returncode
  if name=='run':
   for line in log.splitlines():
    if line.startswith('RESULT '):result_data=json.loads(line[7:])
  if code:break
 stable=all(sha(Path(x['path']))==x['sha256'] for x in inputs)
 receipt={'runId':args.run_id,'commands':commands,'results':result_data,'runnerSha256':sha(Path(__file__)),'inputs':inputs,'inputsUnchanged':stable,'probeSha256':hashlib.sha256(PROBE.encode()).hexdigest(),'generated':[{'path':str(p.relative_to(out)),'sha256':sha(p)} for p in files],'boundaries':{'actual':'whole State and four helpers','policy':'handwritten ACCEPTED facade literals from existing framework; original Policy never read','history':'digest/clip facade only, no DB','modelServiceHttpAsrBrowserDevice':'NOT_RUN','clock':'explicit State timestamps, no sleeps','productWrites':0,'leaseActions':0,'externalCalls':0}}
 (out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({'runId':args.run_id,'exit':code,'results':result_data,'runnerSha256':receipt['runnerSha256'],'stateSha256':inputs[0]['sha256'],'inputsUnchanged':stable}))
 if result_data is None:print(log)
 return code if stable else 2

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--root',default=str(ROOT));parser.add_argument('--state');parser.add_argument('--out',required=True);parser.add_argument('--run-id',required=True)
 sys.exit(main(parser.parse_args()))
