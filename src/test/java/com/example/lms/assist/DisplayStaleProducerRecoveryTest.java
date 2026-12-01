package com.example.lms.assist;

import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.*;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;
import java.time.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class DisplayStaleProducerRecoveryTest {
 static AnnotationConfigApplicationContext db;
 static NovaFocusHistoryService history;
 final ObjectMapper json=new ObjectMapper();
 static final String OLD="a".repeat(32),FRESH="b".repeat(32),SUB="c".repeat(32),CHANNEL="test-12546004205d42bb992836e6a15de87d";
 MutableClock clock;ConversateSessionService sessions;NovaFocusService focus;NovaFocusAnswer answer;ClientOwnerKeyResolver owners;DisplayConversateController controller;MockHttpServletRequest http;
 @BeforeAll static void database(){db=new AnnotationConfigApplicationContext(NovaFocusHistoryTest.Database.class);history=db.getBean(NovaFocusHistoryService.class);}
 @AfterAll static void databaseClose(){if(db!=null)db.close();}
 @BeforeEach void setup(){
  clock=new MutableClock();sessions=spy(new ConversateSessionService(clock));owners=mock(ClientOwnerKeyResolver.class);when(owners.ownerKey()).thenReturn("synthetic-owner-"+UUID.randomUUID());
  answer=mock(NovaFocusAnswer.class);ObjectProvider<NovaFocusAnswer> answers=mock(ObjectProvider.class);when(answers.getIfAvailable()).thenReturn(answer);
  focus=new NovaFocusService(history,answers,null,clock);ReflectionTestUtils.setField(sessions,"novaFocus",focus);
  controller=new DisplayConversateController(sessions,owners,new InterviewDemoPublicAddress(),clock);
  ReflectionTestUtils.setField(controller,"phoneTestEnabled",true);ReflectionTestUtils.setField(controller,"novaFocus",focus);ReflectionTestUtils.setField(controller,"focusHistory",history);
  http=new MockHttpServletRequest();http.setScheme("https");http.setServerName("example.test");http.setServerPort(443);http.addHeader("Origin","https://example.test");http.addHeader("X-Display-Client","1");http.addHeader("X-Display-Test-Channel",CHANNEL);
 }
 @AfterEach void close(){focus.close();sessions.close();verifyNoInteractions(answer);}
 DisplayRelay relay(){return (DisplayRelay)ReflectionTestUtils.getField(controller,"relay");}
 DisplayConversateController.View prepare(String client,boolean activate){return controller.phoneTest(new DisplayConversateController.Connection(null,0,client,activate,false),http).getBody();}
 DisplayConversateController.Connection connection(DisplayConversateController.View v,String client){return new DisplayConversateController.Connection(v.assistId(),v.epoch(),client);}
 NovaFocusService.LocalStore read(DisplayConversateController.View v,String client){return (NovaFocusService.LocalStore)controller.focusSettingsRead(connection(v,client),http).getBody();}
 NovaFocusHistoryService.Settings save(DisplayConversateController.View v,String client,long version,ObjectNode patch){
  return (NovaFocusHistoryService.Settings)controller.focusSettings(DisplayConversateController.FocusSettings.fromJson(v.assistId(),v.epoch(),client,version,patch),http).getBody();
 }
 Map<?,?> relayStatus(DisplayConversateController.View view){return (Map<?,?>)view.testStatus().get("relay");}
 @Test void staleOwnReloadClearsOnlyReferenceAndNormalClaimRestoresSettings() throws Exception {
  var first=prepare(OLD,true);var original=read(first,OLD);assertTrue(original.settings().waitForUtteranceEndOrDefault());assertTrue(original.settings().followupContextEnabledOrDefault());assertTrue(original.settings().cameraAliases().isEmpty());
  var originalOther=(ObjectNode)json.valueToTree(original.settings());for(String k:List.of("waitForUtteranceEnd","followupContextEnabled","cameraAliases"))originalOther.remove(k);
  var off=json.createObjectNode().put("waitForUtteranceEnd",false).put("followupContextEnabled",false);off.putArray("cameraAliases").add("test photo one").add("test photo two");
  var edited=save(first,OLD,original.settingsVersion(),off);assertEquals(original.settingsVersion()+1,edited.settingsVersion());
  var prior=relay().active(CHANNEL);clock.now+=493618;
  var refreshed=prepare(FRESH,false);
  assertEquals("none",relayStatus(refreshed).get("activeEventOwner"),"expired own reference blocks normal manual/settings entry after document reload");
  assertNull(relay().active(CHANNEL),"preparation must only clear stale reference, never auto-claim");assertFalse(refreshed.focusProducer());assertTrue((boolean)refreshed.testStatus().get("canClaimProducer"));
  clock.now+=6001;sessions.maintain();clock.now+=6001;sessions.maintain();
  var manualReady=controller.poll(connection(refreshed,FRESH),http).getBody();assertEquals("PAUSED",manualReady.state());assertEquals("OUTPUT_PAUSED",manualReady.reason());assertFalse(manualReady.ready());assertEquals("none",relayStatus(manualReady).get("activeEventOwner"));
  var fixture=Map.of("assistId",manualReady.assistId(),"epoch",manualReady.epoch(),"state",manualReady.state(),"reason",manualReady.reason(),"ready",manualReady.ready(),"focusProducer",manualReady.focusProducer(),"role",manualReady.role(),"testStatus",Map.of("canClaimProducer",manualReady.testStatus().get("canClaimProducer"),"relay",Map.of("activeEventOwner",relayStatus(manualReady).get("activeEventOwner"))));
  java.nio.file.Files.writeString(java.nio.file.Path.of("data/agent-handoff/codex-autonomy/n4-stale-producer-20261025/manual-ready-view.json"),json.writeValueAsString(fixture));
  assertEquals(edited.settingsVersion(),history.settings(prior.owner(),CHANNEL).settingsVersion());assertFalse(history.settings(prior.owner(),CHANNEL).settings().waitForUtteranceEndOrDefault());
  assertEquals(403,assertThrows(ResponseStatusException.class,()->read(refreshed,OLD)).getStatusCode().value());
  var claimed=prepare(FRESH,true);assertTrue(claimed.focusProducer());var saved=read(claimed,FRESH);assertEquals(edited.settingsVersion(),saved.settingsVersion());assertFalse(saved.settings().waitForUtteranceEndOrDefault());assertFalse(saved.settings().followupContextEnabledOrDefault());assertEquals(2,saved.settings().cameraAliases().size());
  var restore=json.createObjectNode().put("waitForUtteranceEnd",true).put("followupContextEnabled",true);restore.putArray("cameraAliases");
  var restored=save(claimed,FRESH,saved.settingsVersion(),restore);var finalRead=read(claimed,FRESH);assertEquals(restored.settingsVersion(),finalRead.settingsVersion());assertTrue(finalRead.settings().waitForUtteranceEndOrDefault());assertTrue(finalRead.settings().followupContextEnabledOrDefault());assertTrue(finalRead.settings().cameraAliases().isEmpty());assertEquals(1200,finalRead.settings().utteranceQuietMs());
  var finalOther=(ObjectNode)json.valueToTree(finalRead.settings());for(String k:List.of("waitForUtteranceEnd","followupContextEnabled","cameraAliases"))finalOther.remove(k);assertEquals(originalOther,finalOther,"restore changes only original three fields");
  assertEquals(409,assertThrows(ResponseStatusException.class,()->save(claimed,FRESH,saved.settingsVersion(),off)).getStatusCode().value());
  assertEquals(403,assertThrows(ResponseStatusException.class,()->read(claimed,OLD)).getStatusCode().value());
 }
 @Test void freshOtherClientAndPresenceRenewalRemainProtected(){
  var first=prepare(OLD,true);var original=relay().active(CHANNEL);clock.now+=10000;
  assertEquals(OLD,relayStatus(prepare(FRESH,false)).get("activeEventOwner"));assertEquals(original,relay().active(CHANNEL));
  controller.poll(connection(first,OLD),http);clock.now++;assertEquals(OLD,relayStatus(prepare(FRESH,false)).get("activeEventOwner"));assertEquals(original,relay().active(CHANNEL));
 }
 @Test void foreignOwnerStaleProducerCannotBeClearedOrClaimed(){
  prepare(OLD,true);var original=relay().active(CHANNEL);clock.now+=493618;when(owners.ownerKey()).thenReturn("different-owner");
  var foreign=prepare(FRESH,false);assertEquals(OLD,relayStatus(foreign).get("activeEventOwner"));assertFalse((boolean)foreign.testStatus().get("canClaimProducer"));assertEquals(original,relay().active(CHANNEL));
  assertEquals(403,assertThrows(ResponseStatusException.class,()->prepare(FRESH,true)).getStatusCode().value());assertEquals(original,relay().active(CHANNEL));
 }
 @Test void sameClientReconnectRenewsInsteadOfClearingItsReference(){
  prepare(OLD,true);var original=relay().active(CHANNEL);clock.now+=493618;var same=prepare(OLD,false);assertTrue(same.focusProducer());assertEquals(original,relay().active(CHANNEL));assertEquals(clock.now,relayStatus(same).get("lastProducerSeenAt"));
 }
 @Test void staleButCapturingProducerRemainsProtected(){
  var first=prepare(OLD,true);var original=relay().active(CHANNEL);sessions.audioMetrics(original.owner(),first.assistId(),first.epoch(),new ConversateSessionService.AudioMetrics(1,0,0,0,0,"RUNNING"));clock.now+=493618;
  assertEquals(OLD,relayStatus(prepare(FRESH,false)).get("activeEventOwner"));assertEquals(original,relay().active(CHANNEL));
 }
 @Test void staleButActiveFocusRemainsProtected(){
  prepare(OLD,true);var original=relay().active(CHANNEL);clock.now+=493618;var active=mock(NovaFocusService.class);when(active.active(original.assistId())).thenReturn(true);ReflectionTestUtils.setField(controller,"novaFocus",active);
  assertEquals(OLD,relayStatus(prepare(FRESH,false)).get("activeEventOwner"));assertEquals(original,relay().active(CHANNEL));
 }
 @Test void staleButInFlightWorkRemainsProtected() throws Exception {
  prepare(OLD,true);var original=relay().active(CHANNEL);var s=sessions.status(original.owner(),original.assistId());var node=(ObjectNode)json.valueToTree(s.metrics());node.put("inFlight",1);var metrics=json.treeToValue(node,ConversateSessionService.Metrics.class);
  var busy=new ConversateSessionService.Snapshot(s.assistId(),s.epoch(),s.state(),s.card(),s.version(),s.outputConnections(),s.reason(),metrics,s.audio(),s.diagnostics(),s.caption(),s.focus());
  doReturn(busy).when(sessions).status(original.owner(),original.assistId());clock.now+=493618;
  assertEquals(OLD,relayStatus(prepare(FRESH,false)).get("activeEventOwner"));assertEquals(original,relay().active(CHANNEL));
 }
 static class MutableClock extends Clock {long now=100000;public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId zone){return this;}public Instant instant(){return Instant.ofEpochMilli(now);}}
}
