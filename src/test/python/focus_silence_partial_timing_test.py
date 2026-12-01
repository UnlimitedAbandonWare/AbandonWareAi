"""Admitted ASR timing and partial publication through full actual Focus State.

Virtual time; no microphone, model, device, HTTP, Gradle/JAR, or production Policy.
"""
from pathlib import Path
import argparse,ast,datetime,hashlib,json,subprocess,sys

PROBE=r'''package com.example.lms.assist;
import java.util.*;
public class FocusSilenceTimingProbe {
 static int pass,fail,checks;
 static void check(boolean b,String why){checks++;if(!b)throw new AssertionError(why);}
 static void test(String name,Runnable body){try{body.run();pass++;System.out.println("PASS "+name);}catch(AssertionError e){fail++;System.out.println("FAIL "+name+" "+e.getMessage());}}
 static NovaFocusState state(){var d=NovaFocusSettings.defaults();return new NovaFocusState("synthetic-server",new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation()));}
 static ConversateQuestionPolicy.Utterance u(String id,int revision,boolean fin,String text){return new ConversateQuestionPolicy.Utterance(id,id,revision,fin,text);}
 static NovaFocusState.Request finalQuestion(NovaFocusState s,String id,String question,long at){check(s.input(u(id,1,true,question),at),"confirmed event consumed");check(s.tick(at+s.settings.utteranceQuietMs()-1)==null,"final dispatched before configured quiet");var request=s.tick(at+s.settings.utteranceQuietMs());check(request!=null&&request.question().equals(question),"confirmed question did not dispatch once ready");return request;}
 static void completed(NovaFocusState s,NovaFocusState.Request r,String turn,String body,long at){s.accepted(r,turn);s.answer(r,turn,body,turn+"-ticket",at);var v=s.view(at);check(s.receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),"first_visible",at),"first receipt");check(s.receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),"presentation_done",at),"done receipt");}
 static void both(NovaFocusState.View v,String text,String turn,boolean complete){for(String target:List.of("fold","lens")){var view=v.forTarget(target);check(view.answerText().equals(text),target+" view did not expose current safe partial");check(view.turnId().equals(turn),target+" view kept old turn after current partial");check(view.answerComplete()==complete,target+" completion flag wrong");}}
 public static void main(String[] args){
  test("final_delivery_delay_and_250ms_phase_preserve_configured_quiet",()->{
   int quiet=NovaFocusSettings.defaults().utteranceQuietMs();check(quiet==1200,"current source default drift: re-evaluate timing oracle");
   for(int deliveryDelay:new int[]{0,1000}){long min=Long.MAX_VALUE,max=0;
    for(int phase:new int[]{0,199,200,249}){var s=state();s.open(0,"fold");check(s.input(u("dg-1",1,true,"확정 질문"),deliveryDelay),"final consumed");NovaFocusState.Request request=null;long at=phase;
     for(;at<deliveryDelay+quiet+500;at+=250){request=s.tick(at);if(at<deliveryDelay+quiet)check(request==null,"early dispatch");if(request!=null)break;}
     check(request!=null&&request.question().equals("확정 질문"),"question missing after quiet and next tick");check(at-deliveryDelay>=quiet&&at-deliveryDelay<quiet+250,"polling latency outside source contract");check(s.tick(at+5000)==null&&s.accepts(request),"2-5s generation wait lost or duplicated request");check(s.diagnostics().get("captureAttempts").equals(0),"normal question opened camera");min=Math.min(min,at);max=Math.max(max,at);
    }
    System.out.println("OBS finalDeliveryDelayMs="+deliveryDelay+" syntheticDispatchFromAudioEndMinMs="+min+" maxMs="+max+" quietMs="+quiet+" schedulerPhaseMs=0,199,200,249");
    check(min==deliveryDelay+quiet&&max==deliveryDelay+quiet+249,"phase boundary changed");
   }
  });
  test("interim_only_silence_2_3_5_seconds_never_becomes_a_question",()->{var s=state();s.open(0,"fold");s.input(u("dg-1",1,false,"아직 임시 인식"),0);for(long at:new long[]{1000,2000,3000,5000}){check(s.tick(at)==null,"silence promoted interim");check(s.active()&&!s.inFlight()&&s.view(at).draftText().equals("아직 임시 인식"),"interim discarded or Focus closed");}s.input(u("dg-1",2,true,"최종 확정 인식"),5000);check(s.tick(6199)==null,"late final bypassed quiet");check(s.tick(6200).question().equals("최종 확정 인식"),"late final never recovered");});
  test("resumed_speech_after_2_to_5_second_gap_keeps_full_final",()->{var s=state();s.open(0,"fold");s.input(u("dg-1",1,false,"질문 앞부분"),1000);check(s.tick(3000)==null,"two-second pause finalized partial");s.input(u("dg-1",2,false,"질문 앞부분과 이어지는 말"),4000);check(s.tick(6000)==null,"resumed partial dispatched");s.input(u("dg-1",3,true,"질문 앞부분과 이어지는 말의 전체 확정 질문"),9000);check(s.tick(10199)==null,"final quiet shortened");check(s.tick(10200).question().equals("질문 앞부분과 이어지는 말의 전체 확정 질문"),"resumed utterance lost text");});
  test("first_answer_partial_survives_2_and_5_second_model_gaps",()->{var s=state();s.open(0,"fold");var r=finalQuestion(s,"dg-1","첫 질문",1000);s.accepted(r,"turn-1");long first=2300;s.foldPartial(r,"turn-1","첫 문장입니다.");both(s.view(first),"첫 문장입니다.","turn-1",false);long version=s.view(first).answerVersion();for(long gap:new long[]{2000,5000}){check(s.tick(first+gap)==null&&s.accepts(r),"model pause cancelled current request");both(s.view(first+gap),"첫 문장입니다.","turn-1",false);}s.foldPartial(r,"turn-1","첫 문장입니다. 이어지는 문장입니다.");s.answer(r,"turn-1","첫 문장입니다. 이어지는 문장입니다. 최종입니다.","new-ticket",7400);both(s.view(7400),"첫 문장입니다. 이어지는 문장입니다. 최종입니다.","turn-1",true);check(s.view(7400).answerVersion()==version,"partial/final version changed");});
  test("followup_first_partial_replaces_retained_answer_without_waiting_for_final",()->{var s=state();s.open(0,"fold");var old=finalQuestion(s,"dg-1","이전 질문",0);completed(s,old,"old-turn","이전 답변입니다.",1300);var next=finalQuestion(s,"dg-2","새 질문",2000);s.accepted(next,"new-turn");check(s.view(3200).answerText().equals("이전 답변입니다."),"old answer should stay until a current partial exists");s.foldPartial(next,"new-turn","새 답변 첫 문장입니다.");var early=s.view(3300);System.out.println("OBS followupHasPartial="+s.hasPartial(next)+" visibleTurn="+early.turnId()+" visibleAnswer="+early.answerText()+" complete="+early.answerComplete());both(early,"새 답변 첫 문장입니다.","new-turn",false);check(early.questionText().equals("새 질문"),"partial shown under old question");long version=early.answerVersion();for(long at:new long[]{5300,8300}){check(s.tick(at)==null&&s.accepts(next),"followup paused request lost");both(s.view(at),"새 답변 첫 문장입니다.","new-turn",false);}s.answer(next,"new-turn","새 답변 첫 문장입니다. 최종 답변입니다.","new-ticket",8400);both(s.view(8400),"새 답변 첫 문장입니다. 최종 답변입니다.","new-turn",true);check(s.view(8400).answerVersion()==version,"followup partial and final use different versions");});
  test("failed_followup_partial_keeps_recovery_answer_and_rejects_late_chunks",()->{var s=state();s.open(0,"fold");var old=finalQuestion(s,"dg-1","이전 질문",0);completed(s,old,"old-turn","이전 답변입니다.",1300);var next=finalQuestion(s,"dg-2","다음 질문",2000);s.accepted(next,"new-turn");s.foldPartial(next,"new-turn","부분 답변입니다.");s.failed(next,"synthetic_provider_failed");both(s.view(5400),"이전 답변입니다.","old-turn",true);check(s.active()&&!s.inFlight()&&s.view(5400).reason().equals("synthetic_provider_failed"),"failure changed active/recovery state");s.foldPartial(next,"new-turn","부분 답변입니다. 늦은 덮어쓰기");both(s.view(5401),"이전 답변입니다.","old-turn",true);var fresh=finalQuestion(s,"dg-3","재개 질문",5500);s.accepted(fresh,"fresh-turn");s.foldPartial(fresh,"fresh-turn","재개 답변입니다.");both(s.view(6800),"재개 답변입니다.","fresh-turn",false);});
  test("explicit_close_during_pause_fences_late_partial_and_allows_fresh_question",()->{var s=state();s.open(0,"fold");var r=finalQuestion(s,"dg-1","질문",0);s.accepted(r,"old-turn");s.foldPartial(r,"old-turn","부분 답변입니다.");s.close("user_closed");s.foldPartial(r,"old-turn","부분 답변입니다. 늦은 문장");check(!s.active()&&s.view(6200).answerText().isEmpty(),"closed stream republished");s.open(6500,"fold");var fresh=finalQuestion(s,"dg-2","새 활성화 질문",7000);s.accepted(fresh,"fresh-turn");s.foldPartial(fresh,"fresh-turn","새 활성화 답변입니다.");both(s.view(8300),"새 활성화 답변입니다.","fresh-turn",false);});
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
oracle=write('com/example/lms/assist/FocusSilenceTimingProbe.java',PROBE);inputs[str(oracle)]=sha(oracle)
quote=lambda p:'"'+str(p).replace('\\','/')+'"';argfile=out/'compile.args';argfile.write_text('\n'.join(['-proc:none','-encoding','UTF-8','-classpath',quote(classes),'-d',quote(classes),*map(quote,files)]),encoding='utf-8')
commands=[];result=None;code=0
for label,argv in [('compile',[r'C:\jdk\jdk-17.0.13\bin\javac.exe','@'+str(argfile)]),('run',[r'C:\jdk\jdk-17.0.13\bin\java.exe','-Dfile.encoding=UTF-8','-cp',str(classes),'com.example.lms.assist.FocusSilenceTimingProbe'])]:
 p=subprocess.run(argv,cwd=root,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=40);log=p.stdout+p.stderr;(out/(label+'.log')).write_text(log,encoding='utf-8');commands.append({'label':label,'argv':argv,'exit':p.returncode});print(label,p.returncode,log[-4200:],flush=True);code=p.returncode
 for line in log.splitlines():
  if line.startswith('RESULT '):result=json.loads(line[7:])
 if code:break
receipt={'runId':out.name,'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'commands':commands,'result':result,'oracleSha256':sha(oracle),'runnerSha256':sha(Path(__file__)),'inputsSha256':inputs,'stable':all(sha(Path(p))==h for p,h in inputs.items()),'scope':'Full actual State/Settings/TurnAssembler/WakeMatcher/LensMode. Already admitted synthetic ASR DTOs and virtual clock; original denied Policy not read. Literal history/metadata and identity formatting collaborator. No Session/Bridge/Service worker, actual ASR/model/provider, browser/device, Gradle/JAR or operational request.'}
(out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in receipt.items()if k not in ['commands','inputsSha256']}));sys.exit(code)
