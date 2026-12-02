"""Offline focused Java source-fragment regression. No JARs, network or policy source reads.

The complete current NovaFocusState and four named pure helpers are compiled.
Service entry/cleanup methods are copied from the selected source without logic edits.
History, adapter/provider, diagnostics, immutable slot setup, framework annotations,
and policy delivery classification are explicit synthetic facades. generate() itself
is NOT executed; its exact finally ownership-release statement is isolated for reopen.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

DEFAULT_ROOT = Path(r"C:\AbandonWare\demo-1\demo-1\src")
JDK = Path(r"C:\jdk\jdk-17.0.13\bin")
PREFIX = "main/java/com/example/lms/assist"

FACADES = {
"com/example/lms/assist/ConversateQuestionPolicy.java": r'''
package com.example.lms.assist;
/** SYNTHETIC boundary: no production policy source or copied policy is accessed. */
public class ConversateQuestionPolicy {
 public record Utterance(String utteranceId,String questionId,int revision,boolean isFinal,String text){}
 public record Decision(String kind){}
 public Decision acceptForCue(Utterance u){return new Decision("ACCEPTED");}
 public void clear(){}
}''',
"com/example/lms/assist/NovaFocusHistoryService.java": r'''
package com.example.lms.assist;
public class NovaFocusHistoryService {
 static String digest(String text){try{return java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(text.getBytes(java.nio.charset.StandardCharsets.UTF_8)));}catch(Exception e){throw new IllegalStateException(e);}}
 static String clip(String text,int n){if(text==null)return "";return text.codePointCount(0,text.length())<=n?text:text.substring(0,text.offsetByCodePoints(0,n));}
}''',
"com/example/lms/assist/NovaFocusAnswer.java": r'''
package com.example.lms.assist;
public interface NovaFocusAnswer {
 record ModelOutcome(String requestedModel,String effectiveRoute,String effectiveModel,boolean isFallback,String reasonCode,String originalError,String requestedSelectionMode){}
}''',
"com/example/lms/assist/NovaFocusAnswerService.java": r'''
package com.example.lms.assist;
public class NovaFocusAnswerService{static String lensText(String text,boolean done){throw new UnsupportedOperationException("LENS_NOT_RUN");}}
''',
"com/example/lms/learning/gemini/GeminiGateway.java": r'''
package com.example.lms.learning.gemini;
public class GeminiGateway{public record GroundedAnswer(String originalText,boolean publicationReady){}}
''',
"org/slf4j/Logger.java": 'package org.slf4j;public interface Logger{default void info(String s,Object...args){}}',
"org/slf4j/LoggerFactory.java": 'package org.slf4j;public class LoggerFactory{public static Logger getLogger(Class<?> c){return new Logger(){};}}',
"org/springframework/http/HttpStatus.java": 'package org.springframework.http;public enum HttpStatus{FORBIDDEN}',
"com/fasterxml/jackson/annotation/JsonCreator.java": 'package com.fasterxml.jackson.annotation;public @interface JsonCreator{}',
"com/fasterxml/jackson/annotation/JsonIgnore.java": 'package com.fasterxml.jackson.annotation;public @interface JsonIgnore{}',
"com/fasterxml/jackson/annotation/JsonProperty.java": 'package com.fasterxml.jackson.annotation;public @interface JsonProperty{String value() default "";Access access() default Access.AUTO;enum Access{AUTO,READ_ONLY,WRITE_ONLY,READ_WRITE}}',
"com/fasterxml/jackson/annotation/JsonIgnoreProperties.java": 'package com.fasterxml.jackson.annotation;public @interface JsonIgnoreProperties{boolean ignoreUnknown() default false;String[] value() default {}; }',
"com/fasterxml/jackson/annotation/JsonInclude.java": 'package com.fasterxml.jackson.annotation;public @interface JsonInclude{Include value() default Include.ALWAYS; enum Include{ALWAYS,NON_NULL}}',
"com/fasterxml/jackson/databind/annotation/JsonDeserialize.java": 'package com.fasterxml.jackson.databind.annotation;public @interface JsonDeserialize{Class<?> using();}',
"com/fasterxml/jackson/core/JsonParser.java": 'package com.fasterxml.jackson.core;public class JsonParser{public boolean hasToken(JsonToken t){throw new UnsupportedOperationException("JSON_NOT_RUN");}public Number getNumberValue(){throw new UnsupportedOperationException("JSON_NOT_RUN");}}',
"com/fasterxml/jackson/core/JsonToken.java": 'package com.fasterxml.jackson.core;public enum JsonToken{VALUE_NUMBER_INT}',
"com/fasterxml/jackson/databind/DeserializationContext.java": 'package com.fasterxml.jackson.databind;public class DeserializationContext{}',
"com/fasterxml/jackson/databind/JsonMappingException.java": 'package com.fasterxml.jackson.databind;public class JsonMappingException extends java.io.IOException{public JsonMappingException(String s){super(s);}public static JsonMappingException from(Object p,String s){return new JsonMappingException(s);}}',
"com/fasterxml/jackson/databind/JsonDeserializer.java": 'package com.fasterxml.jackson.databind;public abstract class JsonDeserializer<T>{public abstract T deserialize(com.fasterxml.jackson.core.JsonParser p,DeserializationContext c)throws java.io.IOException;}',
}

SERVICE_FACADE = r'''
package com.example.lms.assist;
import java.util.*;
import java.time.*;
public class NovaFocusService {
 Clock clock=Clock.fixed(Instant.ofEpochMilli(1000),ZoneOffset.UTC);
 final Map<String,Slot> sessions=new HashMap<>();
 final FakeHistory history=new FakeHistory();
 final FakeProvider answers=new FakeProvider();
 final List<String> emitted=new ArrayList<>();
 static class Slot {
  final String owner="owner",channel="channel",assistId="session";
  final boolean guest=false;
  long epoch=1,lastSeen,contextEpoch=7,guestExpiresAt,correctionEpoch;
  long inputSequence,acceptedInputOrder;final LinkedHashMap<String,Long> inputOrder=new LinkedHashMap<>();
  final NovaFocusState state;
  Map<String,Object> answerDiagnostics=Map.of("old","diagnostic");
  final Map<String,Object> finalized=new LinkedHashMap<>();
  final ArrayDeque<Object> recent=new ArrayDeque<>();
  Object observation,preparedContext;
  String preparedRequestId,pendingTurn;
  Long room;
  boolean suspended,busy;
  Slot()throws Exception{state=new NovaFocusState("close-history-test",settings());}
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
  RuntimeException failure;int terminalCalls,openCalls;String lastTurn,lastState,lastAnswer;
  Long open(String owner,String channel){openCalls++;return 1L;}
  boolean knownRequest(String owner,String channel,String id,String text){return false;}
  boolean terminal(String owner,String channel,String id,String status,String answer){
   terminalCalls++;lastTurn=id;lastState=status;lastAnswer=answer;
   if(failure!=null)throw failure;return true;
  }
 }
 static class FakeAdapter {
  RuntimeException failure;final List<Long> cancelled=new ArrayList<>();
  void cancel(Long room){cancelled.add(room);if(failure!=null)throw failure;}
 }
 static class FakeProvider {final FakeAdapter adapter=new FakeAdapter();FakeAdapter getIfAvailable(){return adapter;}}
 static class GuestDemoIdentity {static RuntimeException failure(org.springframework.http.HttpStatus ignored,String reason){return new IllegalArgumentException(reason);}}
 Map<String,Object> startDiagnostic(Slot s){return Map.of();}
 Map<String,Object> terminalDiagnostic(Slot s,Object observation,String status,String reason){return Map.of();}
 Map<String,Object> closedDiagnostic(Slot s,String reason){return Map.of();}
 void emitDiagnostic(Map<String,Object> event,String source){emitted.add(source);}
 // Only the exact ownership-release statement from generate's finally is inserted.
 // No worker/provider/model completion is simulated as an actual integration run.
 void isolatedWorkerFinally(Slot s){__WORKER_RELEASE__}
__FRAGMENTS__
}
'''

PROBE = r'''
package com.example.lms.assist;
import java.util.*;
public class CloseHistoryRegression {
 static int passed,failed,assertions;static String name;
 static final List<String> errors=new ArrayList<>();
 interface Case {void run()throws Exception;}
 static void expect(boolean value,String message){assertions++;if(!value)errors.add(message);}
 static void require(boolean value,String message){if(!value)throw new AssertionError("fixture: "+message);}
 static RuntimeException capture(Runnable call){try{call.run();return null;}catch(RuntimeException e){return e;}}
 static void run(String title,Case action){
  name=title;errors.clear();int before=assertions;
  try{action.run();}catch(Throwable failure){errors.add("unexpected "+failure.getClass().getSimpleName()+": "+failure.getMessage());}
  if(errors.isEmpty()){passed++;System.out.println("PASS "+title+" assertions="+(assertions-before));}
  else{failed++;System.out.println("FAIL "+title+" assertions="+(assertions-before));for(var error:errors)System.out.println("  "+error);}
 }
 record Fixture(NovaFocusService service,NovaFocusService.Slot slot,NovaFocusState.Request request){}
 static Fixture busy()throws Exception {
  var service=new NovaFocusService();var slot=new NovaFocusService.Slot();service.sessions.put("session",slot);
  service.open("owner","session",1,"fold","NOVA");
  service.input("owner","session",1,"old-request","old ordinary question");
  var request=slot.state.tick(1000+slot.state.settings.utteranceQuietMs()+1,true,0);
  require(request!=null&&slot.state.accepts(request),"actual State issued ordinary request");
  slot.state.accepted(request,"old-turn");
  slot.pendingTurn="old-turn";slot.busy=true;slot.room=1L;
  slot.finalized.put("old-source","synthetic retained transcript");
  slot.recent.add("synthetic old exchange");slot.preparedContext=new Object();slot.preparedRequestId=request.requestId();
  return new Fixture(service,slot,request);
 }
 static void checkCleanup(Fixture f,long correction,long context){
  var s=f.slot();var service=f.service();
  expect(!s.state.active(),"state inactive");
  expect(!s.state.inFlight(),"actual State no longer in flight");
  expect(service.history.terminalCalls==1,"history terminal attempted exactly once");
  expect("old-turn".equals(service.history.lastTurn)&&"CANCELLED".equals(service.history.lastState),"terminal old turn CANCELLED");
  expect(service.history.lastAnswer==null,"cancel history has no answer");
  expect(service.answers.adapter.cancelled.equals(List.of(1L)),"backend cancel exactly once for old room");
  expect(s.finalized.isEmpty(),"finalized transcript cleared despite failure");
  expect(s.contextEpoch==context+1,"context epoch advanced exactly once");
  expect(s.correctionEpoch==correction+1,"correction epoch advanced once");
  expect(s.preparedContext==null&&s.preparedRequestId==null,"prepared context cleared");
  expect(s.answerDiagnostics.isEmpty()&&s.recent.isEmpty(),"answer metadata and recent exchange cleared");
  expect(s.busy&&"old-turn".equals(s.pendingTurn),"worker retains busy/pendingTurn ownership");
  expect(!s.state.accepts(f.request()),"old request no longer accepted");
 }
 static void terminalCase(String mode)throws Exception{
  var f=busy();var service=f.service();var s=f.slot();
  RuntimeException history=new IllegalStateException("synthetic_history_failure"),adapter=new IllegalStateException("synthetic_adapter_failure");
  if(mode.equals("history")||mode.equals("both")||mode.equals("shared"))service.history.failure=history;
  if(mode.equals("adapter")||mode.equals("both"))service.answers.adapter.failure=adapter;
  if(mode.equals("shared"))service.answers.adapter.failure=history;
  long correction=s.correctionEpoch,context=s.contextEpoch;
  var caught=capture(()->service.close("owner","session",1,"user_close"));
  checkCleanup(f,correction,context);
  var primary=mode.equals("normal")?null:mode.equals("adapter")?adapter:history;
  expect(caught==primary,"original primary exception object preserved");
  if(caught!=null){
   expect(caught.getSuppressed().length==(mode.equals("both")?1:0),"suppressed count preserves secondary failure without self suppression");
   if(mode.equals("both")&&caught.getSuppressed().length>0)expect(caught.getSuppressed()[0]==adapter,"secondary adapter object is suppressed");
  }
 }
 static void invalid(String kind)throws Exception {
  var f=busy();var s=f.slot();var service=f.service();
  s.state.queueGesture("close",1000);
  long version=s.state.view(1000).stateVersion(),correction=s.correctionEpoch,context=s.contextEpoch;
  Object prepared=s.preparedContext;String request=s.preparedRequestId;
  service.history.failure=new IllegalStateException("must_not_reach_storage");
  var caught=capture(()->service.close(kind.equals("owner")?"other-owner":"owner","session",1,"user_close",
    kind.equals("gesture")?"gesture-999":null));
  expect(caught instanceof IllegalArgumentException,"invalid authority/gesture rejects");
  expect(caught!=null&&caught.getMessage().equals(kind.equals("owner")?"focus_session_stale":"focus_request_stale"),"existing rejection code");
  expect(s.state.active()&&s.state.accepts(f.request()),"invalid close preserves live request");
  expect(s.state.view(1000).stateVersion()==version,"invalid close leaves state version unchanged");
  expect(s.correctionEpoch==correction&&s.contextEpoch==context,"invalid close leaves lifecycle epochs unchanged");
  expect(s.finalized.size()==1&&s.recent.size()==1,"invalid close preserves transcript and recent");
  expect(s.preparedContext==prepared&&Objects.equals(s.preparedRequestId,request),"invalid close preserves prepared context");
  expect(service.history.terminalCalls==0&&service.answers.adapter.cancelled.isEmpty(),"invalid close never starts side effects");
  expect(s.busy&&"old-turn".equals(s.pendingTurn),"invalid close leaves worker ownership intact");
 }
 static void reopen()throws Exception {
  var f=busy();var s=f.slot();var service=f.service();String oldActivation=s.state.activation();
  var fault=new IllegalStateException("synthetic_history_failure");service.history.failure=fault;
  var caught=capture(()->service.close("owner","session",1,"user_close"));
  expect(caught==fault,"close error remains observable to caller");
  expect(s.busy&&"old-turn".equals(s.pendingTurn),"close did not release worker ownership early");
  expect(s.finalized.isEmpty(),"closed transcript absent before reopen");
  s.state.foldPartial(f.request(),"old-turn","old partial after close");
  s.state.answer(f.request(),"old-turn","old answer after close","old-ticket",3000);
  expect(s.state.view(3000).answerText().isEmpty(),"late old result cannot publish while closed");
  service.history.failure=null;
  service.open("owner","session",1,"fold","NOVA");
  expect(service.sessions.get("session")==s,"same Slot reused");
  expect(!oldActivation.equals(s.state.activation()),"reopen creates new activation");
  service.input("owner","session",1,"fresh-request","fresh ordinary question");
  long now=4000;
  expect(s.state.tick(now,!s.busy,0)==null,"new generation waits while old worker is busy");
  service.isolatedWorkerFinally(s);
  expect(!s.busy&&s.pendingTurn==null,"isolated exact finally release enables capacity");
  var fresh=s.state.tick(now+2000,!s.busy,0);
  require(fresh!=null,"new ordinary request issued");
  expect(fresh.question().equals("fresh ordinary question"),"fresh question excludes old text");
  expect(fresh.imageBase64()==null&&fresh.images().isEmpty(),"ordinary reopen request has no image");
  expect(s.state.pendingCommand(now+2000,0)==null,"ordinary reopen has no camera command");
  expect(!s.state.accepts(f.request())&&s.state.accepts(fresh),"activation/request fence separates old and new");
  s.state.accepted(fresh,"fresh-turn");
  s.state.foldPartial(f.request(),"old-turn","old partial after reopen");
  s.state.answer(f.request(),"old-turn","old answer after reopen","old-ticket",now+2100);
  expect(s.state.view(now+2100).answerText().isEmpty(),"late old result cannot publish into reopened request");
  s.state.answer(fresh,"fresh-turn","fresh answer","fresh-ticket",now+2200);
  expect(s.state.view(now+2200).answerText().equals("fresh answer"),"fresh ordinary result still publishes");
 }
 static void camera()throws Exception {
  var service=new NovaFocusService();var s=new NovaFocusService.Slot();service.sessions.put("session",s);
  service.open("owner","session",1,"fold","CAMERA");
  service.input("owner","session",1,"camera-request","synthetic camera question");
  long now=1000+s.state.settings.utteranceQuietMs()+1;
  expect(s.state.tick(now,true,0)==null,"camera waits for its pending snapshot");
  var command=s.state.pendingCommand(now,0);require(command!=null,"actual State created camera command");
  expect(s.pendingTurn==null&&!s.busy,"snapshot has no accepted history/model turn");
  expect(s.state.claimSnapshot(command.requestId(),command.captureId(),now)==NovaFocusState.CLAIM_GRANTED,"pending capture claim granted before close");
  s.finalized.put("camera-source","synthetic retained camera transcript");
  long context=s.contextEpoch;var caught=capture(()->service.close("owner","session",1,"user_close"));
  expect(caught==null,"camera close normal control");
  expect(service.history.terminalCalls==0&&service.answers.adapter.cancelled.isEmpty(),"pending snapshot does not invent a terminal/model turn");
  expect(s.finalized.isEmpty()&&s.contextEpoch==context+1,"camera close clears transcript");
  expect(s.state.pendingCommand(now+1,0)==null,"camera command withdrawn");
  expect(s.state.pendingQuestion()==null,"pending camera question withdrawn");
  var diag=s.state.diagnostics();
  expect(((List<?>)diag.get("snapshot.sources")).isEmpty()&&((List<?>)diag.get("snapshot.claimed")).isEmpty()&&((List<?>)diag.get("snapshot.accepted")).isEmpty(),"capture sources/claims/images cleared");
  expect(s.state.claimSnapshot(command.requestId(),command.captureId(),now+2)==NovaFocusState.CLAIM_REJECTED,"old uncompleted claim rejected");
  expect(s.state.acceptSnapshot(command.requestId(),command.captureId(),"synthetic-not-a-photo","image/jpeg",now+2)==NovaFocusState.SNAPSHOT_STALE,"old unaccepted result stays stale");
  service.open("owner","session",1,"fold","NOVA");service.input("owner","session",1,"after-camera-request","ordinary after camera");
  var fresh=s.state.tick(now+3000,true,0);require(fresh!=null,"ordinary question issues after camera close");
  expect(fresh.images().isEmpty()&&fresh.imageBase64()==null,"old camera data never enters ordinary request");
  expect(s.state.pendingCommand(now+3000,0)==null&&s.state.view(now+3000).phase().equals("THINKING"),"ordinary request avoids snapshot wait");
 }
 public static void main(String[] args)throws Exception{
  for(var mode:List.of("normal","history","adapter","both","shared"))run("terminal-"+mode,()->terminalCase(mode));
  run("invalid-owner",()->invalid("owner"));run("invalid-gesture",()->invalid("gesture"));
  run("history-failure-reopen-ordinary",CloseHistoryRegression::reopen);
  run("pending-camera-close-ordinary-reopen",CloseHistoryRegression::camera);
  System.out.println("RESULT {\"pass\":"+passed+",\"fail\":"+failed+",\"assertions\":"+assertions+"}");
  if(failed!=0)System.exit(1);
 }
}
'''

def digest(data):
    return hashlib.sha256(data).hexdigest()

def run(args):
    root = Path(args.root).resolve()
    service_path = Path(args.service).resolve() if args.service else root / PREFIX / "NovaFocusService.java"
    output = Path(args.out).resolve()
    output.mkdir(parents=True, exist_ok=False)
    source = output / "src"
    classes = output / "classes"
    classes.mkdir()
    files = []
    def write(relative, text):
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        files.append(target)
    original = service_path.read_bytes()
    service = original.decode("utf-8-sig").replace("\r\n", "\n")
    fragments = {}
    def between(name, first, last):
        if service.count(first) != 1:
            raise AssertionError("Nonunique source marker: " + name)
        begin = service.index(first)
        end = service.index(last, begin)
        text = service[begin:end]
        fragments[name] = {"line": service[:begin].count("\n") + 1, "sha256": digest(text.encode()), "text": text}
        return text
    parts = [
        between("owned", "    private Slot owned(", "    public void defaultTarget("),
        between("open", "    public NovaFocusState.View open(String owner,String assistId,long epoch,String target) {", "    /** 안경 손짓 선택"),
        between("input", "    public void input(", "    /** 확정된 질문의 단발"),
        between("close", "    public void close(String owner,String assistId,long epoch,String reason){", "    /** Explicit conversation reset"),
        between("cancel", "    private void cancel(Slot s,String reason){", "    public record Receipt("),
        between("terminal", "    private boolean terminal(Slot s,String id,String state,String answer){", "    private void generate("),
        between("clearTranscript", "    private static void clearTranscript(Slot s){", "    private static void pruneTranscript("),
    ]
    if "    private static void rememberInputOrder(" in service:
        parts.append(between("inputOrder", "    private static void rememberInputOrder(", "    public void input("))
    release = "synchronized(s){s.pendingTurn=null;s.busy=false;}"
    if service.count(release) != 1:
        raise AssertionError("Expected one exact worker-finally ownership release")
    fragments["workerFinallyRelease"] = {"line": service[:service.index(release)].count("\n") + 1, "sha256": digest(release.encode()), "text": release}
    write("com/example/lms/assist/NovaFocusService.java", SERVICE_FACADE.replace("__WORKER_RELEASE__", release).replace("__FRAGMENTS__", "\n".join(parts)))
    inputs = [{"path": str(service_path), "sha256": digest(original)}]
    for name in ["NovaFocusState.java", "NovaFocusSettings.java", "NovaFocusTurnAssembler.java", "NovaWakeMatcher.java", "NovaFocusLensMode.java"]:
        path = root / PREFIX / name
        data = path.read_bytes()
        inputs.append({"path": str(path), "sha256": digest(data)})
        target = source / "com/example/lms/assist" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        files.append(target)
    for relative, text in FACADES.items():
        write(relative, text)
    write("com/example/lms/assist/CloseHistoryRegression.java", PROBE)
    fragment_dir = output / "fragments"
    fragment_dir.mkdir()
    for name, entry in fragments.items():
        (fragment_dir / (name + ".java.txt")).write_text(entry["text"], encoding="utf-8", newline="\n")
    quote = lambda value: '"' + str(value).replace("\\", "/") + '"'
    compile_args = output / "compile.args"
    compile_args.write_text("\n".join(["-encoding", "UTF-8", "-classpath", quote(classes), "-d", quote(classes), *map(quote, files)]), encoding="utf-8")
    commands = []
    def execute(name, command):
        began = time.time()
        result = subprocess.run(command, cwd=output, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=35,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log = result.stdout + result.stderr
        (output / (name + ".log")).write_text(log, encoding="utf-8")
        commands.append({"name": name, "argv": list(map(str, command)), "startUnix": began, "endUnix": time.time(), "exit": result.returncode})
        return result, log
    compiled, log = execute("compile", [str(JDK / "javac.exe"), "@" + str(compile_args)])
    result_code = compiled.returncode
    result_data = None
    if result_code == 0:
        result, log = execute("run", [str(JDK / "java.exe"), "-cp", str(classes), "com.example.lms.assist.CloseHistoryRegression"])
        result_code = result.returncode
        for line in log.splitlines():
            if line.startswith("RESULT "):
                result_data = json.loads(line[7:])
    receipt = {
        "runId": args.run_id, "commands": commands, "results": result_data,
        "inputs": inputs, "inputsUnchanged": all(digest(Path(row["path"]).read_bytes()) == row["sha256"] for row in inputs),
        "fragments": {name: {k: v for k, v in entry.items() if k != "text"} for name, entry in fragments.items()},
        "runnerSha256": digest(Path(__file__).read_bytes()),
        "generated": [{"path": str(file.relative_to(output)), "sha256": digest(file.read_bytes())} for file in files],
        "boundaries": {"actualState": True, "actualServiceFragments": True, "history": "fake returns true or throws injected same RuntimeException object",
                       "adapter": "fake records cancel and optionally throws", "policy": "fresh Utterance DTO plus always-ACCEPTED delivery facade; production/copy never read",
                       "generate": "NOT_RUN; only exact finally ownership-release statement isolated", "preparedContextAssembly": "NOT_RUN",
                       "spring": "NOT_RUN", "http": "NOT_RUN", "provider": "NOT_RUN", "hardware": "NOT_RUN",
                       "jarClasspath": [], "productWrites": 0, "externalCalls": 0},
    }
    (output / "RECEIPT.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"runId": args.run_id, "out": str(output), "compileExit": compiled.returncode, "runExit": result_code,
                      "results": result_data, "sourceSha256": inputs[0]["sha256"], "stateSha256": inputs[1]["sha256"],
                      "runnerSha256": receipt["runnerSha256"], "inputsUnchanged": receipt["inputsUnchanged"]}, indent=2))
    if compiled.returncode:
        print(log)
    return result_code

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(DEFAULT_ROOT))
    parser.add_argument("--service")
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", required=True)
    sys.exit(run(parser.parse_args()))
