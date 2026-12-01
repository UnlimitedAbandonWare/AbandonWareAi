"""Actual photo-result boundary; frozen independent oracle plus camera controls. No Gradle/JAR or provider."""
from pathlib import Path
import argparse,datetime,hashlib,json,subprocess,sys
ORACLE='package com.example.lms.assist;\nimport java.util.*;import com.example.lms.service.*;import com.example.lms.dto.ChatRequestDto;\npublic class FocusVisionOuterProbe {\n static int passed,failed,checks;static void check(boolean ok,String message){checks++;if(!ok)throw new AssertionError(message);}static void test(String name,Runnable run){try{run.run();passed++;System.out.println("PASS "+name);}catch(AssertionError error){failed++;System.out.println("FAIL "+name+" "+error.getMessage());}}\n static class Chat extends FocusVisionTextFallbackProbe.Chat {\n  boolean visionAvailable;\n  Chat(boolean available){unavailable=false;visionAvailable=available;}\n  @Override public ChatResult continueChat(ChatRequestDto req,Object ignored,ChatConversationContext ctx){var result=super.continueChat(req,ignored,ctx);boolean image=req.getImageBase64()!=null&&!req.getImageBase64().isBlank();return image?new ChatResult(visionAvailable?"SNAPSHOT_USABLE: 1 | visible\\n사진 설명":"vision unavailable",visionAvailable?req.getModel():"vision:unavailable",null):result;}\n }\n public static void main(String[] args){\n  String raw="기본 설명을 해 주세요. matrix[0][1]";var chat=new Chat(false);var fallback=CameraOuterDispatch.run(FocusVisionTextFallbackProbe.adapter(chat),raw,FocusVisionTextFallbackProbe.ONE,FocusVisionTextFallbackProbe.memory(false));\n  System.out.println("OBS unavailable images="+chat.seen.stream().filter(r->r.getImageBase64()!=null).count()+" text="+chat.seen.stream().filter(r->r.getImageBase64()==null).count()+" total="+chat.seen.size()+" markerSeen="+fallback.verdict().markerSeen()+" imagesUsed="+fallback.imagesUsed());\n  test("completed_text_fallback_does_not_restart_photo_verdict",()->{check(fallback.answer().startsWith("사진 분석 모델이 준비되지 않아 사진 없이 답변합니다."),"honest fallback missing");check(chat.seen.stream().filter(r->r.getImageBase64()==null).allMatch(r->raw.equals(r.getMessage())),"original question damaged");check(chat.seen.size()==2,"expected one unavailable image attempt plus one text retry; observed "+chat.seen.size());});\n  test("image_free_answer_does_not_claim_photo_used",()->check(fallback.imagesUsed()==null||fallback.imagesUsed().equals(List.of()),"image-free result reports imagesUsed="+fallback.imagesUsed()));\n  test("successful_photo_with_marker_keeps_one_call_and_proven_source",()->{var good=new Chat(true);var result=CameraOuterDispatch.run(FocusVisionTextFallbackProbe.adapter(good),raw,FocusVisionTextFallbackProbe.ONE,FocusVisionTextFallbackProbe.memory(false));check(good.seen.size()==1,"successful photo retried");check(result.verdict().markerSeen()&&!result.verdict().allUnusable(),"valid marker lost");check(result.imagesUsed().equals(List.of("phone")),"successful photo provenance lost");});\n  test("ordinary_text_does_not_gain_photo_retry_or_verdict",()->{var good=new Chat(false);var result=CameraOuterDispatch.run(FocusVisionTextFallbackProbe.adapter(good),raw,List.of(),FocusVisionTextFallbackProbe.memory(false));check(good.seen.size()==1,"ordinary text retried");check(result.verdict()==null&&result.imagesUsed()==null,"ordinary text acquired photo provenance");check(good.seen.get(0).getMessage().equals(raw),"ordinary text changed");});\n  System.out.println("RESULT {\\"pass\\":"+passed+",\\"fail\\":"+failed+",\\"assertions\\":"+checks+"}");if(failed>0)System.exit(1);\n }\n}'
CONTROLS=r'''package com.example.lms.assist;
import java.util.*;import com.example.lms.service.*;import com.example.lms.dto.ChatRequestDto;
public class FocusVisionUsageControls {
 static int passed,failed,checks;static void check(boolean ok,String message){checks++;if(!ok)throw new AssertionError(message);}static void test(String name,Runnable run){try{run.run();passed++;System.out.println("PASS "+name);}catch(AssertionError error){failed++;System.out.println("FAIL "+name+" "+error.getMessage());}}
 static class Chat extends FocusVisionTextFallbackProbe.Chat {
  final int mode;Chat(int mode){this.mode=mode;unavailable=false;}
  @Override public ChatResult continueChat(ChatRequestDto req,Object ignored,ChatConversationContext ctx){super.continueChat(req,ignored,ctx);int n=seen.size();boolean image=req.getImageBase64()!=null;
   if(!image)return new ChatResult(mode==2?"SNAPSHOT_UNUSABLE\n이 문자열의 의미를 설명합니다.":"텍스트 응답",req.getModel(),null);
   if(mode==0)return new ChatResult(n==1?"마커 없는 사진 답변":"SNAPSHOT_USABLE: 1 | visible\n사진 답변",req.getModel(),null);
   if(mode==1&&n==1)return new ChatResult("마커 없는 사진 답변",req.getModel(),null);
   if(mode==4)return new ChatResult("SNAPSHOT_UNUSABLE: 1 | unreadable",req.getModel(),null);
   return new ChatResult("vision unavailable","vision:unavailable",null);
  }
 }
 static CameraOuterDispatch.Observation run(Chat chat,List<NovaFocusState.SnapImage> images){return CameraOuterDispatch.run(FocusVisionTextFallbackProbe.adapter(chat),FocusVisionTextFallbackProbe.RAW,images,FocusVisionTextFallbackProbe.memory(false));}
 public static void main(String[] args){
  test("real_image_missing_marker_keeps_one_verdict_retry",()->{var chat=new Chat(0);var result=run(chat,FocusVisionTextFallbackProbe.ONE);check(chat.seen.size()==2,"marker retry count changed");check(chat.seen.stream().allMatch(r->r.getImageBase64()!=null),"real photo switched to text");check(chat.seen.get(1).getMessage().contains("직전 답변에 판정 마커가 빠졌다"),"strict reminder lost");check(result.verdict().markerSeen()&&result.imagesUsed().equals(List.of("phone")),"real photo verdict/provenance lost");});
  test("image_free_result_after_verdict_retry_reports_no_image",()->{var chat=new Chat(1);var result=run(chat,FocusVisionTextFallbackProbe.ONE);check(chat.seen.size()==3,"expected first image then unavailable image plus text");check(chat.seen.get(2).getMessage().equals(FocusVisionTextFallbackProbe.RAW),"reminder or photo instruction leaked");check(result.imagesUsed().equals(List.of()),"second result retained image provenance");check(!result.verdict().allUnusable(),"text recovery rejected as photo");});
  test("text_fallback_body_is_not_reinterpreted_as_photo_verdict",()->{var chat=new Chat(2);var result=run(chat,FocusVisionTextFallbackProbe.ONE);check(chat.seen.size()==2,"text fallback repeated");check(!result.verdict().allUnusable()&&!result.verdict().markerSeen(),"text-only body became image verdict");check(result.answer().contains("SNAPSHOT_UNUSABLE\n"),"text-only answer rewritten by image parser");check(result.imagesUsed().equals(List.of()),"text-only answer claims image");});
  test("dual_image_fallback_preserves_submission_but_no_usage",()->{var chat=new Chat(3);var images=List.of(FocusVisionTextFallbackProbe.ONE.get(0),new NovaFocusState.SnapImage("glasses","REVG","image/jpeg"));var result=run(chat,images);check(chat.seen.size()==2,"dual unavailable attempt repeated");check(chat.seen.get(0).getImages().size()==2&&chat.seen.get(1).getImages()==null,"dual image payload changed");check(result.imagesUsed().equals(List.of()),"dual fallback claims use");check(com.example.lms.search.TraceStore.get("focus.snapshot.sourcesSubmitted").equals(List.of("phone","glasses")),"submitted sources lost");});
  test("real_unusable_photo_still_reaches_rejection_verdict",()->{var chat=new Chat(4);var result=run(chat,FocusVisionTextFallbackProbe.ONE);check(chat.seen.size()==1,"explicit unusable photo retried");check(result.verdict().markerSeen()&&result.verdict().allUnusable(),"real unusable verdict bypassed");});
  System.out.println("RESULT {\"pass\":"+passed+",\"fail\":"+failed+",\"assertions\":"+checks+"}");if(failed>0)System.exit(1);
 }
}'''

parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--out',required=True);parser.add_argument('--source-dir');args=parser.parse_args()
root=Path(args.root).resolve();out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False);shadow=Path(args.source_dir)if args.source_dir else None;sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def source(rel):
 p=shadow/rel if shadow else None
 return p if p and p.is_file()else root/rel
commands=[];started=datetime.datetime.now(datetime.timezone.utc).isoformat()
def run(label,argv):
 p=subprocess.run(argv,cwd=root,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60);log=p.stdout+p.stderr;(out/(label+'.log')).write_text(log,encoding='utf-8');commands.append({'label':label,'argv':argv,'exit':p.returncode});print(label,p.returncode,log[-2200:],flush=True);return p.returncode,log
prior=root/'src/test/python/focus_vision_text_fallback_test.py';assert sha(prior)=='ceaca3ca3d2f5081ab10f65fd02e9ed546689123edb877a31e5afa24e4aeb0f9'
cmd=[sys.executable,'-B',str(prior),'--root',str(root),'--out',str(out/'existing')]
if shadow:cmd+=['--source-dir',str(shadow)]
code,_=run('unchanged-question-retry-owner-strict',cmd)
if code:sys.exit(code)
base=json.loads((out/'existing/RECEIPT.json').read_text(encoding='utf-8'));service=source('main/java/com/example/lms/assist/NovaFocusService.java');s=service.read_text(encoding='utf-8-sig')
start=s.index('            var result=answerWithRetry(s,request,accepted,memory,scope,observation,adapter,keptImages);');end=s.index('            synchronized(s){',start);outer=s[start:end]
start=s.index('                if(verdict!=null){',end);end=s.index('                s.answerDiagnostics=',start);trace=s[start:end]
start=s.index('    private static final java.util.regex.Pattern SNAPSHOT_MARK');end=s.index('    @Override @PreDestroy public void close(){',start);parser_source=s[start:end]
wrapper='''package com.example.lms.assist;import java.util.*;public class CameraOuterDispatch {
 record Request(String question,List<NovaFocusState.SnapImage> images){}
 record Observation(String answer,SnapshotVerdict verdict,Object imagesUsed){}
 static NovaFocusAnswer.Result answerWithRetry(Object s,Request request,Object accepted,NovaFocusHistoryService.Context memory,Object scope,Object observation,NovaFocusAnswer adapter,List<NovaFocusState.SnapImage> images){return answerWithRetry(s,request,accepted,memory,scope,observation,adapter,images,false);}
 static NovaFocusAnswer.Result answerWithRetry(Object s,Request request,Object accepted,NovaFocusHistoryService.Context memory,Object scope,Object observation,NovaFocusAnswer adapter,List<NovaFocusState.SnapImage> images,boolean reminder){return CameraDispatch.call(adapter,request.question(),images,memory,reminder,()->true);}
 static Observation run(NovaFocusAnswer adapter,String raw,List<NovaFocusState.SnapImage> keptImages,NovaFocusHistoryService.Context memory){
 Object s=new Object(),accepted=null,scope=null,observation=null;var request=new Request(raw,keptImages);var droppedFastSources=List.<String>of();
'''+outer+trace+'''
 return new Observation(answer,verdict,com.example.lms.search.TraceStore.get("focus.snapshot.imagesUsed"));
 }
'''+parser_source+'\n}\n'
producer=out/'CameraOuterDispatch.java';producer.write_text(wrapper,encoding='utf-8');oracle=out/'FocusVisionOuterProbe.java';oracle.write_text(ORACLE,encoding='utf-8');control=out/'FocusVisionUsageControls.java';control.write_text(CONTROLS,encoding='utf-8')
assert sha(oracle)=='a9ee509a136c61d0220c6aa62680b5353c467fece570459c58ff336268cafd55','frozen independent oracle changed'
before={**base['inputsSha256'],str(service):sha(service),str(producer):sha(producer),str(oracle):sha(oracle),str(control):sha(control)}
compile_argv=next(c['argv']for c in base['commands']if c['label']=='camera-dispatch-compile')
code,_=run('outer-compile',compile_argv+[str(producer),str(oracle),str(control)]);results={};status=code
if code==0:
 for label,clazz in [('frozen-independent','FocusVisionOuterProbe'),('normal-camera-controls','FocusVisionUsageControls')]:
  code,log=run(label,[r'C:\jdk\jdk-17.0.13\bin\java.exe','-Dfile.encoding=UTF-8','-cp',str(out/'existing/existing/classes'),'com.example.lms.assist.'+clazz]);status=max(status,code)
  for line in log.splitlines():
   if line.startswith('RESULT '):results[label]=json.loads(line[7:])
receipt={'runId':out.name,'startedUtc':started,'endedUtc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'commands':commands,'results':results,'independentOracleSha256':sha(oracle),'controlOracleSha256':sha(control),'runnerSha256':sha(Path(__file__)),'outerSource':outer,'traceSource':trace,'parserSha256':hashlib.sha256(parser_source.encode('utf-8')).hexdigest(),'inputsSha256':before,'stable':all(sha(Path(p))==h for p,h in before.items()),'scope':'Actual Service verdict/retry and usage trace blocks, actual parser, inner synchronous dispatch and full adapter/interface. Lifecycle/DI/API dependencies shaped; provider, Gradle/JAR and runtime NOT_RUN.'}
(out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in receipt.items()if k not in ['commands','inputsSha256','outerSource','traceSource']}));sys.exit(status)
