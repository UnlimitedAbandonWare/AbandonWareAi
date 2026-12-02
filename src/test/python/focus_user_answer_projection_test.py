"""CPU-only actual View publication boundary on Fold and Lens; no full State/DI/runtime.

Compiles the actual View record and full adapter, with literal unused State type
shapes. Runs existing evidence/caveat oracles unchanged before the new boundary.
"""
from pathlib import Path
import argparse,base64,datetime,hashlib,json,subprocess,sys

ORACLE=r'''package com.example.lms.assist;
import java.util.*;
import com.example.lms.learning.gemini.GeminiGateway;
public class FocusUserAnswerProbe {
 static int passed,failed,assertions;
 static void check(boolean b,String why){assertions++;if(!b)throw new AssertionError(why);}
 static void test(String n,Runnable body){try{body.run();passed++;System.out.println("PASS "+n);}catch(AssertionError e){failed++;System.out.println("FAIL "+n+" "+e.getMessage());}}
 static NovaFocusState.View raw(String text,boolean complete, GeminiGateway.GroundedAnswer carrier){return new NovaFocusState.View("boot","activation","turn",2,1,true,"PRESENTING","","synthetic question",text,"fold","ticket",1000,null,null,false,false,text.length(),carrier,complete);}
 static String shown(String text,boolean complete,String target){return raw(text,complete,null).forTarget(target).answerText();}
 static void emit(String target,String kind,String text){System.out.println("FRAME "+target+" "+kind+" "+Base64.getEncoder().encodeToString(text.getBytes(java.nio.charset.StandardCharsets.UTF_8)));}
 public static void main(String[] args){
  test("both_surfaces_hide_urls_and_reference_appendix",()->{
   String text="**위치와 운동량의 불확정성은 함께 제한됩니다.** [설명](https://example.invalid/paper)\n### 출처\n- https://example.invalid/raw";
   for(String t:List.of("fold","lens")){String s=shown(text,true,t);check(s.contains("위치와 운동량"),t+" core answer");check(!s.contains("https://")&&!s.contains("example.invalid")&&!s.contains("###")&&!s.contains("**"),t+" URL or raw formatting leaked");}
  });
  test("grounded_internal_original_retained_public_carrier_removed",()->{
   String text=FocusEvidenceLensProbe.composed();var carrier=new GeminiGateway.GroundedAnswer(){public String originalText(){return text;}};
   var original=raw(text,true,carrier);
   for(String t:List.of("fold","lens")){var v=original.forTarget(t);check(v.answerText().contains(FocusEvidenceLensProbe.BODY),t+" grounded core absent");check(v.grounding()==null,t+" raw source renderer still reachable");check(!v.answerText().contains(FocusEvidenceLensProbe.TAIL)&&!v.answerText().contains("RAW_EVIDENCE_TITLE"),t+" appendix leaked");check(!v.hasMoreOnFold(),t+" invites hidden phone details");}
   check(original.answerText().equals(text)&&original.grounding()==carrier,"internal view changed");check(carrier.originalText().equals(text),"grounding original changed");
  });
  test("source_only_final_is_nonempty_without_phone_source_instruction",()->{
   String text="## 검색 결과 요약\n### 참고 자료\n1. raw snippet.\n### 진단\n- rid: synthetic";
   for(String t:List.of("fold","lens")){String s=shown(text,true,t);check(!s.isBlank(),t+" empty final retains old answer");check(!s.contains("휴대폰")&&!s.contains("raw snippet")&&!s.contains("진단"),t+" obsolete guide/raw body");check(shown(text,false,t).isEmpty(),t+" source-only partial leaked");}
  });
  test("address_only_code_final_does_not_preserve_previous_answer",()->{
   for(String t:List.of("fold","lens")){String s=shown("```text\nhttps://example.invalid/raw\n```",true,t);check(!s.isBlank(),t+" address-only final became empty");check(!s.contains("https://")&&!s.contains("휴대폰"),t+" address/obsolete guide leaked");}
  });
  test("code_addresses_removed_operators_arrays_and_safety_retained",()->{
   String text="자전거는 정차한 후 사용하세요.\n```python\nendpoint = \"https://example.invalid/data\"\nvalues = [1, 2]\npower = 2**3\n```";
   for(String t:List.of("fold","lens")){String s=shown(text,true,t);check(!s.contains("https://")&&!s.contains("example.invalid"),t+" code URL leaked");check(s.contains("values = [1, 2]")&&s.contains("power = 2**3"),t+" code damaged");check(s.contains("정차한 후 사용하세요."),t+" safety removed");}
  });
  test("uncertainty_and_diagnostics_separation_survive_public_projection",()->{
   String text=FocusEvidenceCaveatProbe.raw(FocusEvidenceCaveatProbe.CLAIM+" "+FocusEvidenceCaveatProbe.TAIL);
   for(String t:List.of("fold","lens")){String s=shown(text,true,t);check(FocusEvidenceCaveatProbe.caveat(s),t+" uncertainty lost");check(s.contains(FocusEvidenceCaveatProbe.CLAIM),t+" claim lost");check(!s.contains(FocusEvidenceCaveatProbe.TAIL)&&!s.contains("https://"),t+" evidence leaked");}
  });
  test("receipt_destination_and_turn_identity_stay_unchanged",()->{
   var original=raw("정상 답변입니다.",true,null);
   for(String t:List.of("fold","lens")){var v=original.forTarget(t);check(v.turnId().equals(original.turnId())&&v.answerVersion()==original.answerVersion(),t+" identity changed");check(v.renderTarget().equals("fold"),t+" receipt destination changed");check(Objects.equals(v.renderReceiptTicket(),t.equals("fold")?"ticket":null),t+" ticket scope changed");}
  });
  test("cumulative_partial_final_are_prefix_compatible_on_both_surfaces",()->{
   String text=FocusEvidenceCaveatProbe.raw(FocusEvidenceCaveatProbe.CLAIM+" "+FocusEvidenceCaveatProbe.TAIL);
   for(String t:List.of("fold","lens")){String completed=shown(text,true,t),prev="";for(int i=1;i<=text.length();i++){String s=shown(text.substring(0,i),false,t);check(s.isEmpty()||s.startsWith(prev),t+" partial regressed at "+i);check(s.isEmpty()||completed.startsWith(s),t+" final incompatible at "+i);check(!s.contains("https://")&&!s.contains("RAW_EVIDENCE_TITLE"),t+" partial leak at "+i);if(!s.isEmpty())prev=s;}}
  });
  for(String t:List.of("fold","lens")){String text=FocusEvidenceLensProbe.composed(),prev="";for(int i=1;i<=text.length();i++){String s=shown(text.substring(0,i),false,t);if(!s.equals(prev)){emit(t,"partial",s);prev=s;}}emit(t,"final",shown(text,true,t));emit(t,"snippet-final",shown("### 출처\n- https://example.invalid/raw",true,t));}
  System.out.println("RESULT {\"passed\":"+passed+",\"failed\":"+failed+",\"assertions\":"+assertions+"}");if(failed>0)System.exit(1);
 }
}'''

parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--out',required=True);parser.add_argument('--source-dir');args=parser.parse_args()
root=Path(args.root).resolve();out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False);shadow=Path(args.source_dir) if args.source_dir else None
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def source(rel):
 p=shadow/rel if shadow else None
 return p if p and p.is_file() else root/rel
commands=[];started=datetime.datetime.now(datetime.timezone.utc).isoformat()
def run(label,argv):
 p=subprocess.run(argv,cwd=root,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60);log=p.stdout+p.stderr;(out/(label+'.log')).write_text(log,encoding='utf-8');commands.append({'label':label,'argv':argv,'exit':p.returncode});print(label,p.returncode,log[-2800:],flush=True);return p.returncode,log
prior=root/'src/test/python/focus_evidence_caveat_test.py';assert sha(prior)=='584bbbc5b8bdee9649f56b0474d267309093a05102e085fe5f7592184da7ee29'
cmd=[sys.executable,'-B',str(prior),'--root',str(root),'--out',str(out/'existing')]
if shadow:cmd+=['--source-dir',str(shadow)]
code,_=run('preserved-evidence-caveat',cmd)
if code:sys.exit(code)
base=json.loads((out/'existing/RECEIPT.json').read_text(encoding='utf-8'))
state=source('main/java/com/example/lms/assist/NovaFocusState.java');text=state.read_text(encoding='utf-8-sig');start=text.index('    record View(');end=text.index('    /** 안경 손짓',start)
view=out/'NovaFocusState.java';view.write_text('package com.example.lms.assist;import java.util.*;public class NovaFocusState{public record SnapImage(String source,String imageBase64,String imageMediaType){} record Gesture(){} record Luna(){}\n'+text[start:end]+'}\n',encoding='utf-8')
oracle=out/'FocusUserAnswerProbe.java';oracle.write_text(ORACLE,encoding='utf-8')
shape=out/'existing/projection/shapes/com/example/lms/assist/NovaFocusState.java'
argv=[s for s in base['commands'][1]['argv'] if Path(s)!=shape]+[str(view),str(oracle)]
before={**base['inputsSha256'],str(state):sha(state),str(view):sha(view),str(oracle):sha(oracle)}
code,_=run('public-view-compile',argv);result=None;frames={t:{'partial':[]}for t in ['fold','lens']}
if code==0:
 code,log=run('public-view-run',[r'C:\jdk\jdk-17.0.13\bin\java.exe','-cp',str(out/'existing/projection/classes'),'com.example.lms.assist.FocusUserAnswerProbe'])
 for line in log.splitlines():
  if line.startswith('RESULT '):result=json.loads(line[7:])
  if line.startswith('FRAME '):
   _,target,kind,value=line.split(' ',3);value=base64.b64decode(value).decode('utf-8')
   if kind=='partial':frames[target][kind].append(value)
   else:frames[target][kind]=value
for t,f in frames.items():(out/(t+'-frames.json')).write_text(json.dumps(f),encoding='utf-8')
receipt={'runId':out.name,'startedUtc':started,'endedUtc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'commands':commands,'result':result,'oracleSha256':sha(oracle),'runnerSha256':sha(Path(__file__)),'inputsSha256':before,'stable':all(sha(Path(p))==h for p,h in before.items()),'existingProjection':base['existingProjection'],'existingCaveat':base['results'],'scope':'Actual View record publication methods and full adapter; unrelated State and API dependencies are literal shapes. Actual producer closure and future detector. CPU synthetic only; no full State/DI/provider/runtime/device.'}
(out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in receipt.items()if k not in ['commands','inputsSha256']}));sys.exit(code)
