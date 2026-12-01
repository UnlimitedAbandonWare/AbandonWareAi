"""CPU-only actual Focus lens projection + actual evidence composer connection.

Compiles the full Focus adapter and the composer's closed compose/helper prefix
(everything before unrelated SupportedExcerpt APIs). Fixed API shapes are reused
from the existing owner regression. No DI, SDK, provider, device, or live server.
"""
from pathlib import Path
import argparse, ast, datetime, hashlib, json, subprocess, sys

ORACLE = r'''package com.example.lms.assist;
import java.util.*;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.EvidenceAnswerComposer;
import com.example.lms.service.guard.EvidenceAwareGuard;
import com.example.lms.service.postprocess.OutputSanitizer;
public class FocusEvidenceLensProbe {
 static int assertions,passed,failed;
 static void check(boolean value,String name){assertions++;if(!value)throw new AssertionError(name);}
 static void test(String name,Runnable body){try{body.run();passed++;System.out.println("PASS "+name);}catch(AssertionError e){failed++;System.out.println("FAIL "+name+" "+e.getMessage());}}
 static final String BODY="The uncertainty principle limits simultaneous precision of position and momentum.";
 static final String TAIL="An unrelated appendix sentence must stay in the source evidence only.";
 static String composed(){return new EvidenceAnswerComposer().compose("uncertainty principle position momentum",List.of(new EvidenceAwareGuard.EvidenceDoc("https://example.invalid/paper","RAW_EVIDENCE_TITLE",BODY+" "+TAIL)),true);}
 static String published(String raw){try{
  var chat=new com.example.lms.service.ChatService(){@Override public com.example.lms.service.ChatResult continueChat(com.example.lms.dto.ChatRequestDto req,Object ignored,com.example.lms.service.ChatConversationContext ctx){super.continueChat(req,ignored,ctx);return new com.example.lms.service.ChatResult(raw,req.getModel(),null);}};
  var adapter=new NovaFocusAnswerService(chat,new com.example.lms.api.PublicRequestBudgetGuard(),new com.example.lms.service.chat.ChatRunRegistry());
  var field=NovaFocusAnswerService.class.getDeclaredField("modelCatalog");field.setAccessible(true);field.set(adapter,new com.example.lms.service.ChatModelCatalogService());
  var selection=new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,com.example.lms.service.ChatModelCatalogService.LUNA,null);
  var memory=new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),selection,1L,400,false,false,NovaFocusSettings.ReasoningPreset.STANDARD,null,null,new com.example.lms.service.AttachmentOwnerIdentity(com.example.lms.service.ChatModelCatalogService.ACCOUNT));
  return adapter.answerResult(null,"uncertainty principle",null,null,memory,null,()->true).text();
 }catch(Exception e){throw new AssertionError(e);}}
 public static void main(String[] args){
  test("actual_composer_final_keeps_explanation_without_raw_appendix",()->{
   TraceStore.clear();String raw=composed();
   check(raw.contains("### 핵심 설명"),"actual producer has explanation");
   check(raw.contains("### 근거(검색 결과)"),"actual producer has evidence appendix");
   check(raw.contains(TAIL),"raw evidence tail present before projection");
   String clean=new OutputSanitizer().sanitize(raw).content();
   String shown=NovaFocusAnswerService.lensText(clean,true);
   check(shown.contains(BODY),"question explanation retained");
   check(!shown.contains("RAW_EVIDENCE_TITLE"),"raw title leaked");
   check(!shown.contains(TAIL),"raw snippet tail leaked");
   check(!shown.contains("근거(검색 결과)"),"evidence appendix heading leaked");
   check(raw.contains("RAW_EVIDENCE_TITLE")&&raw.contains("https://example.invalid/paper"),"original evidence retained");
   check(Boolean.TRUE.equals(TraceStore.get("evidenceAnswerComposer.composed")),"internal diagnostics retained");
  });
  test("cumulative_partial_and_final_use_same_evidence_boundary",()->{
   String raw=composed();String partial=NovaFocusAnswerService.lensText(raw,false);
   check(partial.contains(BODY),"complete answer sentence appears in partial projection");
   check(!partial.contains("RAW_EVIDENCE_TITLE")&&!partial.contains(TAIL),"raw evidence leaked in partial projection");
   check(!partial.contains("**")&&!partial.contains("###"),"markdown removed");
  });
  test("normal_answer_and_after_reference_paragraph_survive",()->{
   String regular="### 양자역학\n**위치와 운동량의 불확정성은 함께 제한됩니다.**\n근거를 비교하면 원리를 설명할 수 있습니다.";
   String shown=NovaFocusAnswerService.lensText(regular,true);
   check(shown.contains("위치와 운동량의 불확정성은 함께 제한됩니다."),"ordinary answer retained");
   check(shown.contains("근거를 비교하면"),"ordinary evidence discussion retained");
   String later=NovaFocusAnswerService.lensText("먼저 답합니다.\n### 근거(검색 결과)\n- **RAW_EVIDENCE_TITLE**: source only.\n\n다음 설명도 답변입니다.",true);
   check(later.contains("먼저 답합니다.")&&later.contains("다음 설명도 답변입니다."),"following answer paragraph retained");
   check(!later.contains("RAW_EVIDENCE_TITLE"),"reference list excluded");
  });
  test("existing_marked_diagnostics_stay_out_of_stream_and_final",()->{
   String answer=BODY+" ";String raw=answer+"<!-- NOVA_TRACE_INJECTED -->\n**Plan/Mode Aux/Guard WebFailSoft**";
   var sanitizer=new OutputSanitizer();String finalBody=sanitizer.sanitize(raw).content();
   check(finalBody.equals(answer.stripTrailing()),"existing final sanitizer excludes injected diagnostics");
   for(int cut=1;cut<=raw.length();cut++){
    String prefix=raw.substring(0,cut);int start=sanitizer.streamingDiagnosticStart(prefix);
    String partial=sanitizer.streamingPrefix(prefix,start);
    check(!partial.contains("NOVA_TRACE")&&!partial.contains("Plan/Mode")&&!partial.contains("WebFailSoft"),"marker-safe cumulative partial "+cut);
   }
  });
  test("guard_envelope_keeps_key_points_without_markerless_diagnostics",()->{
   String raw="## 검색 결과 요약\n상세한 답변을 만들 만큼 **공식 문서가 많지는 않지만**, 관련 자료를 확보했습니다.\n아래 자료의 **스니펫/근거**와 함께, 하단의 **진단(Plan/Mode/Aux/Guard/WebFailSoft)** 을 확인해 주세요.\n\n### 핵심 포인트\n- "+BODY+"\n\n### 참고 자료\n1. **[RAW_EVIDENCE_TITLE]**\n   - "+TAIL+"\n   - https://example.invalid/paper\n\n### 진단\n- rid: synthetic\n- sessionId: synthetic\n- orch.mode: AUTO\n### Fix hints\n- internal only\n";
   String finalBody=NovaFocusAnswerService.lensText(new OutputSanitizer().sanitize(raw).content(),true);
   check(finalBody.contains(BODY),"guard key point retained");
   check(!finalBody.contains("Plan/Mode")&&!finalBody.contains("orch.mode")&&!finalBody.contains("Fix hints"),"markerless guard diagnostic leaked");
   check(!finalBody.contains("RAW_EVIDENCE_TITLE")&&!finalBody.contains(TAIL),"guard evidence leaked");
   String partial=NovaFocusAnswerService.lensText(raw,false);
   check(!partial.contains("Plan/Mode")&&!partial.contains("orch.mode"),"guard diagnostic leaked in cumulative partial");
  });
  test("snippet_only_and_empty_projection_keep_phone_guidance",()->{
   String raw="## 검색 결과 요약\n検索 metadata\n### 참고 자료\n1. **[RAW_EVIDENCE_TITLE]**\n   - "+TAIL+"\n### 진단\n- rid: synthetic\n";
   check(NovaFocusAnswerService.lensText(raw,true).equals("링크와 출처는 휴대폰에서 확인하세요."),"snippet-only projection phone guidance");
   check(NovaFocusAnswerService.lensText(raw,false).isEmpty(),"snippet-only partial waits without leaking");
   check(NovaFocusAnswerService.lensText("### 참고 자료\n- https://example.invalid",true).equals("링크와 출처는 휴대폰에서 확인하세요."),"existing empty projection guidance");
  });
  test("operators_arrays_and_fenced_code_preserved",()->{
   String text="2**3 = 8, 배열 [1, 2]와 [1]은 값입니다.\n```python\nvalues = [1, 2]\npower = 2**3\n### 진단\n```";
   String shown=NovaFocusAnswerService.lensText(text,true);
   check(shown.contains("2**3 = 8"),"exponent operator damaged");
   check(shown.contains("배열 [1, 2]와 [1]"),"array values damaged");
   check(shown.contains("values = [1, 2]")&&shown.contains("power = 2**3"),"fenced code damaged");
   check(shown.contains("### 진단"),"fenced source heading is code");
  });
  test("ordinary_diagnostic_words_are_answer_content",()->{
   String text="### 진단\n의료 진단은 문진과 검사 결과를 종합합니다.\nPlan/Mode와 Aux/Guard는 사용자가 물은 코드 이름입니다.";
   String shown=NovaFocusAnswerService.lensText(text,true);
   check(shown.contains("의료 진단은"),"medical answer erased");
   check(shown.contains("Plan/Mode와 Aux/Guard"),"answer vocabulary globally blocked");
  });
  test("final_adapter_payload_separates_known_evidence_body",()->{
   String raw=composed();String answer=published(raw);
   check(answer.contains(BODY),"adapter retains actual explanation");
   check(!answer.contains("RAW_EVIDENCE_TITLE")&&!answer.contains(TAIL),"Fold payload raw evidence leaked");
   check(!answer.contains("###")&&!answer.contains("**"),"known system envelope syntax leaked");
   check(published("2**3 = 8 and [1, 2].").equals("2**3 = 8 and [1, 2]."),"ordinary Fold payload untouched");
  });
  test("projected_partial_prefix_is_stable_until_final",()->{
   String raw=composed();String completed=NovaFocusAnswerService.lensText(raw,true);String previous="";
   for(int cut=1;cut<=raw.length();cut++){
    String partial=NovaFocusAnswerService.lensText(raw.substring(0,cut),false);
    check(partial.isEmpty()||partial.startsWith(previous),"nonempty cumulative partial regressed at "+cut);
    check(partial.isEmpty()||completed.startsWith(partial),"partial not final prefix at "+cut);
    if(!partial.isEmpty())previous=partial;
   }
   check(!completed.isEmpty(),"completion cannot preserve stale UI via empty payload");
  });
  System.out.println("RESULT {\"passed\":"+passed+",\"failed\":"+failed+",\"assertions\":"+assertions+"}");
  if(failed>0)System.exit(1);
 }
}
'''

parser=argparse.ArgumentParser()
parser.add_argument('--root',required=True)
parser.add_argument('--out',required=True)
parser.add_argument('--source-dir')
args=parser.parse_args()
root=Path(args.root).resolve();out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False)
shadow=Path(args.source_dir).resolve() if args.source_dir else None
def source(rel):
 p=shadow/rel if shadow else None
 return p if p is not None and p.is_file() else root/rel
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
baseline=root/'src/test/python/focus_luna_owner_binding_test.py'
tree=ast.parse(baseline.read_text(encoding='utf-8-sig'))
facades=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(getattr(t,'id','')=='FACADES' for t in n.targets))
facades.update({
 'org/springframework/stereotype/Component.java':'package org.springframework.stereotype;public @interface Component{}',
 'com/example/lms/service/guard/EvidenceAwareGuard.java':'package com.example.lms.service.guard;public class EvidenceAwareGuard{public record EvidenceDoc(String id,String title,String snippet){public String url(){return id;}}}',
 'com/example/lms/util/FutureTechDetector.java':'package com.example.lms.util;public class FutureTechDetector{public static boolean isFutureTechQuery(String q){return false;}}',
 'com/example/lms/trace/SafeRedactor.java':'package com.example.lms.trace;public class SafeRedactor{public static String hash12(String s){return s==null?null:"synthetic-hash";}public static String hashValue(String s){return "synthetic-hash";}public static String redact(String s){return s;}}',
})
inputs=[]
for rel,body in facades.items():
 p=out/'shapes'/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(body,encoding='utf-8');inputs.append(p)
hist=source('main/java/com/example/lms/assist/NovaFocusHistoryService.java');hs=hist.read_text(encoding='utf-8-sig');start=hs.index('    public record Context(');end=hs.index('    @PersistenceContext',start)
p=out/'NovaFocusHistoryService.java';p.write_text('package com.example.lms.assist;import java.util.*;public class NovaFocusHistoryService{public record Pair(long sequence,String turnId,String state,String question,String answer){}'+hs[start:end]+'static String digest(String s){return "shape-digest";}}',encoding='utf-8');inputs.append(p)
producer=source('main/java/com/example/lms/service/rag/EvidenceAnswerComposer.java');ps=producer.read_text(encoding='utf-8-sig');cut=ps.index('    public record SupportedExcerpt(')
p=out/'EvidenceAnswerComposer.java';p.write_text(ps[:cut]+'}\n',encoding='utf-8');inputs.append(p)
relative=['assist/NovaFocusAnswerService.java','assist/NovaFocusAnswer.java','assist/NovaFocusSettings.java','assist/NovaFocusLensMode.java','assist/NovaWakeMatcher.java','assist/FocusMemoryScope.java','service/AttachmentOwnerIdentity.java','llm/RequestedModelSelection.java','llm/ModelSelectionException.java','service/postprocess/OutputSanitizer.java']
inputs.extend(source('main/java/com/example/lms/'+rel) for rel in relative)
oracle=out/'FocusEvidenceLensProbe.java';oracle.write_text(ORACLE,encoding='utf-8');inputs.append(oracle)
before={str(p):sha(p) for p in inputs+[producer,hist,baseline]};classes=out/'classes';classes.mkdir();started=datetime.datetime.now(datetime.timezone.utc).isoformat();commands=[];result=None
for label,argv in [('compile',[r'C:\jdk\jdk-17.0.13\bin\javac.exe','-proc:none','-encoding','UTF-8','-classpath',str(classes),'-d',str(classes),*map(str,inputs)]),('run',[r'C:\jdk\jdk-17.0.13\bin\java.exe','-cp',str(classes),'com.example.lms.assist.FocusEvidenceLensProbe'])]:
 p=subprocess.run(argv,cwd=root,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60);log=p.stdout+p.stderr;(out/(label+'.log')).write_text(log,encoding='utf-8');commands.append({'label':label,'argv':argv,'exit':p.returncode});print(label,p.returncode);print(log[-7000:])
 if label=='run':
  for line in log.splitlines():
   if line.startswith('RESULT '):result=json.loads(line[7:])
 if p.returncode:break
receipt={'runId':out.name,'startedUtc':started,'endedUtc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'commands':commands,'result':result,'inputsSha256':before,'stable':all(sha(Path(p))==h for p,h in before.items()),'oracleSha256':sha(oracle),'runnerSha256':sha(Path(__file__)),'boundary':'Full actual Focus adapter and OutputSanitizer; actual composer compose/helper closure, unrelated SupportedExcerpt APIs excluded. Dependency metadata/API shapes only; no provider/SDK/DI/device/runtime verification.'}
(out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in receipt.items() if k not in ('commands','inputsSha256')}));sys.exit(commands[-1]['exit'])
