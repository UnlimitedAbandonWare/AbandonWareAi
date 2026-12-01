"""Actual voice-exit cleanup with injected history/cancel failures.

Reuses the existing offline close fixture and cleanup assertions, but executes
audio + actual State exit recognition. No real DB, provider, ASR transport or API.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys

ROOT=Path(r'C:\AbandonWare\demo-1\demo-1\src')
FRAMEWORK=Path('src/test/python/nova_focus_close_history_test.py')
SERVICE=Path('main/java/com/example/lms/assist/NovaFocusService.java')
EXTRA=r'''
 static void voiceExit(String mode)throws Exception{
  var f=busy();var service=f.service();var s=f.slot();
  service.clock=java.time.Clock.fixed(java.time.Instant.ofEpochMilli(1000+s.state.settings.utteranceQuietMs()+2),java.time.ZoneOffset.UTC);
  RuntimeException history=new IllegalStateException("synthetic_history_failure"),adapter=new IllegalStateException("synthetic_adapter_failure");
  if(mode.equals("history")||mode.equals("both")||mode.equals("shared"))service.history.failure=history;
  if(mode.equals("adapter")||mode.equals("both"))service.answers.adapter.failure=adapter;
  if(mode.equals("shared"))service.answers.adapter.failure=history;
  long correction=s.correctionEpoch,context=s.contextEpoch;
  var exit=new ConversateQuestionPolicy.Utterance("voice-exit","voice-exit",1,true,s.state.settings.exitWordOrDefault());
  boolean[] consumed={false};var caught=capture(()->consumed[0]=service.audio("owner","session",1,exit));
  checkCleanup(f,correction,context);
  expect("voice_exit".equals(s.state.view(service.clock.millis()).reason()),"actual State recognizes standalone exit");
  var primary=mode.equals("normal")?null:mode.equals("adapter")?adapter:history;
  expect(caught==primary,"original primary exception remains observable");
  if(primary==null)expect(consumed[0],"successful voice exit is consumed");
  if(caught!=null){expect(caught.getSuppressed().length==(mode.equals("both")?1:0),"secondary exception count and self-suppression preserved");
   if(mode.equals("both"))expect(caught.getSuppressed()[0]==adapter,"adapter error remains suppressed on history error");}
 }
 static void ordinaryFinal()throws Exception{
  var f=busy();var service=f.service();var s=f.slot();long context=s.contextEpoch,correction=s.correctionEpoch;
  boolean consumed=service.audio("owner","session",1,new ConversateQuestionPolicy.Utterance("new-final","new-final",1,true,"ordinary final question"));
  expect(consumed&&s.state.active(),"ordinary final leaves Focus active");
  expect(s.finalized.containsKey("old-source")&&s.finalized.containsKey("new-final"),"ordinary final retains context and reaches facade rememberFinal");
  expect(s.contextEpoch==context&&s.correctionEpoch==correction,"ordinary final does not create a close boundary");
  expect(service.history.terminalCalls==0&&service.answers.adapter.cancelled.isEmpty(),"ordinary final does not cancel generation");
 }
 static void invalidBindings()throws Exception{
  for(String mode:List.of("owner","epoch")){
   var f=busy();var service=f.service();var s=f.slot();var before=s.state.view(1000);long context=s.contextEpoch;
   boolean consumed=service.audio(mode.equals("owner")?"foreign":"owner","session",mode.equals("epoch")?2:1,
     new ConversateQuestionPolicy.Utterance("exit","exit",1,true,s.state.settings.exitWordOrDefault()));
   expect(!consumed,"invalid "+mode+" exit rejected");
   expect(before.equals(s.state.view(1000))&&s.contextEpoch==context&&!s.finalized.isEmpty(),"invalid "+mode+" leaves context and State unchanged");
   expect(service.history.terminalCalls==0&&service.answers.adapter.cancelled.isEmpty(),"invalid "+mode+" performs no cancel");
  }
 }
 public static void main(String[] args){
  for(String mode:List.of("normal","history","adapter","both","shared"))run("voice-exit-"+mode,()->voiceExit(mode));
  run("ordinary-final-control",CloseHistoryRegression::ordinaryFinal);
  run("invalid-binding-controls",CloseHistoryRegression::invalidBindings);
  System.out.println("RESULT {\"pass\":"+passed+",\"fail\":"+failed+",\"assertions\":"+assertions+"}");if(failed>0)System.exit(1);
 }
}
'''
HELPERS=r'''
 boolean maybeCorrect(Slot s,String owner,String assistId,long epoch,ConversateQuestionPolicy.Utterance u,String activation){return false;}
 static void rememberFinal(Slot s,ConversateQuestionPolicy.Utterance u,long now){if(u.isFinal()&&!u.text().isBlank())s.finalized.put(u.utteranceId(),u.text());}
'''

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def main(args):
 root=Path(args.root).resolve();framework=root/FRAMEWORK;framework_sha=sha(framework)
 spec=importlib.util.spec_from_file_location('voice_exit_compile_fixture',framework)
 fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
 source=Path(args.service).resolve() if args.service else root/SERVICE
 text=source.read_text(encoding='utf-8-sig').replace('\r\n','\n')
 anchor='    public boolean audio(String owner,String assistId,long epoch,ConversateQuestionPolicy.Utterance utterance){'
 assert text.count(anchor)==1
 begin=text.index(anchor);end=text.index('    private static void clearTranscript(',begin);audio=text[begin:end]
 assert fixture.SERVICE_FACADE.count('__FRAGMENTS__')==1
 fixture.SERVICE_FACADE=fixture.SERVICE_FACADE.replace('__FRAGMENTS__',HELPERS+audio+'\n__FRAGMENTS__')
 fixture.PROBE=fixture.PROBE[:fixture.PROBE.index(' static void terminalCase(')]+EXTRA
 fixture.__file__=str(Path(__file__).resolve())
 with contextlib.redirect_stdout(io.StringIO()):code=fixture.run(args)
 p=Path(args.out)/'RECEIPT.json';r=json.loads(p.read_text(encoding='utf-8'))
 r['inputs'].append({'path':str(framework),'sha256':framework_sha})
 r['inputsUnchanged']=r['inputsUnchanged'] and sha(framework)==framework_sha
 r['fragments']['audio']={'line':text[:begin].count('\n')+1,'sha256':hashlib.sha256(audio.encode()).hexdigest()}
 r['boundaries']['executed']='actual audio, input/open/owned/cancel/clearTranscript/terminal and full State/helpers; no close API cases rerun'
 r['boundaries']['correction']='maybeCorrect false; no correction provider'
 r['boundaries']['transcript']='synthetic rememberFinal records supplied final; real retention/token/assembly not run'
 r['boundaries']['asrTransport']='NOT_RUN; accepted Utterance supplied directly to actual audio'
 p.write_text(json.dumps(r,indent=2),encoding='utf-8')
 print(json.dumps({'runId':args.run_id,'exit':code,'results':r['results'],'sourceSha256':r['inputs'][0]['sha256'],'runnerSha256':r['runnerSha256'],'inputsUnchanged':r['inputsUnchanged']}))
 return code if r['inputsUnchanged'] else 2

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--root',default=str(ROOT));parser.add_argument('--service');parser.add_argument('--out',required=True);parser.add_argument('--run-id',required=True)
 sys.exit(main(parser.parse_args()))
