"""Actual camera dispatch block -> full Focus adapter -> local recording ChatService.

No Gradle/JAR/SDK/provider/HTTP. The full State/DI graph is not compiled.
"""
from pathlib import Path
import argparse,datetime,hashlib,json,subprocess,sys

ORACLE=r'''package com.example.lms.assist;
import java.util.*;
import java.util.concurrent.atomic.*;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.*;
public class FocusVisionTextFallbackProbe {
 static int passed,failed,assertions;
 static void check(boolean b,String why){assertions++;if(!b)throw new AssertionError(why);}
 static void test(String n,Runnable body){try{body.run();passed++;System.out.println("PASS "+n);}catch(AssertionError e){failed++;System.out.println("FAIL "+n+" "+e.getMessage());}}
 static final String RAW="원문 그대로: [사진 판정] 사진 1장이 순서대로 첨부된다. SNAPSHOT_USABLE: 라는 문자열의 뜻도 설명해 줘. matrix[0][1]";
 static final String IMAGE="QUJD";
 static final List<NovaFocusState.SnapImage> ONE=List.of(new NovaFocusState.SnapImage("phone",IMAGE,"image/jpeg"));
 static class Chat extends ChatService {
  final List<ChatRequestDto> seen=new ArrayList<>(); boolean unavailable=true,failFirst;AtomicBoolean cancel;
  @Override public ChatResult continueChat(ChatRequestDto req,Object ignored,ChatConversationContext ctx){
   seen.add(req);super.continueChat(req,ignored,ctx);
   if(failFirst)throw new IllegalStateException("synthetic_failure");
   if(unavailable&&seen.size()==1){if(cancel!=null)cancel.set(false);return new ChatResult("vision unavailable","vision:unavailable",null);}
   return new ChatResult("텍스트 응답",req.getModel(),null);
  }
 }
 static void set(Object o,String field,Object value){try{var f=o.getClass().getDeclaredField(field);f.setAccessible(true);f.set(o,value);}catch(Exception e){throw new AssertionError(e);}}
 static NovaFocusAnswerService adapter(Chat chat){var a=new NovaFocusAnswerService(chat,new com.example.lms.api.PublicRequestBudgetGuard(),new com.example.lms.service.chat.ChatRunRegistry());set(a,"modelCatalog",new ChatModelCatalogService());return a;}
 static NovaFocusHistoryService.Context memory(boolean strict){
  var routing=strict?new NovaFocusSettings.Routing(NovaFocusSettings.ExecutionTarget.GEMINI_WEBSEARCH_ONLY,false,List.of()):null;
  var selected=new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED,ChatModelCatalogService.LUNA,routing);
  return new NovaFocusHistoryService.Context(List.of(),"",List.of(),List.of(),selected,1L,400,false,true,NovaFocusSettings.ReasoningPreset.STANDARD,null,null,new AttachmentOwnerIdentity(ChatModelCatalogService.ACCOUNT));
 }
 static NovaFocusAnswer.Result dispatch(NovaFocusAnswer a,String raw,List<NovaFocusState.SnapImage> images,boolean reminder,java.util.function.BooleanSupplier current){return CameraDispatch.call(a,raw,images,memory(false),reminder,current);}
 static void originalRetry(List<NovaFocusState.SnapImage> images,boolean reminder){
  var chat=new Chat();var a=adapter(chat);String prepared=CameraDispatch.prepared(RAW,images,reminder);
  var result=dispatch(a,RAW,images,reminder,()->true);
  check(chat.seen.size()==2,"exactly one text retry");var first=chat.seen.get(0);var retry=chat.seen.get(1);
  check(first.getMessage().equals(prepared)&&first.getImageBase64().equals(IMAGE),"image request payload preserved");
  check(retry.getImageBase64()==null&&retry.getImageMediaType()==null&&retry.getImages()==null&&retry.getSnapshotSource()==null,"retry must have no image payload");
  check(retry.getMessage().equals(RAW),"image-free retry retained server photo instructions or changed user text");
  check(first.getModel().equals(retry.getModel())&&first.isStrictModelSelection()==retry.isStrictModelSelection(),"same model/strict setting");
  check(Objects.equals(first.isUseWebSearch(),retry.isUseWebSearch())&&Objects.equals(first.getUseRag(),retry.getUseRag()),"search settings preserved");
  check(result.text().startsWith("사진 분석 모델이 준비되지 않아 사진 없이 답변합니다."),"honest no-image notice");
 }
 public static void main(String[] args){
  test("single_image_unavailable_retries_original_question_only",()->originalRetry(ONE,false));
  test("dual_image_unavailable_clears_all_images_and_reminder_only",()->originalRetry(List.of(ONE.get(0),new NovaFocusState.SnapImage("watch","REVG","image/png")),true));
  test("successful_camera_call_keeps_image_prompt_and_one_call",()->{
   var chat=new Chat();chat.unavailable=false;String prepared=CameraDispatch.prepared(RAW,ONE,false);var result=dispatch(adapter(chat),RAW,ONE,false,()->true);
   check(chat.seen.size()==1,"success must not retry");check(chat.seen.get(0).getMessage().equals(prepared),"success prompt changed");check(chat.seen.get(0).getImageBase64().equals(IMAGE)&&chat.seen.get(0).getImageMediaType().equals("image/jpeg"),"success image changed");check(result.text().equals("텍스트 응답"),"success answer changed");
  });
  test("legacy_question_without_server_binding_is_not_string_stripped",()->{
   var chat=new Chat();var result=adapter(chat).answerResult(null,RAW,IMAGE,"image/jpeg",memory(false),null,()->true,null);
   check(chat.seen.size()==2,"legacy retry count");check(chat.seen.get(1).getMessage().equals(RAW),"literal user photo vocabulary damaged");check(result.text().contains("텍스트 응답"),"legacy answer retained");
  });
  test("completed_photo_call_does_not_rewrite_the_next_unbound_question",()->{
   var first=new Chat();first.unavailable=false;dispatch(adapter(first),RAW,ONE,false,()->true);
   String next=CameraDispatch.prepared(RAW,ONE,false);var second=new Chat();adapter(second).answerResult(null,next,IMAGE,"image/jpeg",memory(false),null,()->true,null);
   check(second.seen.get(1).getMessage().equals(next),"photo context leaked after successful call");
  });
  test("failed_photo_call_does_not_rewrite_the_next_unbound_question",()->{
   var first=new Chat();first.failFirst=true;boolean threw=false;try{dispatch(adapter(first),RAW,ONE,false,()->true);}catch(IllegalStateException expected){threw=true;}
   check(threw&&first.seen.size()==1,"failure propagated without hidden retry");
   String next=CameraDispatch.prepared(RAW,ONE,false);var second=new Chat();adapter(second).answerResult(null,next,IMAGE,"image/jpeg",memory(false),null,()->true,null);
   check(second.seen.get(1).getMessage().equals(next),"photo context leaked after failure");
  });
  test("cancel_after_vision_unavailable_prevents_text_retry",()->{
   var active=new AtomicBoolean(true);var chat=new Chat();chat.cancel=active;boolean cancelled=false;try{dispatch(adapter(chat),RAW,ONE,false,active::get);}catch(java.util.concurrent.CancellationException expected){cancelled=true;}
   check(cancelled,"cancellation propagated");check(chat.seen.size()==1,"cancelled retry sent");
  });
  test("strict_search_still_rejects_image_before_chat_call",()->{
   var chat=new Chat();boolean rejected=false;try{CameraDispatch.call(adapter(chat),RAW,ONE,memory(true),false,()->true);}catch(IllegalStateException e){rejected="focus_search_image_unsupported".equals(e.getMessage());}
   check(rejected,"strict image gate changed");check(chat.seen.isEmpty(),"strict image reached model");
  });
  test("ordinary_question_has_no_photo_instructions_or_retry",()->{
   var chat=new Chat();chat.unavailable=false;dispatch(adapter(chat),RAW,List.of(),false,()->true);
   check(chat.seen.size()==1,"ordinary count");check(chat.seen.get(0).getMessage().equals(RAW)&&chat.seen.get(0).getImageBase64()==null,"ordinary input changed");
  });
  test("fast_camera_delegation_preserves_question_bytes_and_mime",()->{
   var chat=new Chat();var a=adapter(chat);var seen=new ArrayList<Object[]>();var fast=new FastVisionService(){@Override public NovaFocusAnswer.Result answerImage(Object... args){seen.add(args);return new NovaFocusAnswer.Result("fast-answer",null);}};set(a,"fastVision",fast);set(a,"visionMode","fast");
   var result=dispatch(a,RAW,ONE,false,()->true);check(chat.seen.isEmpty()&&seen.size()==1,"fast dispatch changed");check(seen.get(0)[0].equals(CameraDispatch.prepared(RAW,ONE,false)),"fast prompt changed");check(seen.get(0)[1].equals(IMAGE)&&seen.get(0)[2].equals("image/jpeg"),"fast image changed");check(result.text().equals("fast-answer"),"fast result changed");
  });
  System.out.println("RESULT {\"passed\":"+passed+",\"failed\":"+failed+",\"assertions\":"+assertions+"}");if(failed>0)System.exit(1);
 }
}'''

parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--out',required=True);parser.add_argument('--source-dir');args=parser.parse_args()
root=Path(args.root).resolve();out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False);shadow=Path(args.source_dir)if args.source_dir else None;sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def source(rel):
 p=shadow/rel if shadow else None
 return p if p and p.is_file()else root/rel
commands=[];started=datetime.datetime.now(datetime.timezone.utc).isoformat()
def run(label,argv):
 p=subprocess.run(argv,cwd=root,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60);log=p.stdout+p.stderr;(out/(label+'.log')).write_text(log,encoding='utf-8');commands.append({'label':label,'argv':argv,'exit':p.returncode});print(label,p.returncode,log[-3000:],flush=True);return p.returncode,log
prior=root/'src/test/python/focus_luna_owner_binding_test.py';assert sha(prior)=='a7e9445dab09b825804447a61357b7a1aff1a50f9b93d00ef8437301ad945442'
cmd=[sys.executable,'-B',str(prior),'--root',str(root),'--out',str(out/'existing')]
if shadow:cmd+=['--source-dir',str(shadow)]
code,_=run('unchanged-owner-and-strict',cmd)
if code:sys.exit(code)
base=json.loads((out/'existing/RECEIPT.json').read_text());service=source('main/java/com/example/lms/assist/NovaFocusService.java');s=service.read_text(encoding='utf-8-sig')
begin=s.index('                // 1장 이하는 기존 단일 이미지 시그니처를 유지한다');start=s.index('\n',begin)+1;end=s.index('            }catch(RuntimeException failure){',start);dispatch=s[start:end]
start=s.index('    static String snapshotInstruction(');end=s.index('    private static final java.util.regex.Pattern SNAPSHOT_MARK',start);instruction=s[start:end]
start=s.index('    private static final String VERDICT_REMINDER=');end=s.index('\n',start);reminder=s[start:end]
wrapper='''package com.example.lms.assist;import java.util.*;import java.util.concurrent.atomic.*;import java.util.function.*;public class CameraDispatch {
 record Request(String question){} record Accepted(Long chatSessionId){}
'''+reminder+'\n'+instruction+'''
 static String prepared(String original,List<NovaFocusState.SnapImage> images,boolean reminder){return images.isEmpty()?original:snapshotInstruction(images)+(reminder?VERDICT_REMINDER:"")+NovaFocusLensMode.ASK.question(original,images.get(0).imageBase64(),true);}
 static NovaFocusAnswer.Result call(NovaFocusAnswer adapter,String original,List<NovaFocusState.SnapImage> images,NovaFocusHistoryService.Context memory,boolean reminder,BooleanSupplier active){
  var request=new Request(original);var accepted=new Accepted(null);var first=images.isEmpty()?null:images.get(0);String question=prepared(original,images,reminder);FocusMemoryScope scope=null;Object s=new Object();var attemptOpen=new AtomicBoolean(true);BooleanSupplier current=()->active.getAsBoolean()&&attemptOpen.get();Consumer<String> fold=t->{};
'''+dispatch+'\n }\n}\n'
producer=out/'CameraDispatch.java';producer.write_text(wrapper,encoding='utf-8');oracle=out/'FocusVisionTextFallbackProbe.java';oracle.write_text(ORACLE,encoding='utf-8');before={**base['sourceAndInputSha256'],str(service):sha(service),str(producer):sha(producer),str(oracle):sha(oracle)}
code,_=run('camera-dispatch-compile',base['commands'][0]['argv']+[str(producer),str(oracle)]);result=None
if code==0:
 code,log=run('camera-dispatch-run',[r'C:\jdk\jdk-17.0.13\bin\java.exe','-Dfile.encoding=UTF-8','-cp',str(out/'existing/classes'),'com.example.lms.assist.FocusVisionTextFallbackProbe'])
 for line in log.splitlines():
  if line.startswith('RESULT '):result=json.loads(line[7:])
receipt={'runId':out.name,'startedUtc':started,'endedUtc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'commands':commands,'result':result,'oracleSha256':sha(oracle),'runnerSha256':sha(Path(__file__)),'dispatchSource':dispatch,'inputsSha256':before,'stable':all(sha(Path(p))==h for p,h in before.items()),'scope':'Actual Service inner dispatch/finally and snapshotInstruction, actual full Answer/interface/LensMode, explicit unrelated State/SDK/catalog/Chat DTO shapes. No full State/Service DI, actual provider, Gradle/JAR or runtime.'}
(out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in receipt.items()if k not in ['commands','inputsSha256','dispatchSource']}));sys.exit(code)
