package com.example.lms.assist;

import com.example.lms.api.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.Cookie;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.*;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;

class NovaGuestWebTest {
    static class Time extends Clock {
        volatile long now=1_700_000_000_000L;
        public ZoneId getZone(){return ZoneOffset.UTC;}
        public Clock withZone(ZoneId zone){return this;}
        public Instant instant(){return Instant.ofEpochMilli(now);}
    }
    static class Fixture implements AutoCloseable {
        final Time time=new Time(); final ObjectMapper json=new ObjectMapper();
        final NovaFocusHistoryService history=mock(NovaFocusHistoryService.class);
        final FocusMemoryService memory=mock(FocusMemoryService.class);
        final NovaFocusAnswer answer=mock(NovaFocusAnswer.class);
        final PublicRequestBudgetGuard budgets=spy(new PublicRequestBudgetGuard());
        final GuestDemoIdentity ids=new GuestDemoIdentity(budgets,time);
        final NovaFocusService focus;final MockMvc web;
        Fixture(){
            // Synthetic answer/identity fixture; the monetary suite restores the real guard for unknown costs.
            doNothing().when(budgets).validateGuestMoney(anyString());
            ReflectionTestUtils.setField(ids,"enabled",true);
            @SuppressWarnings("unchecked") var provider=(ObjectProvider<NovaFocusAnswer>)mock(ObjectProvider.class);
            when(provider.getIfAvailable()).thenReturn(answer);
            var admission=mock(PublicChatAdmissionGuard.class);
            when(admission.tryAcquire(anyString())).thenReturn(Optional.of(mock(PublicChatAdmissionGuard.Lease.class)));
            when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,GuestDemoIdentity.settings(400)));
            focus=new NovaFocusService(history,provider,admission,time);ReflectionTestUtils.setField(focus,"memories",memory);
            ReflectionTestUtils.setField(ids,"focus",focus);
            web=MockMvcBuilders.standaloneSetup(new GuestDemoController(ids,focus)).addFilters(new GuestDemoFilter(ids)).build();
        }
        GuestDemoIdentity.Session guest() throws Exception {
            var s=ids.issue();assertEquals(200,web.perform(get("/demo/nova/session").cookie(cookie(s))).andReturn().getResponse().getStatus());return s;
        }
        Cookie cookie(GuestDemoIdentity.Session s){return new Cookie(GuestDemoIdentity.COOKIE_NAME,ids.signedToken(s));}
        MvcResult post(String path,GuestDemoIdentity.Session s,String body)throws Exception {
            return web.perform(postRequest(path,s,body)).andReturn();
        }
        org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder postRequest(String path,GuestDemoIdentity.Session s,String body){
            return org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post(path).cookie(cookie(s)).header(GuestDemoIdentity.CSRF_HEADER,s.csrf).contentType("application/json").content(body);
        }
        void noStorage(){verifyNoInteractions(history,memory);}
        public void close(){focus.close();}
    }
    @Test void missingExpiredForgedCookiesRecoverOnlyFreshGuestAndForeignStateClaimsAreRejected()throws Exception {
        try(var f=new Fixture()){
            var a=f.guest();var b=f.guest();
            var missing=f.web.perform(get("/demo/nova/state")).andReturn();assertEquals(200,missing.getResponse().getStatus());assertNotNull(missing.getResponse().getHeader("Set-Cookie"));
            var bad=new Cookie(GuestDemoIdentity.COOKIE_NAME,f.ids.signedToken(a)+"x");
            var forged=f.web.perform(get("/demo/nova/state").cookie(bad)).andReturn();assertEquals(200,forged.getResponse().getStatus());assertNotNull(forged.getResponse().getHeader("Set-Cookie"));
            assertEquals(400,f.web.perform(get("/demo/nova/state").cookie(f.cookie(a)).param("assistId",b.assistId)).andReturn().getResponse().getStatus());
            f.time.now+=GuestDemoIdentity.TTL_MS;
            var expired=f.web.perform(get("/demo/nova/state").cookie(f.cookie(a))).andReturn();assertEquals(200,expired.getResponse().getStatus());assertNotNull(expired.getResponse().getHeader("Set-Cookie"));
            assertNull(f.focus.view(a.owner(),a.assistId,1));f.noStorage();verifyNoInteractions(f.answer);
        }
    }
    @Test void clientOwnerSessionChannelEpochProducerClaimsAreRejectedAndExistingOwnerIsUnchanged()throws Exception {
        try(var f=new Fixture()){
            f.focus.attach("synthetic-owner","live","owner-assist",7);
            var owner=f.focus.view("synthetic-owner","owner-assist",7);clearInvocations(f.history);
            var a=f.guest();var b=f.guest();
            for(String field:List.of("owner","guestId","assistId","channel","epoch","producer","sessionId")){
                String value=field.equals("epoch")?"7":field.equals("producer")?"true":"\"owner-assist\"";
                var result=f.post("/demo/nova/question",a,"{\"requestId\":\"spoof-"+field+"\",\"text\":\"synthetic\",\""+field+"\":"+value+"}");
                assertEquals(field.equals("owner")?403:400,result.getResponse().getStatus(),field);
            }
            assertEquals(owner,f.focus.view("synthetic-owner","owner-assist",7));
            assertNotEquals(a.owner(),b.owner());assertNull(f.focus.view(a.owner(),b.assistId,1));
            assertEquals("focus_session_stale",assertThrows(IllegalArgumentException.class,()->f.focus.input(a.owner(),"owner-assist",7,"fake","text")).getMessage());
            f.noStorage();verifyNoInteractions(f.answer);
        }
    }
    @Test void guestSettingsStayTemporaryAndAttemptsToEnableMemoryCameraModelOrWebAreDenied()throws Exception {
        try(var f=new Fixture()){
            var a=f.guest();var b=f.guest();
            assertEquals(200,f.post("/demo/nova/settings",a,"{\"settingsVersion\":0,\"answerLengthChars\":200}").getResponse().getStatus());
            assertEquals(200,f.focus.settings(a.owner(),a.assistId,1).settings().answerLengthChars());
            assertEquals(400,f.focus.settings(b.owner(),b.assistId,1).settings().answerLengthChars());
            for(String field:List.of("memory","cameraAllowed","snapshot","modelId","webSearchEnabled","owner","assistId"))
                assertEquals(field.equals("owner")?403:400,f.post("/demo/nova/settings",a,"{\"settingsVersion\":1,\"answerLengthChars\":400,\""+field+"\":true}").getResponse().getStatus(),field);
            var safe=f.focus.settings(a.owner(),a.assistId,1).settings();assertFalse(safe.effectiveRecallEnabled());assertFalse(safe.effectiveRememberFactsEnabled());assertFalse(safe.snapshotOrDefault().cameraAllowedOrDefault());f.noStorage();
        }
    }
    @Test void memoryReadSaveDeleteCameraAndHistoryAreBlockedAtHttpAndServiceBoundary()throws Exception {
        try(var f=new Fixture()){
            var a=f.guest();
            for(String path:List.of("/api/assist/display/focus/memory/read","/api/assist/display/focus/memory/save","/api/assist/display/focus/memory/delete","/api/assist/display/focus/snapshot/result","/api/assist/display/focus/history","/api/assist/display/audio/start","/api/assist/display/phone-test","/admin/debug-events","/api/chat/conversations/export"))
                assertEquals(403,f.post(path,a,"{}").getResponse().getStatus(),path);
            assertThrows(org.springframework.web.server.ResponseStatusException.class,()->f.focus.memoryList(a.owner(),a.assistId,1));
            assertThrows(org.springframework.web.server.ResponseStatusException.class,()->f.focus.memorySave(a.owner(),a.assistId,1,null));
            assertThrows(org.springframework.web.server.ResponseStatusException.class,()->f.focus.memoryDelete(a.owner(),a.assistId,1,"fixture",1,1));
            assertThrows(org.springframework.web.server.ResponseStatusException.class,()->f.focus.open(a.owner(),a.assistId,1,"lens","CAMERA"));
            assertThrows(org.springframework.web.server.ResponseStatusException.class,()->f.focus.snapshotResult(a.owner(),a.assistId,1,"request","capture","fake","image/jpeg",null));f.noStorage();
        }
    }
    @Test void twoGuestsUseExistingAnswerFlowWithoutMemoryOrHistoryWrites()throws Exception {
        try(var f=new Fixture()){
            var a=f.guest();var b=f.guest();
            doAnswer(call->{assertNull(call.getArgument(0));assertNull(call.getArgument(5));return new NovaFocusAnswer.Result("answer:"+call.getArgument(1),null);})
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            assertEquals(200,f.post("/demo/nova/question",a,"{\"requestId\":\"request-a\",\"text\":\"fixture-a\"}").getResponse().getStatus());
            assertEquals(200,f.post("/demo/nova/question",b,"{\"requestId\":\"request-b\",\"text\":\"fixture-b\"}").getResponse().getStatus());
            f.time.now+=1300;f.focus.maintain();
            for(int i=0;i<100&&(f.focus.view(a.owner(),a.assistId,1).answerText().isEmpty()||f.focus.view(b.owner(),b.assistId,1).answerText().isEmpty());i++)Thread.sleep(10);
            assertEquals("answer:fixture-a",f.focus.view(a.owner(),a.assistId,1).answerText());assertEquals("answer:fixture-b",f.focus.view(b.owner(),b.assistId,1).answerText());
            verify(f.answer,times(2)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());f.noStorage();
        }
    }
    @Test void duplicateRequestCannotChangeQuestionOrSpendExtraQuotaAndEleventhReturnsGuestQuota()throws Exception {
        try(var f=new Fixture()){
            var a=f.guest();
            assertEquals(200,f.post("/demo/nova/question",a,"{\"requestId\":\"same\",\"text\":\"first\"}").getResponse().getStatus());
            assertEquals(200,f.post("/demo/nova/question",a,"{\"requestId\":\"same\",\"text\":\"first\"}").getResponse().getStatus());
            assertEquals(409,f.post("/demo/nova/question",a,"{\"requestId\":\"same\",\"text\":\"different\"}").getResponse().getStatus());
            assertEquals(1,f.ids.used(a));
            for(int i=1;i<10;i++)f.ids.question(a,"count-"+i,"synthetic");
            var result=f.post("/demo/nova/question",a,"{\"requestId\":\"eleven\",\"text\":\"synthetic\"}");
            assertEquals(429,result.getResponse().getStatus());assertTrue(result.getResponse().getContentAsString().contains("guest_quota"));f.noStorage();verifyNoInteractions(f.answer);
        }
    }
    @Test void offFlagBlocksPageApiAndRawStaticPathsThroughRealDispatcher()throws Exception {
        try(var f=new Fixture()){
            ReflectionTestUtils.setField(f.ids,"enabled",false);
            for(String path:List.of("/demo/nova","/demo/nova/session","/demo/nova/state","/demo/nova/config","/demo/nova/index.html"))
                assertEquals(404,f.web.perform(get(path)).andReturn().getResponse().getStatus());f.noStorage();
        }
    }
    @Test void serviceViewRejectsExactIdentityExpiryBeforeAnyPurgeOrMaintenance()throws Exception {
        try(var f=new Fixture()){
            var a=f.guest();f.time.now=a.expiresAt;
            assertNull(f.focus.view(a.owner(),a.assistId,1));
        }
    }
    @Test void deletedCookiePostIssuesNewGuestButNeverReplaysMutationAndCannotResetExistingQuota()throws Exception {
        try(var f=new Fixture()){
            var old=f.guest();for(int i=0;i<10;i++)f.ids.question(old,"spent-"+i,"synthetic");
            var response=f.web.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post("/demo/nova/question")
                .cookie(new Cookie("ownerKey","synthetic-owner")).contentType("application/json")
                .content("{\"requestId\":\"not-replayed\",\"text\":\"synthetic\"}")).andReturn().getResponse();
            assertEquals(409,response.getStatus());assertTrue(response.getContentAsString().contains("guest_session_renewed"));assertNotNull(response.getHeader("Set-Cookie"));
            assertEquals(10,f.ids.used(old));verifyNoInteractions(f.answer);f.noStorage();
        }
    }
    @Test void ownerQueryNeverFallsBackToNormalOwnerAndReturnsForbidden()throws Exception {
        try(var f=new Fixture()){
            var a=f.guest();
            assertEquals(403,f.web.perform(get("/demo/nova/state").cookie(f.cookie(a)).param("owner","synthetic-owner")).andReturn().getResponse().getStatus());
            f.noStorage();verifyNoInteractions(f.answer);
        }
    }
    @Test void tokenlessOwnerClaimsAreForbiddenBeforeBootstrapWithoutConsumingGuestCapacity()throws Exception {
        for(String owner:List.of("synthetic-owner","guest:client-claim",""))try(var f=new Fixture()){
            var requests=List.of(
                post("/demo/nova/question").contentType("application/json").content("{\"requestId\":\"not-replayed\",\"text\":\"synthetic\"}"),
                post("/demo/nova/settings").contentType("application/json").content("{\"settingsVersion\":0,\"answerLengthChars\":200}"),
                post("/demo/nova/rendered").contentType("application/json").content("{}"),
                delete("/demo/nova/session"),get("/demo/nova/session"),get("/demo/nova/state"),
                get("/demo/nova"),get("/demo/nova/config"));
            for(var request:requests){
                var response=f.web.perform(request.param("owner",owner)).andReturn().getResponse();
                assertEquals(403,response.getStatus());
                assertEquals("guest_forbidden",f.json.readTree(response.getContentAsString()).path("reasonCode").asText());
                assertNull(response.getHeader("Set-Cookie"));
            }
            for(int i=0;i<5;i++)assertTrue(f.ids.issue().owner().startsWith("guest:"));
            var full=assertThrows(org.springframework.web.server.ResponseStatusException.class,f.ids::issue);
            assertEquals(429,full.getStatusCode().value());
            f.noStorage();verifyNoInteractions(f.answer);verify(f.budgets,never()).validateGuestMoney(anyString());
        }
    }
    @Test void ownerClaimIsForbiddenAtCapacityBeforeCookieRecoveryAndExistingGuestsArePreserved()throws Exception {
        try(var f=new Fixture()){
            var guests=new ArrayList<GuestDemoIdentity.Session>();for(int i=0;i<5;i++)guests.add(f.guest());
            var response=f.web.perform(post("/demo/nova/question").param("owner","synthetic-owner")
                .contentType("application/json").content("{\"requestId\":\"not-replayed\",\"text\":\"synthetic\"}"))
                .andReturn().getResponse();
            assertEquals(403,response.getStatus());
            assertEquals("guest_forbidden",f.json.readTree(response.getContentAsString()).path("reasonCode").asText());
            assertNull(response.getHeader("Set-Cookie"));
            for(var guest:guests){assertSame(guest,f.ids.resolve(f.ids.signedToken(guest)));assertEquals(0,f.ids.used(guest));}
            f.noStorage();verifyNoInteractions(f.answer);verify(f.budgets,never()).validateGuestMoney(anyString());
        }
    }
    @Test void deletedCookieRecoversEmptySettingsAnswerAndQuotaWithFreshCsrf()throws Exception {
        try(var f=new Fixture()){
            var old=f.guest();f.post("/demo/nova/settings",old,"{\"settingsVersion\":0,\"answerLengthChars\":200}");f.ids.question(old,"old-question","synthetic");
            var response=f.web.perform(get("/demo/nova/state").cookie(new Cookie("ownerKey","synthetic-owner"))).andReturn().getResponse();
            assertEquals(200,response.getStatus());var fresh=f.json.readTree(response.getContentAsString());
            assertEquals(0,fresh.path("questionsUsed").asInt());assertEquals(0,fresh.path("settingsVersion").asLong());
            assertEquals(400,fresh.path("settings").path("answerLengthChars").asInt());assertTrue(fresh.path("focus").path("answerText").asText().isEmpty());
            assertFalse(fresh.path("csrf").asText().isBlank());assertNotEquals(old.csrf,fresh.path("csrf").asText());assertEquals(1,f.ids.used(old));
            assertEquals(200,f.focus.settings(old.owner(),old.assistId,1).settings().answerLengthChars());f.noStorage();verifyNoInteractions(f.answer);
        }
    }
    @Test void cookieRecoveryCannotEvictOrResetFiveLiveRegistrations()throws Exception {
        try(var f=new Fixture()){
            var guests=new ArrayList<GuestDemoIdentity.Session>();for(int i=0;i<5;i++)guests.add(f.guest());
            var result=f.web.perform(get("/demo/nova/state")).andReturn().getResponse();assertEquals(429,result.getStatus());assertTrue(result.getContentAsString().contains("guest_capacity"));
            for(var s:guests)assertSame(s,f.ids.resolve(f.ids.signedToken(s)));f.noStorage();verifyNoInteractions(f.answer);
        }
    }
    @Test void renderedReceiptCannotCrossGuestsAndDeleteReleasesOnlyItsOwnGuest()throws Exception {
        try(var f=new Fixture()){
            var a=f.guest();var b=f.guest();
            when(f.answer.answerResult(any(),any(),any(),any(),any(),any(),any(),any())).thenReturn(new NovaFocusAnswer.Result("synthetic answer",null));
            f.post("/demo/nova/question",a,"{\"requestId\":\"render-a\",\"text\":\"synthetic-a\"}");f.post("/demo/nova/question",b,"{\"requestId\":\"render-b\",\"text\":\"synthetic-b\"}");
            f.time.now+=1300;f.focus.maintain();
            for(int i=0;i<100&&(f.focus.view(a.owner(),a.assistId,1).answerText().isEmpty()||f.focus.view(b.owner(),b.assistId,1).answerText().isEmpty());i++)Thread.sleep(10);
            var v=f.focus.view(a.owner(),a.assistId,1);assertFalse(v.answerText().isEmpty());assertFalse(v.renderReceiptTicket().isBlank());
            String body=f.json.writeValueAsString(Map.of("serverInstanceId",v.serverInstanceId(),"activationId",v.activationId(),"turnId",v.turnId(),"answerVersion",v.answerVersion(),"renderReceiptTicket",Objects.toString(v.renderReceiptTicket(),""),"event","rendered"));
            assertEquals(409,f.post("/demo/nova/rendered",b,body).getResponse().getStatus());
            assertEquals(200,f.web.perform(delete("/demo/nova/session").cookie(f.cookie(a)).header(GuestDemoIdentity.CSRF_HEADER,a.csrf)).andReturn().getResponse().getStatus());
            assertNull(f.focus.view(a.owner(),a.assistId,1));assertNotNull(f.focus.view(b.owner(),b.assistId,1));assertSame(b,f.ids.resolve(f.ids.signedToken(b)));
            assertThrows(org.springframework.web.server.ResponseStatusException.class,()->f.ids.resolve(f.ids.signedToken(a)));f.noStorage();verify(f.answer,times(2)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        }
    }
}
