#!/usr/bin/env python3
"""Focused offline regression for ASR stream ordering across context_reset.

Example:
  python conversate_legacy_reset_test.py --product-root /checkout/src \
      --out /tmp/legacy-reset-run --java-home /path/to/jdk17
  python conversate_legacy_reset_test.py --product-root /checkout/src \
      --session-source /tmp/candidate/ConversateSessionService.java \
      --out /tmp/legacy-reset-candidate --java-home /path/to/jdk17

Requires Python 3.10+ and JDK 17+. Uses only the standard library, exact named
source files, and handwritten Java facades; no dependency downloads or servers.
The output directory must be new or empty and outside the product root.

This is a source-fragment regression, not a complete Spring/provider test.
The actual policy, admission/reset/ordering/context/detach source is compiled.
Session fields, clock, settings, event node, and inactive dependencies are
handwritten. submit stops immediately after context admission, before work
generation. Non-grouped transcript IDs are adapted with the exact Failover
prefix statement (repeated to model nested wrappers) and Bridge constructor.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid


EXPECTED_CASES = 70
FILES = (
    "ConversateSessionService.java",
    "ConversateQuestionPolicy.java",
    "ConversateAsrBridge.java",
    "FailoverAsrTransport.java",
)
SCOPE = (
    "Exact source fragments with handwritten facades. Non-grouped input; "
    "rolling/auto/Focus inactive; hints off for voice admission; history enabled. "
    "submit stops after context admission. Full Spring/provider/transport "
    "startup, capture registration, asynchronous generation and real devices NOT_RUN."
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Source:
    def __init__(self, file: Path):
        self.path = file
        self.raw = file.read_bytes()
        self.text = self.raw.decode("utf-8-sig")
        self.sha = digest(self.raw)
        self.spans: list[dict] = []

    def unique(self, anchor: str) -> int:
        count = self.text.count(anchor)
        if count != 1:
            raise ValueError(f"{self.path.name}: expected one anchor {anchor!r}, got {count}")
        return self.text.index(anchor)

    def record(self, label: str, start: int, end: int) -> str:
        text = self.text[start:end]
        self.spans.append({
            "label": label,
            "startLine": self.text.count("\n", 0, start) + 1,
            "endLine": self.text.count("\n", 0, end - 1) + 1,
            "sha256": digest(text.encode("utf-8")),
            "anchorCount": 1,
        })
        return text

    def block_end(self, opening: int) -> int:
        """Find a Java block end, ignoring braces in strings and comments."""
        if self.text[opening] != "{":
            raise ValueError("not a block opening")
        depth, i, state = 0, opening, "code"
        while i < len(self.text):
            c = self.text[i]
            nxt = self.text[i + 1:i + 2]
            if state == "line":
                if c == "\n":
                    state = "code"
            elif state == "comment":
                if c == "*" and nxt == "/":
                    state, i = "code", i + 1
            elif state in ('"', "'"):
                if c == "\\":
                    i += 1
                elif c == state:
                    state = "code"
            elif c == "/" and nxt == "/":
                state, i = "line", i + 1
            elif c == "/" and nxt == "*":
                state, i = "comment", i + 1
            elif c in ('"', "'"):
                state = c
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return i + 1
            i += 1
        raise ValueError(f"{self.path.name}: unterminated Java block")

    def method(self, anchor: str) -> str:
        start = self.unique(anchor)
        opening = self.text.index("{", start)
        return self.record(anchor, start, self.block_end(opening))

    def line(self, anchor: str) -> str:
        at = self.unique(anchor)
        start = self.text.rfind("\n", 0, at) + 1
        end = self.text.find("\n", at)
        if end < 0:
            end = len(self.text)
        return self.record(anchor, start, end)


FACADES = {
    "DeepgramSttService.java": r"""
package com.example.lms.service.stt;
public class DeepgramSttService {
 public record Word(String text,double start,double end,Double confidence,Integer speaker) {}
}""",
    "DigestUtils.java": r"""
package org.apache.commons.codec.digest;
public class DigestUtils {
 public static String sha256Hex(String text) {
  try {return java.util.HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256")
    .digest(text.getBytes(java.nio.charset.StandardCharsets.UTF_8)));}
  catch(java.security.NoSuchAlgorithmException e){throw new IllegalStateException(e);}
 }
}""",
    "HttpStatus.java": r"""
package org.springframework.http;
public enum HttpStatus {BAD_REQUEST,CONFLICT,NOT_FOUND}
""",
    "ResponseStatusException.java": r"""
package org.springframework.web.server;
public class ResponseStatusException extends RuntimeException {
 private final org.springframework.http.HttpStatus status; private final String reason;
 public ResponseStatusException(org.springframework.http.HttpStatus status,String reason) {
  super(reason);this.status=status;this.reason=reason;
 }
 public org.springframework.http.HttpStatus getStatusCode(){return status;}
 public String getReason(){return reason;}
}""",
}

SESSION_TEMPLATE = r"""
package com.example.lms.assist;
import java.util.*;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
public class ConversateSessionService {
 static ResponseStatusException error(HttpStatus status,String code){return new ResponseStatusException(status,code);}
 static final long GRACE_MS=1000,ROLLING_EXPIRY=Long.MAX_VALUE;
 boolean rollingEnabled=false;int contextChars=2000,contextTtlMs=60000;
 final MockClock clock=new MockClock();final Pipeline pipeline=new Pipeline();final Session s=new Session();final Nova novaFocus=null;
 final Map<String,Session> sessions=Map.of(s.id,s);
 static class MockClock {long now;long millis(){return now;}}
 static class Pipeline {boolean usesApiCues(){return false;}}
 static class Nova {
  boolean audioIfActive(String o,String i,long e,ConversateQuestionPolicy.Utterance u){throw new AssertionError();}
  boolean audio(String o,String i,long e,ConversateQuestionPolicy.Utterance u){throw new AssertionError();}
  void resetContext(String o,String i,long e){throw new AssertionError();}
 }
 static class Prefs {
  Object match(String t){throw new AssertionError();}
  long historyWindowMs(){return 0;}int historyMaxChars(){return 0;}int historyMaxTokens(){return 0;}
  boolean historyEnabled(){return true;}
 }
 record Caption(String utteranceId,int revision,boolean isFinal,String text,Double confidence,
  List<com.example.lms.service.stt.DeepgramSttService.Word> words,long createdAt,long expiresAt){}
 private record Turn(String key,String text,long at,long expiresAt){}
 record AudioMetrics(long chunks,long partials,long finals,long duplicates,long lastAsrMs,String state,Map<String,Object> runtime){}
 record Snapshot(Caption caption,int contextCount,int selectedCount,long latestContextAt,long contextEpoch,
  long cutoff,Map<String,Long> order,Map<String,Long> resetMark,long epoch,long duplicates,String reason){}
 static class Session {
  final String owner="owner",id="session";long epoch=1;String state="RUNNING";AutoCloseable capture=()->{};
  final ConversateQuestionPolicy policy=new ConversateQuestionPolicy();
  long duplicates,version,suppressed,prevFinalAt,lastFinalAt,lastFinalNanos,contextEpoch,contextEpochStartAt,
   captionEpoch,captionVersion,captureGeneration,hintDisplayValidUntil,captureRun,captureEpoch;
  String reason="",inputDecision="",inputPath="",inputRequestId="",autoState="",activationId="",
   observedTranscriptNorm="",hintBaselineNorm="",background="";
  String cueKind;boolean publicDisplay=false,hintsEnabled=false,autoHintsEnabled=false,focusWasActive,captureClosed;
  Caption caption;Object card;Long firstTranscriptAt,finalTranscriptAt,captionRenderedAt;
  long lastCueAt,lastSuccessfulHintAt,hintHoldUntil,lastTranscriptChangeAt,hintBaselineAt;
  int lastContextTurns,lastContextChars,lastContextTokens;
  final Map<String,Long> audioOrder=new HashMap<>();Map<String,Long> contextResetAudioMark=Map.of();
  final ArrayDeque<Turn> context=new ArrayDeque<>(),visible=new ArrayDeque<>();
  AudioMetrics audio=new AudioMetrics(0,0,0,0,0,"RUNNING",Map.of());
 }
 static void checkEpoch(Session s,long e){if(s.epoch!=e)throw error(HttpStatus.CONFLICT,"stale_epoch");}
 boolean autoMode(Session s){return false;}Prefs autoPrefs(Session s){return new Prefs();}
 boolean autoDisplay(Session s){return false;}
 void cancelWork(Session s){}void diagnostic(Session s,String code,Map<String,?> values){}
 long captionTtl(String owner){return 10000;}
 Map<String,Object> captureSummary(Session s,String reason){throw new AssertionError("public display outside scope");}
 String rollingText(Session s,ConversateQuestionPolicy.Utterance u){throw new AssertionError("rolling outside scope");}
 Prefs lensPrefs(String owner){return null;}
 static int estTokens(String text){return Math.max(1,text.length()/4);}
 Snapshot snapshot(Session s){return new Snapshot(s.caption,s.context.size(),selectedContext(s,clock.millis()).size(),
  s.context.isEmpty()?-1:s.context.getLast().at(),s.contextEpoch,s.contextEpochStartAt,Map.copyOf(s.audioOrder),
  Map.copyOf(s.contextResetAudioMark),s.epoch,s.duplicates,s.reason);}
 /* @SUBMIT@ */
  // Test boundary: original source has admitted context; generation is outside scope.
  return snapshot(s);
 }}
 void contextReset(){String owner=s.owner,id=s.id;long epoch=s.epoch;synchronized(s){/* @RESET@ */}}
 AutoCloseable detach(){return detachCapture(s);}
 void seedVisible(){s.visible.addAll(s.context);}
 /* @METHODS@ */
}
"""

PROBE_TEMPLATE = r"""
package com.example.lms.assist;
import java.util.*;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
public class ConversateLegacyResetProbe {
 static int passed,failed,checks;
 static final String SX="sx-12345678-1234-1234-1234-123456789abc";
 record Provider(String raw,int depth,int first){
  String name(){return "depth"+depth+"_"+raw;}
  String stream(){return "legacy-".repeat(depth)+raw;}
  String id(int sequence){return stream()+"-"+sequence;}
 }
 static class Node {
  final Map<String,String> v=new HashMap<>();
  Node path(String k){Node n=new Node();n.v.put("value",v.getOrDefault(k,""));return n;}
  String asText(){return v.getOrDefault("value","");}
  Node put(String k,String value){v.put(k,value);return this;}
 }
 static ConversateQuestionPolicy.Utterance transportAndBridge(String raw,int depth,int r,boolean fin,String text){
  Node copy=new Node().put("type","transcript").put("utteranceId",raw);
  for(int i=0;i<depth;i++){/* @PREFIX@ */}
  String utterance=copy.path("utteranceId").asText();long revision=r;Double confidence=null;
  var words=List.<com.example.lms.service.stt.DeepgramSttService.Word>of();
  /* @BRIDGE@ */
  return accepted;
 }
 static String quote(String s){return "\""+s.replace("\\","\\\\").replace("\"","\\\"").replace("\n","\\n").replace("\r","\\r") +"\"";}
 static void observation(String label,String stage,ConversateSessionService.Snapshot v){
  var c=v.caption();
  System.out.println("{\"record\":\"observation\",\"case\":"+quote(label)+",\"stage\":"+quote(stage)
   +",\"captionId\":"+quote(c==null?"":c.utteranceId())+",\"captionRevision\":"+(c==null?-1:c.revision())
   +",\"captionFinal\":"+(c!=null&&c.isFinal())+",\"captionText\":"+quote(c==null?"":c.text())
   +",\"captionCreatedAt\":"+(c==null?-1:c.createdAt())+",\"contextCount\":"+v.contextCount()
   +",\"selectedContextCount\":"+v.selectedCount()+",\"latestContextAt\":"+v.latestContextAt()
   +",\"contextEpoch\":"+v.contextEpoch()+",\"contextCutoff\":"+v.cutoff()
   +",\"audioOrder\":"+quote(v.order().toString())+",\"resetMark\":"+quote(v.resetMark().toString())
   +",\"sessionEpoch\":"+v.epoch()+",\"duplicates\":"+v.duplicates()+",\"reason\":"+quote(v.reason())+"}");
 }
 static void ensure(boolean ok,String message){checks++;if(!ok)throw new AssertionError(message);}
 static void test(String name,Runnable action){
  int before=checks;
  try{action.run();passed++;System.out.println("{\"record\":\"case\",\"name\":"+quote(name)+",\"status\":\"PASS\",\"assertions\":"+(checks-before)+"}");}
  catch(Throwable e){failed++;System.out.println("{\"record\":\"case\",\"name\":"+quote(name)+",\"status\":\"FAIL\",\"assertions\":"+(checks-before)+",\"failure\":"+quote(e.toString())+"}");}
 }
 static ConversateSessionService.Snapshot send(ConversateSessionService svc,Provider p,int seq,int rev,boolean fin,String text,long now){
  return sendRaw(svc,p.raw()+"-"+seq,p.depth(),rev,fin,text,now,"phone_voice");
 }
 static ConversateSessionService.Snapshot sendRaw(ConversateSessionService svc,String raw,int depth,int rev,boolean fin,String text,long now,String inputPath){
  svc.clock.now=now;var s=svc.s;
  return svc.submit(s.owner,s.id,s.epoch,transportAndBridge(raw,depth,rev,fin,text),inputPath,null,s.capture);
 }
 static ConversateSessionService.Snapshot reset(ConversateSessionService svc,long now){
  var old=svc.snapshot(svc.s);var capture=svc.s.capture;svc.clock.now=now;svc.contextReset();var next=svc.snapshot(svc.s);
  ensure(next.contextCount()==0&&next.selectedCount()==0,"reset must clear context");
  ensure(next.epoch()==old.epoch()&&svc.s.capture==capture,"reset must keep session epoch/capture identity");
  ensure(next.contextEpoch()==old.contextEpoch()+1&&next.cutoff()==now,"reset epoch/cutoff");
  ensure(Objects.equals(next.caption(),old.caption()),"reset must preserve current caption");
  return next;
 }
 static void admitted(ConversateSessionService.Snapshot after,Provider p,int seq,int rev,long now,String text){
  ensure(after.caption()!=null&&after.caption().utteranceId().equals(p.id(seq))
   &&after.caption().revision()==rev&&after.caption().isFinal()&&after.caption().createdAt()==now
   &&after.caption().text().equals(text),"fresh final must replace caption");
  ensure(after.contextCount()==1&&after.selectedCount()==1&&after.latestContextAt()==now,"fresh final must enter selected context");
 }
 static void originalDelayedFinalOracle(Provider p){
  var svc=new ConversateSessionService();var capture=svc.s.capture;String label="delayed_"+p.name();
  var before=send(svc,p,p.first(),7,false,"Before reset partial",1000);observation(label,"before_reset",before);
  ensure(before.caption()!=null&&before.caption().revision()==7&&!before.caption().isFinal(),"partial not admitted");
  var cut=reset(svc,2000);observation(label,"after_reset",cut);
  ensure(cut.contextCount()==0&&cut.epoch()==before.epoch()&&svc.s.capture==capture,"original reset invariant");
  var after=send(svc,p,p.first(),8,true,"Old segment final arrives after reset",3000);observation(label,"after_old_final",after);
  boolean rejected=after.caption().revision()==7&&!after.caption().isFinal()&&after.caption().createdAt()==1000
   &&after.contextCount()==0&&after.selectedCount()==0;
  if(!rejected)ensure(after.caption().revision()==8&&after.caption().isFinal()&&after.caption().createdAt()==3000
   &&after.contextCount()==1&&after.selectedCount()==1&&after.latestContextAt()==3000,"unexpected original failure shape");
  ensure(rejected,"old segment final replaced caption and entered new context");
  ensure(after.duplicates()==1,"blocked event counter");
 }
 static void fresh(Provider p){
  var svc=new ConversateSessionService();send(svc,p,p.first(),7,false,"Before reset partial",1000);reset(svc,2000);
  String text="Fresh question "+p.name()+"?";
  var after=send(svc,p,p.first()+1,0,true,text,3000);observation("fresh_"+p.name(),"after_fresh_final",after);
  admitted(after,p,p.first()+1,0,3000,text);
 }
 static void repeated(Provider p){
  var svc=new ConversateSessionService();send(svc,p,p.first(),7,false,"First partial",1000);reset(svc,2000);
  var middle=send(svc,p,p.first()+1,0,false,"Second partial",3000);
  ensure(middle.caption().utteranceId().equals(p.id(p.first()+1)),"new partial after first reset");
  reset(svc,4000);
  var late=send(svc,p,p.first()+1,1,true,"Delayed second question?",5000);observation("repeated_"+p.name(),"after_second_reset_late_final",late);
  ensure(late.caption().equals(middle.caption())&&late.contextCount()==0&&late.selectedCount()==0,"second reset must fence newly recorded segment");
  var old=send(svc,p,p.first(),8,true,"Delayed first question?",5500);
  ensure(old.caption().equals(middle.caption())&&old.contextCount()==0,"second reset must also fence older segment");
  String text="After both resets "+p.name()+"?";
  admitted(send(svc,p,p.first()+2,0,true,text,6000),p,p.first()+2,0,6000,text);
 }
 static void lower(Provider p){
  var svc=new ConversateSessionService();var before=send(svc,p,p.first()+2,0,false,"Newer segment partial",1000);
  var after=send(svc,p,p.first(),999,true,"Old lower sequence?",2000);observation("lower_"+p.name(),"after_lower_sequence",after);
  ensure(after.caption().equals(before.caption())&&after.contextCount()==0&&after.selectedCount()==0,"lower suffix must be stale despite higher revision");
  ensure(after.duplicates()==1,"stale event counter");
 }
 static void namespaces(String raw){
  var svc=new ConversateSessionService();var nativeP=new Provider(raw,0,0);
  send(svc,nativeP,9,0,false,"Native high partial",1000);reset(svc,2000);
  for(int depth=1;depth<=3;depth++){
   var p=new Provider(raw,depth,0);
   var fresh=send(svc,p,0,0,false,"Separate namespace "+depth,2000+depth*100);
   ensure(fresh.caption().utteranceId().equals(p.id(0))&&fresh.caption().revision()==0,"new namespace must not inherit native reset mark");
  }
  var prior=svc.snapshot(svc.s);observation("namespace_"+raw,"four_separate_namespaces",prior);
  ensure(prior.order().size()==4,"all four full namespaces must be retained");
  for(int depth=0;depth<=3;depth++)ensure(Objects.equals(prior.order().get("legacy-".repeat(depth)+raw),depth==0?9L:0L),"namespace highwater must not be stripped/merged");
  reset(svc,3000);var retained=svc.snapshot(svc.s).caption();
  for(int depth=0;depth<=3;depth++){
   var p=new Provider(raw,depth,0);
   var late=send(svc,p,depth==0?9:0,1,true,"Delayed namespace "+depth+"?",4000+depth*100);
   ensure(late.caption().equals(retained)&&late.contextCount()==0,"each namespace must keep its own reset fence");
  }
  var p=new Provider(raw,3,0);String text="Fresh triple legacy "+raw+"?";
  admitted(send(svc,p,1,0,true,text,5000),p,1,0,5000,text);
  ensure(Objects.equals(svc.s.audioOrder.get(raw),9L),"legacy acceptance must not lower native highwater");
 }
 static Provider[] supportedChain(){
  return new Provider[]{
   new Provider("sx-00000001-0000-0000-0000-000000000001",0,0),
   new Provider("sx-00000002-0000-0000-0000-000000000002",1,0),
   new Provider("sx-00000003-0000-0000-0000-000000000003",1,0),
   new Provider("sx-00000004-0000-0000-0000-000000000004",2,0),
   new Provider("dg",2,0)};
 }
 static ConversateSessionService seedSupportedChain(){
  var svc=new ConversateSessionService();var chain=supportedChain();
  for(int i=0;i<chain.length;i++){
   var after=send(svc,chain[i],0,0,i==4,i==4?"Supported chain final?":"Supported chain partial "+i,1000+i);
   observation("supported_chain","after_stream_"+(i+1),after);
   ensure(after.caption().utteranceId().equals(chain[i].id(0)),"supported fallback stream "+(i+1)+" must be admitted");
  }
  var last=svc.snapshot(svc.s);
  ensure(last.caption().isFinal()&&last.contextCount()==1&&last.selectedCount()==1,"fifth supported stream final must enter caption/context");
  return svc;
 }
 static void streamLimit(){
  var svc=seedSupportedChain();var before=svc.snapshot(svc.s);
  ensure(before.order().size()==5,"supported chain must retain five distinct namespace slots");
  try{send(svc,new Provider("asr",0,1),1,0,false,"Sixth stream",2000);throw new AssertionError("sixth stream accepted");}
  catch(ResponseStatusException e){ensure(e.getStatusCode()==HttpStatus.CONFLICT&&e.getReason().equals("audio_stream_limit"),"exact stream-limit conflict");}
  ensure(svc.s.audioOrder.size()==5&&svc.s.caption.equals(before.caption()),"limit failure must not mutate caption or watermark");
 }
 static void unknown(String id){
  var svc=new ConversateSessionService();sendRaw(svc,id,0,7,false,"Unknown partial",1000,"phone_voice");reset(svc,2000);
  var after=sendRaw(svc,id,0,8,true,"Unknown final question?",3000,"phone_voice");observation("unknown_"+id,"after_final",after);
  ensure(after.caption().revision()==8&&after.caption().isFinal()&&after.caption().createdAt()==3000,"unknown ID behavior must remain accepted");
  ensure(after.contextCount()==1&&after.selectedCount()==1&&after.order().isEmpty()&&after.resetMark().isEmpty(),"unknown ID must remain outside provider watermarks");
 }
 static void direct(int depth){
  var svc=new ConversateSessionService();var p=new Provider("dg",depth,0);
  var before=send(svc,p,0,7,false,"Voice partial",1000);reset(svc,2000);
  var after=sendRaw(svc,"dg-0",depth,8,true,"Direct question depth "+depth+"?",3000,"direct");observation("direct_depth"+depth,"after_direct_final",after);
  ensure(after.caption().equals(before.caption()),"direct input must not alter voice caption");
  ensure(after.contextCount()==1&&after.selectedCount()==1&&after.latestContextAt()==3000,"direct input must bypass phone-voice fences and admit context");
 }
 static void detach(){
  var svc=new ConversateSessionService();var p=new Provider("dg",0,0);
  int[] closed={0};AutoCloseable capture=()->closed[0]++;svc.s.capture=capture;
  send(svc,p,1,7,false,"Partial before detach",1000);reset(svc,2000);
  send(svc,p,2,0,true,"Stored question before detach?",3000);svc.seedVisible();svc.s.captionRenderedAt=3001L;
  int retained=svc.s.policy.retainedCount();
  ensure(!svc.s.audioOrder.isEmpty()&&!svc.s.contextResetAudioMark.isEmpty()&&!svc.s.visible.isEmpty(),"detach precondition");
  var returned=svc.detach();
  ensure(returned==capture&&closed[0]==0,"detach returns but does not itself close capture");
  ensure(svc.s.capture==null&&svc.s.caption==null&&svc.s.visible.isEmpty(),"detach clears capture/caption/visible");
  ensure(svc.s.audioOrder.isEmpty()&&svc.s.contextResetAudioMark.isEmpty(),"detach clears both ordering maps");
  ensure(svc.s.firstTranscriptAt==null&&svc.s.finalTranscriptAt==null&&svc.s.captionRenderedAt==null,"detach clears caption timestamps");
  ensure(svc.s.audio.state().equals("STOPPED"),"detach marks audio stopped");
  ensure(svc.s.context.size()==1&&svc.s.policy.retainedCount()==retained,"detach alone must preserve policy/context");
 }
 static ConversateSessionService restartSetup(int depth){
  var svc=new ConversateSessionService();var p=new Provider("dg",depth,0);
  send(svc,p,5,7,true,"Old capture first question?",1000);reset(svc,2000);
  send(svc,p,6,8,true,"Old capture retained question?",3000);
  return svc;
 }
 static void newCapture(int depth){
  var svc=restartSetup(depth);var s=svc.s;var before=svc.snapshot(s);var old=s.capture;int retained=s.policy.retainedCount();
  ensure(before.contextCount()==1&&retained>0,"restart setup history/policy");
  s.publicDisplay=true;svc.captureFinished(s.owner,s.id,s.epoch,old);
  ensure(s.capture==null&&s.audio.state().equals("WAITING"),"captureFinished leaves display waiting");
  AutoCloseable next=()->{};svc.registerCapture(s.owner,s.id,s.epoch,next);
  var registered=svc.snapshot(s);observation("new_capture_depth"+depth,"after_register",registered);
  ensure(s.capture==next&&s.captureEpoch==s.epoch,"new capture identity/epoch");
  ensure(s.audioOrder.isEmpty()&&s.contextResetAudioMark.isEmpty(),"new capture must clear both ordering maps");
  ensure(s.policy.retainedCount()==0,"existing policy.clear must remain");
  ensure(registered.caption().equals(before.caption())&&registered.contextCount()==before.contextCount()
   &&registered.selectedCount()==before.selectedCount()&&registered.latestContextAt()==before.latestContextAt()
   &&registered.contextEpoch()==before.contextEpoch()&&registered.cutoff()==before.cutoff()
   &&registered.epoch()==before.epoch(),"register must preserve caption/context epoch/history");
  var after=send(svc,new Provider("dg",depth,0),0,0,true,"Fresh restarted capture question?",4000);
  observation("new_capture_depth"+depth,"after_reused_id_zero",after);
  ensure(after.caption().utteranceId().equals("legacy-".repeat(depth)+"dg-0")&&after.caption().revision()==0
   &&after.caption().createdAt()==4000&&after.caption().isFinal(),"new capture must admit reused ID zero");
  ensure(after.contextCount()==2&&after.selectedCount()==2,"new capture must retain old history plus fresh turn");
 }
 static void failedRegister(String failure){
  var svc=restartSetup(0);var s=svc.s;
  if(!failure.equals("active"))svc.captureFinished(s.owner,s.id,s.epoch,s.capture);
  if(failure.equals("paused"))s.state="PAUSED";
  var before=svc.snapshot(s);var capture=s.capture;int retained=s.policy.retainedCount();
  ensure(!before.order().isEmpty()&&!before.resetMark().isEmpty(),"failed-register setup maps");
  try{svc.registerCapture(failure.equals("owner")?"other":s.owner,s.id,s.epoch+(failure.equals("epoch")?1:0),()->{});throw new AssertionError("invalid register accepted");}
  catch(ResponseStatusException e){
   String reason=switch(failure){case "active"->"capture_active";case "owner"->"assist_not_found";case "epoch"->"stale_epoch";default->"assist_paused";};
   ensure(e.getReason().equals(reason),"failed-register exact reason");
  }
  var after=svc.snapshot(s);
  ensure(after.order().equals(before.order())&&after.resetMark().equals(before.resetMark()),"failed register must not clear maps");
  ensure(s.capture==capture&&s.policy.retainedCount()==retained&&after.caption().equals(before.caption())
   &&after.contextCount()==before.contextCount()&&after.contextEpoch()==before.contextEpoch(),"failed register must preserve identity/policy/content");
 }
 static void oldExpectedCapture(){
  var svc=restartSetup(0);var s=svc.s;var old=s.capture;
  svc.captureFinished(s.owner,s.id,s.epoch,old);AutoCloseable next=()->{};svc.registerCapture(s.owner,s.id,s.epoch,next);
  var before=svc.snapshot(s);int retained=s.policy.retainedCount();
  var u=transportAndBridge("dg-0",0,0,true,"Late old callback?");
  try{svc.submit(s.owner,s.id,s.epoch,u,"phone_voice",null,old);throw new AssertionError("old capture callback accepted");}
  catch(ResponseStatusException e){ensure(e.getStatusCode()==HttpStatus.CONFLICT&&e.getReason().equals("capture_not_active"),"old expectedCapture exact conflict");}
  ensure(s.capture==next&&s.policy.retainedCount()==retained&&svc.snapshot(s).equals(before),"old callback must not mutate new capture state");
  svc.captureFinished(s.owner,s.id,s.epoch,old);
  ensure(s.capture==next&&svc.snapshot(s).equals(before),"late captureFinished must not detach new capture");
 }
 static void emptyReset(int depth){
  var svc=new ConversateSessionService();var cut=reset(svc,1000);
  ensure(cut.order().isEmpty()&&cut.resetMark().isEmpty(),"reset before transcripts has empty marks");
  var p=new Provider("dg",depth,0);String text="First fresh question after empty reset?";
  admitted(send(svc,p,0,0,true,text,2000),p,0,0,2000,text);
 }
 static void oldPartial(int depth){
  var svc=new ConversateSessionService();var p=new Provider("dg",depth,0);
  var before=send(svc,p,0,7,false,"Known pre-reset partial",1000);reset(svc,2000);
  var after=send(svc,p,0,8,false,"Delayed higher revision partial",3000);
  observation("old_partial_depth"+depth,"after_reset_partial",after);
  ensure(after.caption().equals(before.caption())&&after.contextCount()==0&&after.selectedCount()==0
   &&after.duplicates()==1,"known old segment partial must be fenced just like final");
 }
 public static void main(String[] args){
  for(String raw:List.of("dg","asr",SX))for(int depth=0;depth<=3;depth++){
   var p=new Provider(raw,depth,raw.equals("asr")?1:0);
   test("delayed_"+p.name(),()->originalDelayedFinalOracle(p));
   test("fresh_"+p.name(),()->fresh(p));
   test("repeated_"+p.name(),()->repeated(p));
   test("lower_"+p.name(),()->lower(p));
  }
  for(String raw:List.of("dg","asr",SX))test("namespace_"+raw,()->namespaces(raw));
  test("supported_five_stream_trajectory",()->seedSupportedChain());
  test("sixth_stream_limit",()->streamLimit());
  for(String id:List.of("typed-request","legacy-legacy-legacy-legacy-dg-0","legacy-other-0"))test("unknown_"+id,()->unknown(id));
  test("direct_native",()->direct(0));test("direct_triple_legacy",()->direct(3));test("detach_cleanup",()->detach());
  test("new_capture_native",()->newCapture(0));test("new_capture_triple_legacy",()->newCapture(3));
  for(String failure:List.of("active","owner","epoch","paused"))test("failed_register_"+failure,()->failedRegister(failure));
  test("old_expected_capture",()->oldExpectedCapture());
  test("empty_reset_native",()->emptyReset(0));test("empty_reset_triple_legacy",()->emptyReset(3));
  test("old_partial_native",()->oldPartial(0));test("old_partial_triple_legacy",()->oldPartial(3));
  System.out.println("{\"record\":\"summary\",\"pass\":"+passed+",\"fail\":"+failed+",\"assertions\":"+checks+"}");
  if(failed>0)System.exit(1);
 }
}
"""


def build_sources(sources: dict[str, Source]) -> dict[str, str]:
    session = sources["ConversateSessionService.java"]
    start = session.unique(
        "Snapshot submit(String owner,String id,long epoch,ConversateQuestionPolicy.Utterance utterance,String inputPath,String requestId,AutoCloseable expectedCapture)"
    )
    stop = session.unique("if(rolling&&!activated){")
    if stop <= start:
        raise ValueError("submit context-admission boundary moved")
    submit = session.record("submit through context admission", start, stop)
    if submit.count("remember(s,contextKey,current,clock.millis());") != 1:
        raise ValueError("expected one context-admission end anchor")
    reset_at = session.unique('case "context_reset" -> {')
    opening = session.text.index("{", reset_at)
    reset = session.record("context_reset body", opening + 1, session.block_end(opening) - 1)
    methods = [
        session.method(signature) for signature in (
            "private static boolean staleAudio(",
            "private static boolean preResetAudio(",
            "private static void rememberAudioOrder(",
            "private static void pruneContext(",
            "private static void resetCueTracking(",
            "private List<String> selectedContext(",
            "private void remember(",
            "private AutoCloseable detachCapture(",
            "void registerCapture(",
            "void captureFinished(",
            "private Session owned(",
        )
    ]
    if sum(m.count("u.utteranceId().matches(") for m in methods[:3]) != 3:
        raise ValueError("expected exactly three source stream-ID matcher sites")
    prefix = sources["FailoverAsrTransport.java"].line(
        'if(copy.path("type").asText().equals("transcript"))copy.put("utteranceId","legacy-"+copy.path("utteranceId").asText());'
    )
    bridge = sources["ConversateAsrBridge.java"].line(
        "var accepted=new ConversateQuestionPolicy.Utterance(utterance,utterance,(int)revision,fin,text,confidence,words);"
    )
    generated = dict(FACADES)
    generated["ConversateQuestionPolicy.java"] = sources["ConversateQuestionPolicy.java"].text
    generated["ConversateSessionService.java"] = (
        SESSION_TEMPLATE.replace("/* @SUBMIT@ */", submit)
        .replace("/* @RESET@ */", reset)
        .replace("/* @METHODS@ */", "\n".join(methods))
    )
    generated["ConversateLegacyResetProbe.java"] = (
        PROBE_TEMPLATE.replace("/* @PREFIX@ */", prefix).replace("/* @BRIDGE@ */", bridge)
    )
    return generated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product-root", required=True, type=Path,
                        help="Explicit source root containing main/java")
    parser.add_argument("--session-source", type=Path,
                        help="Override only ConversateSessionService.java with a candidate")
    parser.add_argument("--out", required=True, type=Path, help="New or empty output directory outside product root")
    parser.add_argument("--java-home", type=Path, help="JDK home; otherwise JAVA_HOME/PATH")
    args = parser.parse_args()
    product_root, out = args.product_root.resolve(), args.out.resolve()
    if out == product_root or product_root in out.parents or out in product_root.parents:
        parser.error("--out must be separate from the product root")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        parser.error("--out must be new or empty; existing outputs are never overwritten")
    out.mkdir(parents=True, exist_ok=True)
    run_id = "conversate-legacy-reset-" + str(uuid.uuid4())
    receipt: dict = {"runId": run_id, "scope": SCOPE, "productWrites": 0,
                     "expectedCases": EXPECTED_CASES, "fullRuntime": "NOT_RUN",
                     "startedUtc": datetime.now(timezone.utc).isoformat(),
                     "exactargv": [sys.executable, *sys.argv]}
    try:
        source_dir = product_root / "main/java/com/example/lms/assist"
        paths = {name: source_dir / name for name in FILES}
        if args.session_source:
            paths["ConversateSessionService.java"] = args.session_source.resolve()
        for source_path in paths.values():
            if out == source_path or out in source_path.parents:
                raise ValueError("output directory must not contain a source input")
        sources = {name: Source(file) for name, file in paths.items()}
        generated = build_sources(sources)
        src, classes = out / "src", out / "classes"
        src.mkdir()
        classes.mkdir()
        for name, content in generated.items():
            (src / name).write_text(content, encoding="utf-8", newline="\n")
        manifest = {
            "runId": run_id, "scope": SCOPE,
            "sources": {name: {"path": str(s.path), "sha256": s.sha, "spans": s.spans}
                        for name, s in sources.items()},
            "generated": {name: digest((src / name).read_bytes()) for name in generated},
            "regressionSha256": digest(Path(__file__).read_bytes()),
        }
        (out / "SOURCE-FRAGMENTS.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        java_home = args.java_home or (Path(os.environ["JAVA_HOME"]) if os.environ.get("JAVA_HOME") else None)
        extension = ".exe" if os.name == "nt" else ""
        javac = str(java_home / "bin" / ("javac" + extension)) if java_home else shutil.which("javac")
        java = str(java_home / "bin" / ("java" + extension)) if java_home else shutil.which("java")
        if not java or not javac:
            raise ValueError("JDK not found; pass --java-home")
        compile_result = subprocess.run(
            [javac, "-encoding", "UTF-8", "-d", str(classes), *[str(src / name) for name in generated]],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
        )
        (out / "compile.log").write_text(compile_result.stdout + compile_result.stderr, encoding="utf-8")
        receipt.update(compileExit=compile_result.returncode, javaExit=None,
                       sourceHashes={name: s.sha for name, s in sources.items()})
        if compile_result.returncode != 0:
            print(compile_result.stdout + compile_result.stderr, file=sys.stderr)
            return 2
        result = subprocess.run(
            [java, "-cp", str(classes), "com.example.lms.assist.ConversateLegacyResetProbe"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
        )
        (out / "run.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        records = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
        cases = [row for row in records if row.get("record") == "case"]
        observations = [row for row in records if row.get("record") == "observation"]
        stable = all(digest(s.path.read_bytes()) == s.sha for s in sources.values())
        receipt.update(javaExit=result.returncode, sourceStable=stable, cases=cases,
                       observations=observations, passed=sum(row["status"] == "PASS" for row in cases),
                       failed=sum(row["status"] == "FAIL" for row in cases),
                       summaries=[row for row in records if row.get("record") == "summary"])
        receipt["pass"], receipt["fail"] = receipt["passed"], receipt["failed"]
        for row in cases:
            print(f'{row["status"]} {row["name"]}' + (f': {row["failure"]}' if "failure" in row else ""))
        print(f'runId={run_id} javac={compile_result.returncode} java={result.returncode} '
              f'PASS={receipt["passed"]} FAIL={receipt["failed"]} stable={stable} output={out}')
        if result.stderr:
            print(result.stderr, file=sys.stderr)
        if not stable or len(cases) != EXPECTED_CASES:
            receipt["error"] = "source changed during execution or suite did not finish"
            return 2
        return result.returncode if result.returncode != 0 else (1 if receipt["failed"] else 0)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        receipt["error"] = str(error)
        print(str(error), file=sys.stderr)
        return 2
    finally:
        receipt["endedUtc"] = datetime.now(timezone.utc).isoformat()
        (out / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
