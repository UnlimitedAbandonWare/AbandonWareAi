"""Actual future-tech producer -> Focus qualifier preservation, CPU-only.

Runs the existing projection oracle unchanged, then compiles the same full
adapter inputs with the actual FutureTechDetector instead of its fixed false
shape. No provider/SDK/HTTP/device. The known invalid trace-after-cleanup fixture
from independent review is not copied or treated as a product contract.
"""
from pathlib import Path
import argparse,datetime,hashlib,json,subprocess,sys

ORACLE=r'''package com.example.lms.assist;
import java.util.*;
import com.example.lms.service.rag.EvidenceAnswerComposer;
import com.example.lms.service.guard.EvidenceAwareGuard;
import com.example.lms.service.postprocess.OutputSanitizer;
public class FocusEvidenceCaveatProbe {
 static int passed,failed,assertions;
 static final String QUERY="prototype sensor leak battery";
 static final String CLAIM="The sensor supports continuous operation for 48 hours.";
 static final String TAIL="Unrelated appendix material is kept with the raw evidence.";
 static void check(boolean b,String why){assertions++;if(!b)throw new AssertionError(why);}
 static void test(String name,Runnable body){try{body.run();passed++;System.out.println("PASS "+name);}catch(AssertionError e){failed++;System.out.println("FAIL "+name+" "+e.getMessage());}}
 static boolean caveat(String s){return s.contains("공식 발표 전")&&(s.contains("루머")||s.contains("유출")||s.contains("미확정"));}
 static String raw(String snippet){return new EvidenceAnswerComposer().compose(QUERY,List.of(new EvidenceAwareGuard.EvidenceDoc("https://example.invalid/synthetic-leak","RAW_EVIDENCE_TITLE",snippet)),true);}
 public static void main(String[] args){
  String raw=raw(CLAIM+" "+TAIL);String sanitized=new OutputSanitizer().sanitize(raw).content();
  String fold=FocusEvidenceLensProbe.published(sanitized);String lens=NovaFocusAnswerService.lensText(fold,true);
  System.out.println("OBSERVED rawCaveat="+caveat(raw)+" foldCaveat="+caveat(fold)+" lensCaveat="+caveat(lens));
  test("actual_detector_composer_qualifies_synthetic_claim",()->{
   check(com.example.lms.util.FutureTechDetector.isFutureTechQuery(QUERY),"actual future detector");
   check(caveat(raw)&&raw.contains("### 핵심 설명")&&raw.contains(CLAIM),"producer qualification and claim");
   check(raw.contains("### 근거(검색 결과)")&&raw.contains(TAIL),"producer keeps raw evidence appendix");
  });
  test("fold_preserves_short_uncertainty_with_claim",()->{
   check(fold.contains(CLAIM),"claim retained");check(caveat(fold),"Fold lost uncertainty qualifier");
   check(fold.indexOf("공식 발표 전")<fold.indexOf(CLAIM),"qualification precedes the claim");
   check(!fold.contains("RAW_EVIDENCE_TITLE")&&!fold.contains(TAIL)&&!fold.contains("https://"),"raw appendix stays separate");
   check(!fold.contains("###")&&!fold.contains("Plan/Mode")&&!fold.contains("WebFailSoft"),"diagnostics stay separate");
  });
  test("lens_preserves_same_qualification_without_duplication",()->{
   check(lens.contains(CLAIM),"claim retained");check(caveat(lens),"Lens lost uncertainty qualifier");
   check(lens.indexOf("공식 발표 전")==lens.lastIndexOf("공식 발표 전"),"qualification appears once");
   check(lens.equals(fold),"second surface projection is idempotent");
  });
  test("partial_never_publishes_unqualified_claim_and_final_prefix_stays_stable",()->{
   String completed=NovaFocusAnswerService.lensText(raw,true);String previous="";
   for(int i=1;i<=raw.length();i++){
    String partial=NovaFocusAnswerService.lensText(raw.substring(0,i),false);
    check(partial.isEmpty()||partial.startsWith(previous),"cumulative prefix regressed at "+i);
    check(partial.isEmpty()||completed.startsWith(partial),"final prefix differs at "+i);
    check(!partial.contains(CLAIM)||caveat(partial),"partial claim missing qualifier at "+i);
    if(!partial.isEmpty())previous=partial;
   }
   check(caveat(completed)&&completed.contains(CLAIM),"completed direct Lens retains both");
  });
  test("ordinary_answer_does_not_gain_a_rumor_notice",()->{
   String ordinary=FocusEvidenceLensProbe.composed();
   check(!com.example.lms.util.FutureTechDetector.isFutureTechQuery("uncertainty principle position momentum"),"actual detector ordinary control");
   check(!caveat(FocusEvidenceLensProbe.published(ordinary)),"ordinary answer must not get invented uncertainty");
   check(FocusEvidenceLensProbe.published("2**3 = 8 and [1, 2].").equals("2**3 = 8 and [1, 2]."),"normal answer stays exact");
  });
  test("no_explanation_keeps_existing_nonempty_phone_guidance",()->{
   String shortRaw=raw("sensor 48h.");check(!shortRaw.contains("### 핵심 설명"),"no explanatory sentence fixture");
   String only=FocusEvidenceLensProbe.published(shortRaw);
   check(only.equals("링크와 출처는 휴대폰에서 확인하세요."),"source-only final uses existing guidance");
   check(NovaFocusAnswerService.lensText(shortRaw,false).isEmpty(),"source-only partial stays private");
  });
  System.out.println("RESULT {\"passed\":"+passed+",\"failed\":"+failed+",\"assertions\":"+assertions+"}");
  if(failed>0)System.exit(1);
 }
}
'''

parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--out',required=True);parser.add_argument('--source-dir');args=parser.parse_args()
root=Path(args.root).resolve();out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False);sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
baseline=root/'src/test/python/focus_evidence_lens_projection_test.py'
assert sha(baseline)=='2a4cd223261132ae05881bac37925d3e33a5327e69cb0790c8ae3fcdc60576e8','prior oracle changed'
basecmd=[sys.executable,'-B',str(baseline),'--root',str(root),'--out',str(out/'projection')]
if args.source_dir:basecmd+=['--source-dir',args.source_dir]
commands=[];started=datetime.datetime.now(datetime.timezone.utc).isoformat()
def run(label,argv):
 p=subprocess.run(argv,cwd=root,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60);text=p.stdout+p.stderr;(out/(label+'.log')).write_text(text,encoding='utf-8');commands.append({'label':label,'argv':argv,'exit':p.returncode});print(label,p.returncode);print(text[-4500:]);return p.returncode,text
code,_=run('unchanged-projection',basecmd)
if code:sys.exit(code)
base=json.loads((out/'projection/RECEIPT.json').read_text(encoding='utf-8'));assert base['result']=={'passed':10,'failed':0,'assertions':1141}
oracle=out/'FocusEvidenceCaveatProbe.java';oracle.write_text(ORACLE,encoding='utf-8')
detector=root/'main/java/com/example/lms/util/FutureTechDetector.java';shape=out/'projection/shapes/com/example/lms/util/FutureTechDetector.java'
argv=[s for s in base['commands'][0]['argv'] if Path(s)!=shape]+[str(detector),str(oracle)]
assert str(shape) not in argv and str(detector) in argv
before={**base['inputsSha256'],str(detector):sha(detector),str(oracle):sha(oracle),str(baseline):sha(baseline)}
code,_=run('caveat-compile',argv);result=None
if code==0:
 code,text=run('caveat-run',[r'C:\jdk\jdk-17.0.13\bin\java.exe','-cp',str(out/'projection/classes'),'com.example.lms.assist.FocusEvidenceCaveatProbe'])
 for line in text.splitlines():
  if line.startswith('RESULT '):result=json.loads(line[7:])
receipt={'runId':out.name,'startedUtc':started,'endedUtc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'commands':commands,'results':result,'existingProjection':base['result'],'existingOracleSha256':base['oracleSha256'],'oracleSha256':sha(oracle),'runnerSha256':sha(Path(__file__)),'inputsSha256':before,'stable':all(sha(Path(p))==h for p,h in before.items()),'scope':'Actual full adapter and sanitizer, actual composer compose/helper closure and FutureTechDetector; fixed local API/metadata shapes. No provider/SDK/HTTP/device. Synthetic claim only.'}
(out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in receipt.items() if k not in ['commands','inputsSha256']}));sys.exit(code)
