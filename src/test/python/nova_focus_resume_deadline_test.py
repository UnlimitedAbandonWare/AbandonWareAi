"""Source-linked Service suspend/attach/rendered and State display-deadline tests.

CPU-only: actual methods/full State, synthetic repositories/provider/diagnostics.
Model publication is supplied via actual State.answer; no worker/API/HTTP/device.
"""
import argparse,ast,datetime,hashlib,json,subprocess,sys
from pathlib import Path

ROOT=Path(r'C:\AbandonWare\demo-1\demo-1\src')
PREFIX=Path('main/java/com/example/lms/assist')
FRAMEWORK=Path('src/test/python/nova_focus_close_history_test.py')
SCAFFOLD=r'''
package com.example.lms.assist;
import java.util.*;import java.time.*;
public class NovaFocusService {
 static class TestClock extends Clock {long now;public java.time.ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(java.time.ZoneId zone){return this;}public Instant instant(){return Instant.ofEpochMilli(now);}public long millis(){return now;}}
 final TestClock clock=new TestClock();final String server="resume-source-link";
 final java.security.SecureRandom random=new java.security.SecureRandom();
 final Map<String,Slot> sessions=new HashMap<>(),scopes=new HashMap<>();
 final FakeHistory history=new FakeHistory();final FakeProvider answers=new FakeProvider();FakeCorrection transcriptCorrection;
 final List<String> emitted=new ArrayList<>();
 static class FakeCorrection {void reset(String scope){}}
 static class Slot {
  final String owner,channel;String assistId="session";final boolean guest;
  long epoch=1,lastSeen,contextEpoch=1,guestExpiresAt=Long.MAX_VALUE,correctionEpoch,settingsVersion;
  final NovaFocusState state;Map<String,Object> answerDiagnostics=Map.of();
  final Map<String,Object> finalized=new HashMap<>();final ArrayDeque<Object> recent=new ArrayDeque<>();
  Object observation,preparedContext;String preparedRequestId,pendingTurn;Long room;boolean suspended,busy;
  Slot(String owner,String channel,String server,NovaFocusSettings settings){this.owner=owner;this.channel=channel;guest=owner.equals("guest");state=new NovaFocusState(server,settings);}
 }
 static class FakeHistory {
  int openCalls,terminalCalls,recoverCalls;
  Long open(String owner,String channel){openCalls++;return 41L;}
  boolean terminal(String owner,String channel,String turn,String state,String answer){terminalCalls++;return true;}
  NovaFocusHistoryService.Settings settings(String owner,String channel){return new NovaFocusHistoryService.Settings(0,NovaFocusSettings.defaults());}
  void recover(String owner,String channel){recoverCalls++;}
 }
 static class FakeAdapter {void cancel(Long room){}}
 static class FakeProvider {FakeAdapter adapter=new FakeAdapter();FakeAdapter getIfAvailable(){return adapter;}}
 static class GuestDemoIdentity {
  static final long TTL_MS=600000;static boolean isGuest(String owner){return owner.equals("guest");}
  static NovaFocusSettings settings(int n){return NovaFocusSettings.defaults();}
  static RuntimeException failure(org.springframework.http.HttpStatus status,String reason){return new IllegalArgumentException(reason);}
 }
 Map<String,Object> startDiagnostic(Slot s){return Map.of();}
 Map<String,Object> terminalDiagnostic(Slot s,Object o,String status,String reason){return Map.of();}
 Map<String,Object> closedDiagnostic(Slot s,String reason){return Map.of();}
 Map<String,Object> diagnostic(Slot s,Object o,String stage,String status,String reason){return Map.of("stage",stage);}
 void emitDiagnostic(Map<String,Object> event,String source){if(event!=null&&!event.isEmpty())emitted.add(source);}
__FRAGMENTS__
}
'''
PROBE=r'''
package com.example.lms.assist;
import java.util.*;
public class ResumeDeadline {
 static int pass,fail,checks;static List<String> errors;
 static final NovaFocusSettings.Presentation OLD=new NovaFocusSettings.Presentation(true,160,4,true,2000,400);
 static final NovaFocusSettings.Presentation NEXT=new NovaFocusSettings.Presentation(true,50,8,false,15000,1000);
 static final String ORIGINAL_TICKET="a".repeat(64);static final long RESUME=1000000;
 interface Test {void run()throws Exception;}
 static void expect(boolean value,String label){checks++;if(!value)errors.add(label);}
 static void require(boolean value,String label){if(!value)throw new AssertionError("HARNESS "+label);}
 static void run(String name,Test test){errors=new ArrayList<>();try{test.run();}catch(Throwable x){errors.add(x.toString());x.printStackTrace(System.out);}
  if(errors.isEmpty()){pass++;System.out.println("PASS "+name);}else{fail++;System.out.println("FAIL "+name+" "+errors);}}
 static NovaFocusSettings settings(NovaFocusSettings.Presentation p)throws Exception{
  var d=NovaFocusSettings.defaults();var components=NovaFocusSettings.class.getRecordComponents();Object[] values=new Object[components.length];Class<?>[] types=new Class<?>[components.length];
  for(int i=0;i<components.length;i++){var c=components[i];types[i]=c.getType();values[i]=c.getAccessor().invoke(d);switch(c.getName()){
   case "enabled"->values[i]=true;case "presentation"->values[i]=p;case "utteranceQuietMs"->values[i]=500;case "answerLengthChars"->values[i]=800;default->{}
  }}return NovaFocusSettings.class.getDeclaredConstructor(types).newInstance(values);
 }
 static ConversateQuestionPolicy.Utterance u(String id){return new ConversateQuestionPolicy.Utterance(id,id,1,true,"synthetic "+id);}
 record Fixture(NovaFocusService service,NovaFocusService.Slot slot,NovaFocusState.View original){}
 static Fixture published(int chars,boolean failNext,boolean configureBeforePublish)throws Exception{
  var service=new NovaFocusService();var s=new NovaFocusService.Slot("owner","channel",service.server,settings(OLD));
  service.sessions.put("session",s);service.scopes.put(NovaFocusHistoryService.scope("owner","channel"),s);service.open("owner","session",1,"fold","NOVA");
  s.state.input(u("first"),0);var first=s.state.tick(500);require(first!=null&&first.answerLengthChars()==800,"accepted bounded 800-char request");s.state.accepted(first,"turn-first");
  if(configureBeforePublish)s.state.configure(settings(NEXT),550);
  service.clock.now=600;s.state.answer(first,"turn-first","가".repeat(chars),ORIGINAL_TICKET,600);var original=service.view("owner","session",1);
  require(original.presentation().equals(OLD)&&original.answerText().length()==chars,"published answer keeps accepted presentation and text");
  if(failNext){s.state.configure(settings(NEXT),700);s.state.input(u("second"),800);var second=s.state.tick(1300);require(second!=null,"followup ready");s.state.accepted(second,"turn-second");s.state.failed(second,"synthetic_failure");
   require(s.state.view(1400).turnId().equals(original.turnId())&&s.state.view(1400).presentation().equals(OLD),"previous presentation patch restored old pair");}
  return new Fixture(service,s,original);
 }
 static NovaFocusState.View resume(Fixture f){
  var svc=f.service();svc.clock.now=1500;svc.suspend("owner","session",2,"output_lost");require(f.slot().suspended,"actual Service suspended");
  svc.clock.now=RESUME;svc.attach("owner","channel","session",2);require(!f.slot().suspended,"actual attach resumed existing scope");
  return svc.view("owner","session",2);
 }
 static boolean receipt(Fixture f,NovaFocusState.View view,String ticket,String event){return f.service().rendered(new NovaFocusService.Receipt(view.serverInstanceId(),view.activationId(),view.turnId(),view.answerVersion(),ticket,event));}
 static void linkedTicket()throws Exception{
  var f=published(12,true,false);var v=resume(f);var svc=f.service();
  expect(v.turnId().equals(f.original().turnId())&&v.answerVersion()==f.original().answerVersion(),"resume ticket belongs to retained answer identity");
  expect(v.answerText().equals(f.original().answerText())&&v.presentation().equals(OLD),"retained text and OLD presentation stay together through actual Service");
  expect(v.renderReceiptTicket().matches("[a-f0-9]{64}")&&!v.renderReceiptTicket().equals(ORIGINAL_TICKET),"attach rotates a real 32-byte receipt ticket");
  expect(svc.view("owner","session",1)==null,"old session epoch remains fenced");
  expect(!receipt(f,v,ORIGINAL_TICKET,"first_visible"),"old ticket rejected");
  expect(!svc.rendered(new NovaFocusService.Receipt(v.serverInstanceId(),v.activationId(),"wrong-turn",v.answerVersion(),v.renderReceiptTicket(),"first_visible")),"current ticket cannot authorize another turn");
  expect(!svc.rendered(new NovaFocusService.Receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion()+1,v.renderReceiptTicket(),"first_visible")),"current ticket cannot authorize another answer version");
  svc.clock.now=RESUME+10;expect(receipt(f,v,v.renderReceiptTicket(),"first_visible"),"matching new first-visible accepted");expect(receipt(f,v,v.renderReceiptTicket(),"presentation_done"),"matching done accepted");
  f.slot().state.tick(RESUME+2010);expect(svc.view("owner","session",2).phase().equals("WAITING"),"OLD 2000ms hold retained despite saved NEXT 15000ms");
  expect(f.slot().state.settings.effectivePresentation().equals(NEXT),"saved NEXT settings unchanged");
 }
 static void longResumed()throws Exception{
  var f=published(800,true,false);var v=resume(f);var svc=f.service();svc.clock.now=RESUME+10;
  expect(receipt(f,v,v.renderReceiptTicket(),"first_visible"),"long answer first-visible accepted");
  svc.clock.now=RESUME+50000;svc.attach("owner","channel","session",2);expect(svc.view("owner","session",2).renderReceiptTicket().equals(v.renderReceiptTicket()),"ordinary repeated attach does not rotate or renew ticket");
  svc.clock.now=RESUME+188000;f.slot().state.tick(svc.clock.now,false);var before=svc.view("owner","session",2);
  expect(before.renderReceiptTicket().equals(v.renderReceiptTicket()),"long resumed ticket remains valid inside accepted OLD display budget");
  expect(!before.reason().equals("presentation_unconfirmed"),"valid long display is not marked unconfirmed at fixed 120 seconds");
  expect(receipt(f,v,v.renderReceiptTicket(),"presentation_done"),"late done inside bounded OLD budget is accepted");
  System.out.println("OBSERVATION resumed-long at=188000 expectedBudget=248000 ticketPresent="+!before.renderReceiptTicket().isEmpty());
 }
 static void publicationSnapshot()throws Exception{
  var f=published(800,false,true);var svc=f.service();var v=f.original();
  expect(v.presentation().equals(OLD),"publication exposes accepted OLD snapshot after settings change");svc.clock.now=610;expect(receipt(f,v,ORIGINAL_TICKET,"first_visible"),"publication first-visible accepted");
  svc.clock.now=600+188000;f.slot().state.tick(svc.clock.now,false);var before=svc.view("owner","session",1);
  expect(before.renderReceiptTicket().equals(ORIGINAL_TICKET),"publication budget uses accepted OLD timing rather than current NEXT timing");
  expect(receipt(f,v,ORIGINAL_TICKET,"presentation_done"),"publication late done inside OLD budget accepted");
 }
 static void boundedExpiry()throws Exception{
  var f=published(800,true,false);var v=resume(f);var svc=f.service();svc.clock.now=RESUME+1000;expect(receipt(f,v,v.renderReceiptTicket(),"first_visible"),"expiry control starts presentation");
  svc.clock.now=RESUME+248000-1;f.slot().state.tick(svc.clock.now,false);expect(svc.view("owner","session",2).renderReceiptTicket().equals(v.renderReceiptTicket()),"ticket survives until bounded OLD deadline");
  svc.clock.now=RESUME+248000;f.slot().state.tick(svc.clock.now,false);var expired=svc.view("owner","session",2);
  expect(expired.renderReceiptTicket().isEmpty()&&expired.reason().equals("presentation_unconfirmed"),"unconfirmed ticket expires at finite length-based deadline");
  expect(expired.active()&&expired.answerText().equals(f.original().answerText()),"expiry preserves answer and active conversation");expect(!receipt(f,v,v.renderReceiptTicket(),"presentation_done"),"expired done remains rejected");
 }
 static void shortControl()throws Exception{
  var f=published(1,false,false);var v=resume(f);var svc=f.service();svc.clock.now=RESUME+119999;f.slot().state.tick(svc.clock.now,false);
  expect(svc.view("owner","session",2).renderReceiptTicket().equals(v.renderReceiptTicket()),"short answer retains minimum grace");
  svc.clock.now=RESUME+120160;f.slot().state.tick(svc.clock.now,false);expect(svc.view("owner","session",2).renderReceiptTicket().isEmpty(),"short answer still expires promptly");
 }
 static void noAnswer()throws Exception{
  var svc=new NovaFocusService();var s=new NovaFocusService.Slot("owner","channel",svc.server,settings(OLD));svc.sessions.put("session",s);svc.scopes.put(NovaFocusHistoryService.scope("owner","channel"),s);svc.open("owner","session",1,"fold","NOVA");
  svc.suspend("owner","session",2,"output_lost");svc.clock.now=RESUME;svc.attach("owner","channel","session",2);var v=svc.view("owner","session",2);
  expect(v.active()&&v.phase().equals("WAITING")&&v.answerText().isEmpty(),"empty resume waits for speech without inventing answer");expect(v.renderReceiptTicket().isEmpty(),"empty resume has no receipt authority");
 }
 public static void main(String[] args){run("service-restored-answer-ticket-binding",ResumeDeadline::linkedTicket);run("long-resume-deadline",ResumeDeadline::longResumed);run("accepted-publication-deadline",ResumeDeadline::publicationSnapshot);run("finite-unconfirmed-expiry",ResumeDeadline::boundedExpiry);run("short-answer-control",ResumeDeadline::shortControl);run("no-answer-control",ResumeDeadline::noAnswer);
  System.out.println("RESULT {\"pass\":"+pass+",\"fail\":"+fail+",\"assertions\":"+checks+"}");if(fail>0)System.exit(1);}
}
'''

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def main(args):
 root=Path(args.root).resolve();out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False);classes=out/'classes';classes.mkdir();files=[];inputs=[];fragments={}
 framework=root/FRAMEWORK;tree=ast.parse(framework.read_text(encoding='utf-8'));facades=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='FACADES')
 service_path=root/PREFIX/'NovaFocusService.java';service_raw=service_path.read_bytes();service=service_raw.decode('utf-8-sig').replace('\r\n','\n')
 def extract(name,left,right):
  assert service.count(left)==1,name;a=service.index(left);b=service.index(right,a);part=service[a:b];fragments[name]={'line':service[:a].count('\n')+1,'sha256':hashlib.sha256(part.encode()).hexdigest()};return part
 spans=[('attach','    public synchronized void attach(String owner,String channel,String assistId,long epoch) {','    synchronized void attachGuest('),('owned','    private Slot owned(','    public void defaultTarget('),('open','    public NovaFocusState.View open(String owner,String assistId,long epoch,String target) {','    /** 안경 손짓 선택'),('view','    public NovaFocusState.View view(String owner,String assistId,long epoch){','    public void close(String owner,String assistId,long epoch,String reason)'),('suspendCancel','    void suspend(String owner,String assistId,long epoch,String reason){','    public record Receipt('),('receipt','    public record Receipt(','    void maintain(){'),('terminal','    private boolean terminal(Slot s,String id,String state,String answer){','    private void generate('),('clearTranscript','    private static void clearTranscript(Slot s){','    private static void pruneTranscript(')]
 def write(rel,raw):
  p=out/'src'/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw if isinstance(raw,bytes) else raw.encode('utf-8'));files.append(p)
 write('com/example/lms/assist/NovaFocusService.java',SCAFFOLD.replace('__FRAGMENTS__','\n'.join(extract(*row) for row in spans)))
 for name in ['NovaFocusState','NovaFocusSettings','NovaFocusTurnAssembler','NovaWakeMatcher','NovaFocusLensMode']:
  p=Path(args.state).resolve() if name=='NovaFocusState' and args.state else root/PREFIX/(name+'.java');raw=p.read_bytes();inputs.append({'path':str(p),'sha256':hashlib.sha256(raw).hexdigest()});write('com/example/lms/assist/'+name+'.java',raw)
 inputs.extend([{'path':str(service_path),'sha256':hashlib.sha256(service_raw).hexdigest()},{'path':str(framework),'sha256':sha(framework)}])
 for rel,body in facades.items():
  if rel.endswith('/NovaFocusHistoryService.java'):
   anchor='public class NovaFocusHistoryService {';assert body.count(anchor)==1;body=body.replace(anchor,anchor+' public record Settings(long settingsVersion,NovaFocusSettings settings){} static String scope(String owner,String channel){return owner+":"+channel;}')
  write(rel,body)
 write('com/example/lms/assist/ResumeDeadline.java',PROBE)
 quote=lambda p:'"'+str(p).replace('\\','/')+'"';argfile=out/'compile.args';argfile.write_text('\n'.join(['-proc:none','-encoding','UTF-8','-classpath',quote(classes),'-d',quote(classes),*map(quote,files)]),encoding='utf-8')
 commands=[];result_data=None;code=0
 for name,argv in [('compile',[r'C:\jdk\jdk-17.0.13\bin\javac.exe','@'+str(argfile)]),('run',[r'C:\jdk\jdk-17.0.13\bin\java.exe','-cp',str(classes),'com.example.lms.assist.ResumeDeadline'])]:
  start=datetime.datetime.now(datetime.timezone.utc).isoformat();p=subprocess.run(argv,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=40);log=p.stdout+p.stderr;(out/(name+'.log')).write_text(log,encoding='utf-8');commands.append({'name':name,'argv':argv,'exit':p.returncode,'startedUtc':start,'endedUtc':datetime.datetime.now(datetime.timezone.utc).isoformat()});code=p.returncode
  if name=='run':
   for line in log.splitlines():
    if line.startswith('RESULT '):result_data=json.loads(line[7:])
  if code:break
 stable=all(sha(Path(x['path']))==x['sha256'] for x in inputs)
 receipt={'runId':args.run_id,'commands':commands,'results':result_data,'runnerSha256':sha(Path(__file__)),'inputs':inputs,'inputsUnchanged':stable,'serviceFragments':fragments,'probeSha256':hashlib.sha256(PROBE.encode()).hexdigest(),'generated':[{'path':str(p.relative_to(out)),'sha256':sha(p)} for p in files],'boundaries':{'actual':'Service attach/owned/open/view/suspend/cancel/rendered/terminal/clearTranscript excerpts plus full State/helpers','publication':'actual State.answer/failure supplied directly; generate/worker/model not run','scope':'cached existing owner/channel Slot only; new-scope settings/recover branch not exercised','historyProviderDiagnostics':'synthetic collaborators; no DB/provider calls','clock':'explicit TestClock and State.tick; Service scheduler/HTTP/browser/device not run','policy':'handwritten accepted facade literal; original Policy not read','productWrites':0,'externalCalls':0}}
 (out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({'runId':args.run_id,'exit':code,'results':result_data,'runnerSha256':receipt['runnerSha256'],'stateSha256':inputs[0]['sha256'],'serviceSha256':inputs[5]['sha256'],'inputsUnchanged':stable}))
 if result_data is None:print(log)
 return code if stable else 2

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--root',default=str(ROOT));parser.add_argument('--state');parser.add_argument('--out',required=True);parser.add_argument('--run-id',required=True)
 sys.exit(main(parser.parse_args()))
