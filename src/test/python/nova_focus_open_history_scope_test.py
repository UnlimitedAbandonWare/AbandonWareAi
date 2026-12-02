"""Offline fixed-latch open/history boundary regression.

Actual Service methods and complete State/helpers; synthetic history/framework/
provider/policy delivery facades. No actual DB, HTTP/controller, media or model.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(r"C:\AbandonWare\demo-1\demo-1\src")
JDK = Path(r"C:\jdk\jdk-17.0.13\bin")
PREFIX = Path("main/java/com/example/lms/assist")

# Replaced once during preparation with the named synthetic facade literals.
FACADES = {'com/example/lms/assist/ConversateQuestionPolicy.java': '\npackage com.example.lms.assist;\n/** SYNTHETIC boundary: no production policy source or copied policy is accessed. */\npublic class ConversateQuestionPolicy {\n public record Utterance(String utteranceId,String questionId,int revision,boolean isFinal,String text){}\n public record Decision(String kind){}\n public Decision acceptForCue(Utterance u){return new Decision("ACCEPTED");}\n public void clear(){}\n}', 'com/example/lms/assist/NovaFocusHistoryService.java': '\npackage com.example.lms.assist;\npublic class NovaFocusHistoryService {\n static String scope(String owner,String channel){return owner+":"+channel;}\n static String digest(String text){try{return java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(text.getBytes(java.nio.charset.StandardCharsets.UTF_8)));}catch(Exception e){throw new IllegalStateException(e);}}\n static String clip(String text,int n){if(text==null)return "";return text.codePointCount(0,text.length())<=n?text:text.substring(0,text.offsetByCodePoints(0,n));}\n}', 'com/example/lms/assist/NovaFocusAnswer.java': '\npackage com.example.lms.assist;\npublic interface NovaFocusAnswer {\n record ModelOutcome(String requestedModel,String effectiveRoute,String effectiveModel,boolean isFallback,String reasonCode,String originalError,String requestedSelectionMode){}\n}', 'com/example/lms/assist/NovaFocusAnswerService.java': '\npackage com.example.lms.assist;\npublic class NovaFocusAnswerService{static String lensText(String text,boolean done){throw new UnsupportedOperationException("LENS_NOT_RUN");}}\n', 'com/example/lms/learning/gemini/GeminiGateway.java': '\npackage com.example.lms.learning.gemini;\npublic class GeminiGateway{public record GroundedAnswer(String originalText,boolean publicationReady){}}\n', 'org/slf4j/Logger.java': 'package org.slf4j;public interface Logger{default void info(String s,Object...args){}}', 'org/slf4j/LoggerFactory.java': 'package org.slf4j;public class LoggerFactory{public static Logger getLogger(Class<?> c){return new Logger(){};}}', 'org/springframework/http/HttpStatus.java': 'package org.springframework.http;public enum HttpStatus{FORBIDDEN}', 'com/fasterxml/jackson/annotation/JsonCreator.java': 'package com.fasterxml.jackson.annotation;public @interface JsonCreator{}', 'com/fasterxml/jackson/annotation/JsonIgnore.java': 'package com.fasterxml.jackson.annotation;public @interface JsonIgnore{}', 'com/fasterxml/jackson/annotation/JsonProperty.java': 'package com.fasterxml.jackson.annotation;public @interface JsonProperty{String value() default "";Access access() default Access.AUTO;enum Access{AUTO,READ_ONLY,WRITE_ONLY,READ_WRITE}}', 'com/fasterxml/jackson/annotation/JsonIgnoreProperties.java': 'package com.fasterxml.jackson.annotation;public @interface JsonIgnoreProperties{boolean ignoreUnknown() default false;String[] value() default {}; }', 'com/fasterxml/jackson/annotation/JsonInclude.java': 'package com.fasterxml.jackson.annotation;public @interface JsonInclude{Include value() default Include.ALWAYS; enum Include{ALWAYS,NON_NULL}}', 'com/fasterxml/jackson/databind/annotation/JsonDeserialize.java': 'package com.fasterxml.jackson.databind.annotation;public @interface JsonDeserialize{Class<?> using();}', 'com/fasterxml/jackson/core/JsonParser.java': 'package com.fasterxml.jackson.core;public class JsonParser{public boolean hasToken(JsonToken t){throw new UnsupportedOperationException("JSON_NOT_RUN");}public Number getNumberValue(){throw new UnsupportedOperationException("JSON_NOT_RUN");}}', 'com/fasterxml/jackson/core/JsonToken.java': 'package com.fasterxml.jackson.core;public enum JsonToken{VALUE_NUMBER_INT}', 'com/fasterxml/jackson/databind/DeserializationContext.java': 'package com.fasterxml.jackson.databind;public class DeserializationContext{}', 'com/fasterxml/jackson/databind/JsonMappingException.java': 'package com.fasterxml.jackson.databind;public class JsonMappingException extends java.io.IOException{public JsonMappingException(String s){super(s);}public static JsonMappingException from(Object p,String s){return new JsonMappingException(s);}}', 'com/fasterxml/jackson/databind/JsonDeserializer.java': 'package com.fasterxml.jackson.databind;public abstract class JsonDeserializer<T>{public abstract T deserialize(com.fasterxml.jackson.core.JsonParser p,DeserializationContext c)throws java.io.IOException;}'}

SERVICE = r'''
package com.example.lms.assist;
import java.util.*;
import java.time.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
public class NovaFocusService {
 final Clock clock=Clock.fixed(Instant.ofEpochMilli(1000),ZoneOffset.UTC);
 final Map<String,Slot> sessions=new ConcurrentHashMap<>(),scopes=new ConcurrentHashMap<>();
 final FakeHistory history=new FakeHistory();
 final FakeProvider answers=new FakeProvider();
 final List<String> emitted=new CopyOnWriteArrayList<>();
 static class Slot {
  final String owner,channel="channel";String assistId="session";
  final boolean guest;
  long epoch=1,lastSeen,contextEpoch=7,guestExpiresAt=Long.MAX_VALUE,correctionEpoch;
  long inputSequence,acceptedInputOrder;final LinkedHashMap<String,Long> inputOrder=new LinkedHashMap<>();
  final NovaFocusState state;
  Map<String,Object> answerDiagnostics=Map.of();
  final Map<String,Object> finalized=new LinkedHashMap<>();
  final ArrayDeque<Object> recent=new ArrayDeque<>();
  Object observation,preparedContext;String preparedRequestId,pendingTurn;Long room;
  boolean suspended,busy;
  Slot(boolean guest)throws Exception{this.guest=guest;owner=guest?"guest":"owner";state=new NovaFocusState("open-history-test",settings());}
 }
 static NovaFocusSettings settings()throws Exception{
  var defaults=NovaFocusSettings.defaults();var components=NovaFocusSettings.class.getRecordComponents();
  Object[] values=new Object[components.length];Class<?>[] types=new Class<?>[components.length];
  for(int n=0;n<components.length;n++){
   var c=components[n];values[n]=c.getAccessor().invoke(defaults);types[n]=c.getType();
   if(c.getName().equals("enabled")||c.getName().equals("gestureTriggerEnabled"))values[n]=true;
  }
  return NovaFocusSettings.class.getDeclaredConstructor(types).newInstance(values);
 }
 static class FakeHistory {
  final AtomicInteger openCalls=new AtomicInteger(),terminalCalls=new AtomicInteger();
  final AtomicBoolean holdNext=new AtomicBoolean();
  final CountDownLatch entered=new CountDownLatch(1),release=new CountDownLatch(1);
  Long open(String owner,String channel){
   openCalls.incrementAndGet();
   if(holdNext.getAndSet(false)){entered.countDown();try{if(!release.await(5,TimeUnit.SECONDS))throw new IllegalStateException("HARNESS_HISTORY_TIMEOUT");}catch(InterruptedException x){Thread.currentThread().interrupt();throw new IllegalStateException(x);}}
   // Same room every time: room-ID variation is not used to invent a real DB race.
   return 41L;
  }
  boolean terminal(String owner,String channel,String id,String state,String answer){terminalCalls.incrementAndGet();return true;}
 }
 static class FakeAdapter {final List<Long> cancelled=new CopyOnWriteArrayList<>();void cancel(Long room){cancelled.add(room);}}
 static class FakeProvider {final FakeAdapter adapter=new FakeAdapter();FakeAdapter getIfAvailable(){return adapter;}}
 static class GuestDemoIdentity {static RuntimeException failure(org.springframework.http.HttpStatus status,String reason){return new IllegalArgumentException(reason);}}
 Map<String,Object> startDiagnostic(Slot s){return Map.of();}
 Map<String,Object> terminalDiagnostic(Slot s,Object observation,String status,String reason){return Map.of();}
 Map<String,Object> closedDiagnostic(Slot s,String reason){return Map.of();}
 void emitDiagnostic(Map<String,Object> event,String source){emitted.add(source);}
 boolean maybeCorrect(Slot s,String owner,String assistId,long epoch,ConversateQuestionPolicy.Utterance utterance,String activation){return false;}
 // Transcript persistence is outside this race. Count accepted finals without policy/history work.
 static void rememberFinal(Slot s,ConversateQuestionPolicy.Utterance u,long now){if(u.isFinal())s.finalized.put(u.utteranceId(),u.text());}
__FRAGMENTS__
}
'''

PROBE = r'''
package com.example.lms.assist;
import java.util.*;
import java.util.concurrent.*;
public class OpenHistoryScopeRegression {
 static int passed,failed,checks;static String name;static List<String> errors;
 static void expect(boolean ok,String label){checks++;if(!ok)errors.add(label);}
 static void require(boolean ok,String label){if(!ok)throw new AssertionError("SETUP "+label);}
 interface Test {void run()throws Exception;}
 static void run(String label,Test test){
  name=label;errors=new ArrayList<>();
  try{test.run();}catch(Throwable x){errors.add(x.toString());x.printStackTrace(System.out);}
  if(errors.isEmpty()){passed++;System.out.println("PASS "+name);}
  else{failed++;System.out.println("FAIL "+name+" "+errors);}
 }
 static NovaFocusService make(boolean guest)throws Exception{
  var service=new NovaFocusService();var s=new NovaFocusService.Slot(guest);
  service.sessions.put("session",s);service.scopes.put(NovaFocusHistoryService.scope(s.owner,s.channel),s);
  return service;
 }
 static NovaFocusService.Slot slot(NovaFocusService service){return service.sessions.get("session");}
 static String json(Object v){
  if(v==null)return "null";if(v instanceof Number||v instanceof Boolean)return v.toString();
  if(v instanceof Map<?,?> m){var out=new ArrayList<String>();m.forEach((k,x)->out.add(json(k.toString())+":"+json(x)));return "{"+String.join(",",out)+"}";}
  if(v instanceof Collection<?> c){var out=new ArrayList<String>();c.forEach(x->out.add(json(x)));return "["+String.join(",",out)+"]";}
  return "\""+v.toString().replace("\\","\\\\").replace("\"","\\\"").replace("\n","\\n").replace("\r","\\r")+"\"";
 }
 static Map<String,Object> snapshot(NovaFocusService service,NovaFocusService.Slot s){
  synchronized(s){
   var view=s.state.view(1000);var map=new LinkedHashMap<String,Object>();
   map.put("mapped",service.sessions.get("session")==s);map.put("epoch",s.epoch);map.put("suspended",s.suspended);
   map.put("active",view.active());map.put("phase",view.phase());map.put("activation",view.activationId());
   map.put("version",view.stateVersion());map.put("target",view.renderTarget());map.put("room",s.room);
   map.put("correctionEpoch",s.correctionEpoch);map.put("contextEpoch",s.contextEpoch);map.put("lastSeen",s.lastSeen);
   map.put("historyOpenCalls",service.history.openCalls.get());map.put("diagnostics",List.copyOf(service.emitted));
   return map;
  }
 }
 static void observation(String label,Map<String,Object> before,Map<String,Object> after,Outcome outcome){
  var row=new LinkedHashMap<String,Object>();row.put("scenario",label);row.put("beforeRelease",before);row.put("afterReturn",after);
  row.put("outcome",outcome.error==null?"RETURNED":outcome.error.getClass().getSimpleName()+":"+outcome.error.getMessage());
  row.put("returnedActive",outcome.view==null?null:outcome.view.active());
  System.out.println("OBSERVATION "+json(row));
 }
 record Outcome(NovaFocusState.View view,Throwable error){}
 static final class Pending implements AutoCloseable {
  final NovaFocusService service;final CompletableFuture<Outcome> done=new CompletableFuture<>();final Thread thread;
  Pending(NovaFocusService service,String kind,String gesture)throws Exception{
   this.service=service;var owner=slot(service).owner;service.history.holdNext.set(true);
   thread=new Thread(()->{try{done.complete(new Outcome(service.open(owner,"session",1,"fold",kind,gesture),null));}catch(Throwable x){done.complete(new Outcome(null,x));}},"fixed-latch-open");
   thread.setDaemon(true);thread.start();
   require(service.history.entered.await(2,TimeUnit.SECONDS),"history entry latch");
  }
  Outcome release()throws Exception{service.history.release.countDown();return done.get(2,TimeUnit.SECONDS);}
  public void close()throws Exception{service.history.release.countDown();thread.join(2500);require(!thread.isAlive(),"history worker terminated");}
 }
 static void stale(String boundary)throws Exception{
  var service=make(false);var s=slot(service);
  if(boundary.equals("voice-exit")||boundary.equals("direct-state-close"))service.open("owner","session",1,"fold","NOVA");
  if(boundary.equals("gesture-suspend"))s.state.queueGesture("nova",1000);
  String gesture=boundary.equals("gesture-suspend")?"gesture-"+s.state.view(1000).gesture().seq():null;
  try(var pending=new Pending(service,"NOVA",gesture)){
   if(boundary.equals("suspend")||boundary.equals("gesture-suspend"))service.suspend("owner","session",2,"output_lost");
   else if(boundary.equals("detach"))service.detach("session","disconnected_cleanup");
   else if(boundary.equals("direct-state-close")){
    // Exact State boundary only; no claim to execute a model/profile worker.
    String activation=s.state.activation();long correction=s.correctionEpoch;
    synchronized(s){s.state.close("fixture_direct_close");}
    require(!s.state.active()&&s.state.activation().equals(activation)&&s.correctionEpoch==correction,"direct State close changes active without correction/activation");
   }
   else if(boundary.equals("voice-exit")){
    long old=s.correctionEpoch;
    boolean consumed=service.audio("owner","session",1,new ConversateQuestionPolicy.Utterance("voice-exit","q-exit",1,true,s.state.settings.exitWordOrDefault()));
    require(consumed&&!s.state.active()&&s.correctionEpoch>old,"actual audio exit closed and cancelled");
   }else if(boundary.equals("voice-wake")){
    String old=s.state.activation();
    boolean consumed=service.audio("owner","session",1,new ConversateQuestionPolicy.Utterance("voice-wake","q-wake",1,true,s.state.settings.wakeWord()));
    require(consumed&&s.state.active()&&!s.state.activation().equals(old),"actual audio created another activation");
   }
   var before=snapshot(service,s);var frozenView=s.state.view(1000);Long room=s.room;long correction=s.correctionEpoch;
   var outcome=pending.release();var after=snapshot(service,s);
   observation(boundary,before,after,outcome);
   expect(outcome.error instanceof IllegalArgumentException&&"focus_session_stale".equals(outcome.error.getMessage()),"stale open rejects with existing session-stale error");
   expect(s.state.view(1000).equals(frozenView),"late open leaves post-boundary State view unchanged");
   expect(Objects.equals(s.room,room),"late open does not commit room");
   expect(s.correctionEpoch==correction,"late open does not alter correction epoch");
   expect(after.get("diagnostics").equals(before.get("diagnostics")),"late open emits no start diagnostic");
   expect(after.get("epoch").equals(before.get("epoch"))&&after.get("mapped").equals(before.get("mapped"))&&after.get("suspended").equals(before.get("suspended")),"lifecycle binding remains unchanged");
  }
 }
 static void normal(String kind)throws Exception{
  var service=make(false);var s=slot(service);long correction=s.correctionEpoch;
  try(var pending=new Pending(service,kind,null)){
   var before=snapshot(service,s);require(!s.state.active(),"open has not committed while history held");
   var outcome=pending.release();observation("normal-"+kind,before,snapshot(service,s),outcome);
   expect(outcome.error==null&&outcome.view!=null&&outcome.view.active(),"unchanged binding opens normally");
   expect(s.state.view(1000).phase().equals("LISTENING")&&Objects.equals(s.room,41L),"normal open commits ready state and fake room");
   expect(s.correctionEpoch==correction+1,"new activation advances correction epoch once");
   expect(s.state.pendingCommand(1000,0)==null,"open alone captures no image and issues no device command");
  }
 }
 static void idempotent()throws Exception{
  var service=make(false);var s=slot(service);service.open("owner","session",1,"fold","NOVA");
  var before=s.state.view(1000);long correction=s.correctionEpoch;
  try(var pending=new Pending(service,"NOVA",null)){
   var outcome=pending.release();
   expect(outcome.error==null,"already-active ordinary open remains allowed");
   expect(s.state.view(1000).equals(before),"already-active ordinary State remains idempotent");
   expect(s.correctionEpoch==correction,"idempotent open does not advance correction epoch");
  }
 }
 static void legitimateReopen()throws Exception{
  var service=make(false);var s=slot(service);service.open("owner","session",1,"fold","NOVA");
  String old=s.state.activation();service.close("owner","session",1,"manual_close");
  require(!s.state.active(),"close completed before new open");
  var opened=service.open("owner","session",1,"fold","NOVA");
  expect(opened.active()&&!old.equals(opened.activationId()),"new legitimate open after close creates activation");
  expect(service.history.openCalls.get()==2,"legitimate opens each run history boundary");
 }
 static void activeTranscriptDuringOpen()throws Exception{
  var service=make(false);var s=slot(service);service.open("owner","session",1,"fold","NOVA");
  String activation=s.state.activation();long version=s.state.view(1000).stateVersion(),correction=s.correctionEpoch;
  try(var pending=new Pending(service,"NOVA",null)){
   boolean consumed=service.audio("owner","session",1,new ConversateQuestionPolicy.Utterance("ordinary","ordinary-q",1,true,"ordinary fixture question"));
   require(consumed&&s.state.activation().equals(activation)&&s.state.view(1000).stateVersion()>version,"actual ordinary transcript updates version in same activation");
   var before=s.state.view(1000);var outcome=pending.release();
   expect(outcome.error==null,"ordinary transcript version change must not stale the open");
   expect(s.state.view(1000).equals(before)&&s.correctionEpoch==correction,"ordinary open preserves live transcript and activation");
  }
 }
 static void guest()throws Exception{
  var service=make(true);var s=slot(service);
  expect(service.open("guest","session",1,"fold","NOVA").active(),"guest ordinary open allowed");
  expect(service.history.openCalls.get()==0&&s.room==null,"guest open skips history");
  Throwable error=null;try{service.open("guest","session",1,"fold","CAMERA");}catch(Throwable x){error=x;}
  expect(error instanceof IllegalArgumentException&&"guest_forbidden".equals(error.getMessage()),"guest camera remains forbidden before history");
 }
 static void directObservation(boolean newOpen)throws Exception{
  var service=make(false);var s=slot(service);service.open("owner","session",1,"fold","NOVA");
  try(var pending=new Pending(service,"NOVA",null)){
   service.close("owner","session",1,"manual_close");
   if(newOpen)service.open("owner","session",1,"fold","NOVA");
   var before=snapshot(service,s);var outcome=pending.release();
   observation(newOpen?"DIRECT_SERVICE_close_then_new_open":"DIRECT_SERVICE_close",before,snapshot(service,s),outcome);
   // These direct Service interleavings are recorded, not falsely called HTTP races.
   expect(outcome.error==null||(outcome.error instanceof IllegalArgumentException&&"focus_session_stale".equals(outcome.error.getMessage())),"direct Service observation completes or fences stale open");
  }
 }

 static void suspendedCloseCleanup()throws Exception{
  var service=make(false);var s=slot(service);service.open("owner","session",1,"fold","NOVA");
  s.finalized.put("kept","synthetic transcript");s.recent.add("synthetic recent");s.answerDiagnostics=Map.of("kept",true);
  service.suspend("owner","session",2,"output_lost");
  require(s.suspended&&s.state.active()&&!s.finalized.isEmpty(),"suspension preserves user intent and transcript");
  long context=s.contextEpoch,correction=s.correctionEpoch;
  Throwable error=null;try{service.close("owner","session",2,"user_closed");}catch(Throwable x){error=x;}
  expect(error==null,"current-owner/current-epoch ordinary Close succeeds while suspended");
  expect(!s.state.active(),"explicit Close ends suspended activation");
  expect(!s.suspended,"explicit Close clears transport suspension");
  expect(s.epoch==2&&service.sessions.get("session")==s,"Close retains current binding");
  expect(s.contextEpoch==context+1,"Close advances transcript context");
  expect(s.correctionEpoch==correction+1,"Close advances cancellation generation");
  expect(s.finalized.isEmpty(),"Close clears retained transcript");
  expect(s.recent.isEmpty(),"Close clears recent pairs");
  expect(s.answerDiagnostics.isEmpty(),"Close clears answer diagnostics");
  expect(s.state.pendingCommand(1000,0)==null,"Close leaves no camera command");
 }
 static void suspendedCloseGuards()throws Exception{
  for(String mode:List.of("owner","epoch","gesture","open")){
   var service=make(false);var s=slot(service);service.open("owner","session",1,"fold","NOVA");
   s.finalized.put("kept","synthetic transcript");service.suspend("owner","session",2,"output_lost");
   String gesture=null;if(mode.equals("gesture")){s.state.queueGesture("close",1000);gesture="gesture-"+s.state.view(1000).gesture().seq();}
   var before=s.state.view(1000);long context=s.contextEpoch;
   Throwable error=null;try{
    if(mode.equals("open"))service.open("owner","session",2,"fold","NOVA");
    else service.close(mode.equals("owner")?"other":"owner","session",mode.equals("epoch")?1:2,"user_closed",gesture);
   }catch(Throwable x){error=x;}
   expect(error instanceof IllegalArgumentException&&"focus_session_stale".equals(error.getMessage()),mode+" remains fenced");
   expect(s.state.view(1000).equals(before),mode+" rejection preserves State");
   expect(s.suspended&&s.contextEpoch==context&&!s.finalized.isEmpty(),mode+" rejection preserves suspended transcript");
  }
 }

 public static void main(String[] args){
  // Initialize JDK UUID entropy before fixed-latch scenarios. Startup latency is not under test.
  UUID.randomUUID();
  run("normal-null",()->normal(null));run("normal-NOVA",()->normal("NOVA"));run("normal-CAMERA",()->normal("CAMERA"));
  run("already-active-idempotent",OpenHistoryScopeRegression::idempotent);
  run("legitimate-new-open-after-close",OpenHistoryScopeRegression::legitimateReopen);
  run("active-transcript-does-not-stale-open",OpenHistoryScopeRegression::activeTranscriptDuringOpen);
  run("guest-control",OpenHistoryScopeRegression::guest);
  run("suspended-close-cleanup",OpenHistoryScopeRegression::suspendedCloseCleanup);
  run("suspended-close-guards",OpenHistoryScopeRegression::suspendedCloseGuards);
  for(String boundary:List.of("suspend","detach","voice-exit","voice-wake","gesture-suspend","direct-state-close"))run("delayed-"+boundary,()->stale(boundary));
  run("direct-Service-close-observation",()->directObservation(false));
  run("direct-Service-close-new-open-observation",()->directObservation(true));
  System.out.println("RESULT {\"pass\":"+passed+",\"fail\":"+failed+",\"checks\":"+checks+"}");
  if(failed>0)System.exit(1);
 }
}
'''

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def main(args):
    root = Path(args.root).resolve()
    service_path = Path(args.service).resolve() if args.service else root / PREFIX / "NovaFocusService.java"
    output = Path(args.out).resolve()
    output.mkdir(parents=True, exist_ok=False)
    classes = output / "classes"
    classes.mkdir()
    service_bytes = service_path.read_bytes()
    text = service_bytes.decode("utf-8-sig").replace("\r\n", "\n")
    fragments = {}
    def extract(name, start, end):
        if text.count(start) != 1:
            raise AssertionError("Nonunique start: " + name)
        begin = text.index(start)
        finish = text.index(end, begin)
        body = text[begin:finish]
        fragments[name] = {"sourceLine": text[:begin].count("\n") + 1, "sha256": digest(body.encode()), "text": body}
        return body
    pieces = [
        extract("owned", "    private Slot owned(", "    public void defaultTarget("),
        extract("openAndValidation", "    public NovaFocusState.View open(String owner,String assistId,long epoch,String target) {", "    public Map<String,Object> gesture("),
        extract("audio", "    public boolean audio(String owner,String assistId,long epoch,ConversateQuestionPolicy.Utterance utterance){", "    private static void clearTranscript("),
        extract("clearTranscript", "    private static void clearTranscript(Slot s){", "    private static void pruneTranscript("),
        extract("close", "    public void close(String owner,String assistId,long epoch,String reason){", "    /** Explicit conversation reset"),
        extract("detachSuspendCancel", "    public void detach(String assistId,String reason){", "    public record Receipt("),
        extract("terminal", "    private boolean terminal(Slot s,String id,String state,String answer){", "    private void generate("),
    ]
    if "    private static void rememberInputOrder(" in text:
        pieces.append(extract("inputOrder", "    private static void rememberInputOrder(", "    public void input("))
    paths = []
    def write(rel, raw):
        path = output / "src" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw if isinstance(raw, bytes) else raw.encode("utf-8"))
        paths.append(path)
    write("com/example/lms/assist/NovaFocusService.java", SERVICE.replace("__FRAGMENTS__", "\n".join(pieces)))
    inputs = [{"path": str(service_path), "sha256": digest(service_bytes)}]
    for name in ["NovaFocusState.java", "NovaFocusSettings.java", "NovaFocusTurnAssembler.java", "NovaWakeMatcher.java", "NovaFocusLensMode.java"]:
        path = root / PREFIX / name
        raw = path.read_bytes()
        inputs.append({"path": str(path), "sha256": digest(raw)})
        write("com/example/lms/assist/" + name, raw)
    if not FACADES:
        raise AssertionError("Synthetic facade preparation missing")
    for path, body in FACADES.items():
        write(path, body)
    write("com/example/lms/assist/OpenHistoryScopeRegression.java", PROBE)
    fragment_dir = output / "fragments"
    fragment_dir.mkdir()
    for name, part in fragments.items():
        (fragment_dir / (name + ".txt")).write_text(part["text"], encoding="utf-8")
    quote = lambda value: '"' + str(value).replace("\\", "/") + '"'
    argfile = output / "compile.args"
    argfile.write_text("\n".join(["-encoding", "UTF-8", "-classpath", quote(classes), "-d", quote(classes), *map(quote, paths)]), encoding="utf-8")
    commands = []
    def invoke(name, command):
        started = time.time()
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=35,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log = result.stdout + result.stderr
        (output / (name + ".log")).write_text(log, encoding="utf-8")
        commands.append({"name": name, "argv": command, "startUnix": started, "endUnix": time.time(), "exit": result.returncode})
        return result, log
    compiled, log = invoke("compile", [str(JDK / "javac.exe"), "@" + str(argfile)])
    code = compiled.returncode
    result_data = None
    observations = []
    if code == 0:
        executed, log = invoke("run", [str(JDK / "java.exe"), "-cp", str(classes), "com.example.lms.assist.OpenHistoryScopeRegression"])
        code = executed.returncode
        for line in log.splitlines():
            if line.startswith("RESULT "):
                result_data = json.loads(line[7:])
            elif line.startswith("OBSERVATION "):
                observations.append(json.loads(line[12:]))
    receipt = {
        "runId": args.run_id, "runner": str(Path(__file__).resolve()), "runnerSha256": digest(Path(__file__).read_bytes()),
        "commands": commands, "results": result_data, "inputs": inputs,
        "inputsUnchanged": all(digest(Path(row["path"]).read_bytes()) == row["sha256"] for row in inputs),
        "fragments": {name: {k: v for k, v in entry.items() if k != "text"} for name, entry in fragments.items()},
        "generated": [{"path": str(p.relative_to(output)), "sha256": digest(p.read_bytes())} for p in paths],
        "boundaries": {
            "service": "actual owned/open/validate/audio/close/cancel/suspend/detach/clearTranscript/terminal fragments, LF normalized",
            "state": "complete actual NovaFocusState and four named pure helpers",
            "history": "fixed latch only, same fake room 41; terminal returns true; no DB",
            "policy": "fresh synthetic DTO and always ACCEPTED classifier; production/copy never read",
            "correction": "maybeCorrect returns false", "transcript": "rememberFinal records only synthetic final text",
            "diagnostics": "facade records call names; actual emission/logging not executed",
            "controllerAndSession": "NOT_RUN; direct Service interleavings are not HTTP integration",
            "providerDeviceModel": "NOT_RUN", "productWrites": 0, "leaseChanges": 0, "jarClasspath": [],
        },
    }
    (output / "RECEIPT.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    (output / "OBSERVATIONS.json").write_text(json.dumps(observations, indent=2), encoding="utf-8")
    print(json.dumps({"runId": args.run_id, "out": str(output), "compileExit": compiled.returncode, "runExit": code, "results": result_data,
                      "sourceSha256": inputs[0]["sha256"], "runnerSha256": receipt["runnerSha256"], "inputsUnchanged": receipt["inputsUnchanged"]}))
    if compiled.returncode:
        print(log)
    return code

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--service")
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", required=True)
    sys.exit(main(parser.parse_args()))
