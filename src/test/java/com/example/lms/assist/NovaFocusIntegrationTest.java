package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import com.example.lms.web.ClientOwnerKeyResolver;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class NovaFocusIntegrationTest {
    @Test void audioEpochRolloverKeepsFocusButExplicitContextResetClosesIt(){
        var history=mock(NovaFocusHistoryService.class);var d=NovaFocusSettings.defaults();
        var enabled=new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation());
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(1,enabled));
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        try(var focus=new NovaFocusService(history,provider,new PublicChatAdmissionGuard());var sessions=new ConversateSessionService()){
            ReflectionTestUtils.setField(sessions,"novaFocus",focus);var first=sessions.startPublicDisplay(owner);
            focus.attach(owner,"live",first.assistId(),first.epoch());
            sessions.submit(owner,first.assistId(),first.epoch(),new ConversateQuestionPolicy.Utterance("a","a",0,true,"노바 first"),"phone_voice","r");
            sessions.audioMetrics(owner,first.assistId(),first.epoch(),new ConversateSessionService.AudioMetrics(0,0,1,0,0,"WAITING"));
            var next=sessions.nextSegment(owner,first.assistId(),first.epoch());
            focus.attach(owner,"live",next.assistId(),next.epoch());
            assertEquals("first",focus.view(owner,next.assistId(),next.epoch()).draftText());
            var reset=sessions.control(owner,next.assistId(),next.epoch(),"context_reset");
            assertEquals(next.epoch(),reset.epoch());assertEquals("RUNNING",reset.state());
            assertFalse(focus.active(next.assistId()));assertEquals("context_reset",reset.focus().reason());
        }
    }
    final String owner="a".repeat(64),client="a".repeat(32);
    @Test void previewReadKeepsFoldTargetWhileOrdinaryReadSelectsLens() throws Exception {
        var owners=mock(ClientOwnerKeyResolver.class);when(owners.ownerKey()).thenReturn("synthetic-preview-owner");
        var focus=mock(NovaFocusService.class);
        var http=new MockHttpServletRequest();http.setMethod("POST");http.setScheme("https");http.setServerName("example.test");http.setServerPort(443);
        http.addHeader("Origin","https://example.test");http.addHeader("X-Display-Client","1");
        try(var sessions=new ConversateSessionService()){
            var c=new DisplayConversateController(sessions,owners,new InterviewDemoPublicAddress());
            ReflectionTestUtils.setField(c,"phoneTestEnabled",true);ReflectionTestUtils.setField(c,"novaFocus",focus);
            var v=c.phoneTest(new DisplayConversateController.Connection(null,0,client,true,false),http).getBody();
            var auto=new DisplayConversateController.FocusCommand(v.assistId(),v.epoch(),client,"auto",null,null);
            var link=c.lensLink(new DisplayConversateController.Connection(v.assistId(),v.epoch(),client),http).getBody();
            var mapper=new com.fasterxml.jackson.databind.ObjectMapper().configure(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES,false);
            var preview=mapper.readValue("{\"token\":\""+link.token()+"\",\"preview\":true}",DisplayConversateController.LensRead.class);
            c.lensText(preview,http);c.focusOpen(auto,http);
            verify(focus).open(anyString(),eq(v.assistId()),eq(v.epoch()),eq("fold"));
            clearInvocations(focus);
            c.lensText(new DisplayConversateController.LensRead(link.token()),http);c.focusOpen(auto,http);
            verify(focus).open(anyString(),eq(v.assistId()),eq(v.epoch()),eq("lens"));
            assertEquals("LensRead[redacted]",preview.toString());
        }
    }
    @Test void testChannelPreviewDoesNotRegisterLensSubscriber(){
        var relay=new DisplayRelay(java.time.Clock.systemUTC());
        var channel="test-"+"c".repeat(32);
        var p=relay.activate(channel,owner,client,"synthetic-session");
        relay.poll(channel,"b".repeat(32),LensDisplayPrefs.defaults(1000),true);
        assertEquals(0,relay.debug(channel,p).get("subscribers"));
        relay.poll(channel,"b".repeat(32),LensDisplayPrefs.defaults(1000));
        assertEquals(1,relay.debug(channel,p).get("subscribers"));
    }
    @Test void hintsOffStillDeliversFocusAndDoesNotStopCapture(){
        var history=mock(NovaFocusHistoryService.class);
        var d=NovaFocusSettings.defaults();var enabled=new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation());
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(1,enabled));
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        var closed=new java.util.concurrent.atomic.AtomicInteger();
        try(var focus=new NovaFocusService(history,provider,new PublicChatAdmissionGuard());var sessions=new ConversateSessionService()){
            ReflectionTestUtils.setField(sessions,"novaFocus",focus);var s=sessions.startPublicDisplay(owner);
            focus.attach(owner,"live",s.assistId(),s.epoch());sessions.registerCapture(owner,s.assistId(),s.epoch(),closed::incrementAndGet);
            sessions.control(owner,s.assistId(),s.epoch(),"hints_off");
            var u=new ConversateQuestionPolicy.Utterance("a","a",0,true,"노바 원리를 설명해줘");
            var v=sessions.submit(owner,s.assistId(),s.epoch(),u,"phone_voice","r");
            assertEquals("LISTENING",v.focus().phase());assertEquals("원리를 설명해줘",v.focus().draftText());assertNull(v.caption());
            var stale=sessions.submit(owner,s.assistId(),s.epoch(),new ConversateQuestionPolicy.Utterance("a","a",0,false,"노바 오래된 중간 전사"),"phone_voice","r");
            assertNull(stale.caption());assertEquals(v.focus().draftText(),stale.focus().draftText());
            focus.close(owner,s.assistId(),s.epoch(),"user_closed");
            assertEquals("RUNNING",sessions.status(owner,s.assistId()).state());assertEquals(0,closed.get());assertFalse(sessions.hintsEnabled(owner,s.assistId()));
        }
    }
    @Test void onlyProducerCanChangeFocusAndLensReadDoesNotOpenIt(){
        var owners=mock(ClientOwnerKeyResolver.class);when(owners.ownerKey()).thenReturn("synthetic-owner");
        var focus=mock(NovaFocusService.class);
        var http=new MockHttpServletRequest();http.setMethod("POST");http.setScheme("https");http.setServerName("example.test");http.setServerPort(443);
        http.addHeader("Origin","https://example.test");http.addHeader("X-Display-Client","1");
        try(var sessions=new ConversateSessionService()){
            var c=new DisplayConversateController(sessions,owners,new InterviewDemoPublicAddress());ReflectionTestUtils.setField(c,"phoneTestEnabled",true);ReflectionTestUtils.setField(c,"novaFocus",focus);
            var v=c.phoneTest(new DisplayConversateController.Connection(null,0,client,true,false),http).getBody();
            assertTrue(v.focusProducer());
            var bad=new DisplayConversateController.FocusCommand(v.assistId(),v.epoch(),"b".repeat(32),"fold",null,null);
            assertEquals(403,assertThrows(ResponseStatusException.class,()->c.focusOpen(bad,http)).getStatusCode().value());
            assertEquals(403,assertThrows(ResponseStatusException.class,()->c.focusInputStatus(bad,http)).getStatusCode().value());
            var badMemory=new DisplayConversateController.FocusMemoryCommand(v.assistId(),v.epoch(),"b".repeat(32),null,"fixture",1,1);
            assertEquals(403,assertThrows(ResponseStatusException.class,()->c.focusMemorySave(badMemory,http)).getStatusCode().value());
            assertEquals(403,assertThrows(ResponseStatusException.class,()->c.focusMemoryDelete(badMemory,http)).getStatusCode().value());
            verify(focus,never()).memorySave(anyString(),anyString(),anyLong(),any());
            var good=new DisplayConversateController.FocusCommand(v.assistId(),v.epoch(),client,"fold",null,null);
            c.focusOpen(good,http);verify(focus).open(anyString(),eq(v.assistId()),eq(v.epoch()),eq("fold"));
            c.focusOpen(new DisplayConversateController.FocusCommand(v.assistId(),v.epoch(),client,"auto",null,null),http);
            verify(focus,times(2)).open(anyString(),eq(v.assistId()),eq(v.epoch()),eq("fold"));
            c.focusClose(good,http);assertEquals("RUNNING",sessions.status(org.apache.commons.codec.digest.DigestUtils.sha256Hex("public-display:synthetic-owner"),v.assistId()).state());
            clearInvocations(focus);
            var link=c.lensLink(new DisplayConversateController.Connection(v.assistId(),v.epoch(),client),http).getBody();
            c.lensText(new DisplayConversateController.LensRead(link.token()),http);
            verify(focus,never()).open(anyString(),anyString(),anyLong(),anyString());verify(focus,never()).attach(anyString(),anyString(),anyString(),anyLong());
        }
    }
    /** 안경 손짓 POST는 기존 렌즈 토큰 경로로 들어와 서비스 게이트 결과를 그대로 돌린다 — 설정 OFF 거절과 토큰 경계. */
    @Test void lensGestureRoutesPickThroughLensTokenAndKeepsRejectionContract() throws Exception {
        var owners=mock(ClientOwnerKeyResolver.class);when(owners.ownerKey()).thenReturn("synthetic-gesture-owner");
        var focus=mock(NovaFocusService.class);
        var http=new MockHttpServletRequest();http.setMethod("POST");http.setScheme("https");http.setServerName("example.test");http.setServerPort(443);
        http.addHeader("Origin","https://example.test");http.addHeader("X-Display-Client","1");
        try(var sessions=new ConversateSessionService()){
            var c=new DisplayConversateController(sessions,owners,new InterviewDemoPublicAddress());
            ReflectionTestUtils.setField(c,"phoneTestEnabled",true);ReflectionTestUtils.setField(c,"novaFocus",focus);
            var v=c.phoneTest(new DisplayConversateController.Connection(null,0,client,true,false),http).getBody();
            var link=c.lensLink(new DisplayConversateController.Connection(v.assistId(),v.epoch(),client),http).getBody();
            Map<String,Object> rejected=Map.of("accepted",false,"reason","gesture_trigger_disabled");
            when(focus.gesture(anyString(),eq(v.assistId()),eq(v.epoch()),eq("nova"))).thenReturn(rejected);
            var off=c.lensGesture(new DisplayConversateController.LensGesture(link.token(),"nova"),http);
            assertEquals(200,off.getStatusCode().value());assertEquals(rejected,off.getBody());
            verify(focus).gesture(anyString(),eq(v.assistId()),eq(v.epoch()),eq("nova"));
            Map<String,Object> on=Map.of("accepted",true,"pick","devin");
            when(focus.gesture(anyString(),eq(v.assistId()),eq(v.epoch()),eq("devin"))).thenReturn(on);
            assertEquals(on,c.lensGesture(new DisplayConversateController.LensGesture(link.token(),"devin"),http).getBody());
            assertEquals(404,assertThrows(ResponseStatusException.class,
                ()->c.lensGesture(new DisplayConversateController.LensGesture("b".repeat(64),"nova"),http)).getStatusCode().value());
        }
    }
    @Test void acceptedPhotoUsesControllerJsonBindingReplayAndReceiptFences() throws Exception {
        var owners=mock(ClientOwnerKeyResolver.class);
        when(owners.ownerKey()).thenReturn("synthetic-http-photo-owner");
        String boundOwner=org.apache.commons.codec.digest.DigestUtils.sha256Hex("public-display:synthetic-http-photo-owner");
        var now=new java.util.concurrent.atomic.AtomicLong(1000);
        var clock=new java.time.Clock(){
            public java.time.ZoneId getZone(){return java.time.ZoneOffset.UTC;}
            public java.time.Clock withZone(java.time.ZoneId zone){return this;}
            public java.time.Instant instant(){return java.time.Instant.ofEpochMilli(now.get());}
        };
        var history=mock(NovaFocusHistoryService.class);
        var defaults=NovaFocusSettings.defaults();
        var settings=new NovaFocusSettings(true,defaults.wakeWord(),defaults.utteranceQuietMs(),defaults.followupIdleMs(),
            defaults.wakeListenTimeoutMs(),defaults.presentation(),defaults.recallEnabled(),defaults.rememberFactsEnabled(),
            new NovaFocusSettings.Snapshot(true,"FOLD_REAR"));
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,settings));
        when(history.open(anyString(),anyString())).thenReturn(7L);
        when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString()))
            .thenReturn(new NovaFocusHistoryService.Accepted("synthetic-http-photo-turn",7L,"ACCEPTED",true));
        when(history.terminal(anyString(),anyString(),anyString(),eq("COMPLETED"),anyString())).thenReturn(true);
        var answer=mock(NovaFocusAnswer.class);
        when(answer.answerResult(any(),any(),any(),any(),any(),any(),any(),any()))
            .thenReturn(new NovaFocusAnswer.Result("SNAPSHOT_USABLE: 1 | ok\nsynthetic controller photo answer",null));
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(answer);
        try(var focus=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),clock);
            var sessions=new ConversateSessionService()){
            ReflectionTestUtils.setField(sessions,"novaFocus",focus);
            var controller=new DisplayConversateController(sessions,owners,new InterviewDemoPublicAddress(),clock);
            ReflectionTestUtils.setField(controller,"phoneTestEnabled",true);
            ReflectionTestUtils.setField(controller,"novaFocus",focus);
            var mapper=new com.fasterxml.jackson.databind.ObjectMapper().findAndRegisterModules();
            var mvc=org.springframework.test.web.servlet.setup.MockMvcBuilders.standaloneSetup(controller)
                .setMessageConverters(new org.springframework.http.converter.json.MappingJackson2HttpMessageConverter(mapper)).build();
            var start=mapper.readTree(photoHttp(mvc,mapper,"phone-test",Map.of("clientId",client,"activate",true),200).getResponse().getContentAsString());
            String assistId=start.path("assistId").asText();long epoch=start.path("epoch").asLong();
            assertFalse(assistId.isBlank());assertTrue(epoch>0);assertTrue(start.path("focusProducer").asBoolean());
            var connection=new java.util.LinkedHashMap<String,Object>(Map.of("assistId",assistId,"epoch",epoch,"clientId",client));
            var open=new java.util.LinkedHashMap<String,Object>(connection);open.put("renderTarget","fold");
            photoHttp(mvc,mapper,"focus/open",open,200);
            var input=new java.util.LinkedHashMap<String,Object>(connection);
            input.put("requestId","synthetic-http-photo-request");input.put("text","synthetic photo question");
            photoHttp(mvc,mapper,"focus/input",input,200);
            now.addAndGet(1200);focus.maintain();
            var polled=mapper.readTree(photoHttp(mvc,mapper,"poll",connection,200).getResponse().getContentAsString());
            var command=polled.path("focusControl");
            assertEquals("snapshot",command.path("kind").asText());
            assertFalse(command.path("requestId").asText().isBlank());assertFalse(command.path("captureId").asText().isBlank());
            var capture=new java.util.LinkedHashMap<String,Object>(connection);
            capture.put("clientId","b".repeat(32)); // Same binding permits a non-producer snapshot source.
            capture.put("requestId",command.path("requestId").asText());capture.put("captureId",command.path("captureId").asText());
            capture.put("source","phone");
            var claim=mapper.readTree(photoHttp(mvc,mapper,"focus/snapshot/claim",capture,200).getResponse().getContentAsString());
            assertTrue(claim.path("granted").asBoolean());
            var pixels=new java.awt.image.BufferedImage(32,32,java.awt.image.BufferedImage.TYPE_INT_RGB);
            for(int y=0;y<32;y++)for(int x=0;x<32;x++)pixels.setRGB(x,y,((x/4+y/4)%2==0)?0xffe0a0:0x203080);
            var encoded=new java.io.ByteArrayOutputStream();assertTrue(javax.imageio.ImageIO.write(pixels,"png",encoded));
            String image=java.util.Base64.getEncoder().encodeToString(encoded.toByteArray());
            capture.put("imageBase64",image);capture.put("imageMediaType","image/png");
            var accepted=mapper.readTree(photoHttp(mvc,mapper,"focus/snapshot/result",capture,200).getResponse().getContentAsString());
            assertTrue(accepted.path("accepted").asBoolean());
            var replay=mapper.readTree(photoHttp(mvc,mapper,"focus/snapshot/result",capture,200).getResponse().getContentAsString());
            assertTrue(replay.path("accepted").asBoolean());assertTrue(replay.path("duplicate").asBoolean());
            var stale=new java.util.LinkedHashMap<String,Object>(capture);stale.put("epoch",epoch+1);
            var rejected=photoHttp(mvc,mapper,"focus/snapshot/result",stale,409);
            assertEquals("focus_session_stale",((ResponseStatusException)rejected.getResolvedException()).getReason());
            assertEquals("focus_session_stale",mapper.readTree(rejected.getResponse().getContentAsString()).path("reason").asText());
            now.addAndGet(300);focus.maintain();
            long deadline=System.nanoTime()+java.util.concurrent.TimeUnit.SECONDS.toNanos(3);
            while(System.nanoTime()<deadline&&(!"ANSWER_READY".equals(focus.view(boundOwner,assistId,epoch).phase())
                ||Boolean.TRUE.equals(focus.diagnostics(boundOwner,assistId,epoch).get("busy"))))Thread.sleep(5);
            var finalView=mapper.readTree(photoHttp(mvc,mapper,"poll",connection,200).getResponse().getContentAsString()).path("focus");
            assertEquals("ANSWER_READY",finalView.path("phase").asText());
            assertEquals("synthetic controller photo answer",finalView.path("answerText").asText());
            var receipt=new java.util.LinkedHashMap<String,Object>();
            for(String key:java.util.List.of("serverInstanceId","activationId","turnId","renderReceiptTicket"))receipt.put(key,finalView.path(key).asText());
            receipt.put("answerVersion",finalView.path("answerVersion").asLong()+1);receipt.put("event","first_visible");
            var staleReceipt=photoHttp(mvc,mapper,"focus/rendered",receipt,409);
            assertEquals("focus_receipt_stale",((ResponseStatusException)staleReceipt.getResolvedException()).getReason());
            assertEquals("focus_receipt_stale",mapper.readTree(staleReceipt.getResponse().getContentAsString()).path("reason").asText());
            receipt.put("answerVersion",finalView.path("answerVersion").asLong());
            for(String event:java.util.List.of("first_visible","presentation_done")){
                receipt.put("event",event);
                assertTrue(mapper.readTree(photoHttp(mvc,mapper,"focus/rendered",receipt,200).getResponse().getContentAsString()).path("received").asBoolean());
            }
            verify(answer,times(1)).answerResult(any(),any(),eq(image),eq("image/png"),any(),any(),any(),any());
        }
    }
    /** 한 장의 가짜 사진이 claim→업로드→렌즈 모드별 가짜 답→receipt fence까지 같은 requestId/captureId/turnId로 이어지는지 오프라인으로 잇는다. */
    @Test void fakePhotoJoinsClaimAnswerAndReceiptIdentityAcrossAllLensModes() throws Exception {
        for(NovaFocusLensMode mode:java.util.List.of(NovaFocusLensMode.SCENE,NovaFocusLensMode.TEXT,NovaFocusLensMode.TRANSLATE,NovaFocusLensMode.OBJECT,NovaFocusLensMode.ASK))
            joinedPhotoChain(mode);
    }
    private void joinedPhotoChain(NovaFocusLensMode mode) throws Exception {
        var owners=mock(ClientOwnerKeyResolver.class);
        when(owners.ownerKey()).thenReturn("synthetic-joined-"+mode.name().toLowerCase()+"-owner");
        String boundOwner=org.apache.commons.codec.digest.DigestUtils.sha256Hex("public-display:synthetic-joined-"+mode.name().toLowerCase()+"-owner");
        var now=new java.util.concurrent.atomic.AtomicLong(1000);
        var clock=new java.time.Clock(){
            public java.time.ZoneId getZone(){return java.time.ZoneOffset.UTC;}
            public java.time.Clock withZone(java.time.ZoneId zone){return this;}
            public java.time.Instant instant(){return java.time.Instant.ofEpochMilli(now.get());}
        };
        var history=mock(NovaFocusHistoryService.class);
        var defaults=NovaFocusSettings.defaults();
        var settings=new NovaFocusSettings(true,defaults.wakeWord(),defaults.utteranceQuietMs(),defaults.followupIdleMs(),
            defaults.wakeListenTimeoutMs(),defaults.presentation(),defaults.recallEnabled(),defaults.rememberFactsEnabled(),
            new NovaFocusSettings.Snapshot(true,"FOLD_REAR",true,mode));
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,settings));
        when(history.open(anyString(),anyString())).thenReturn(7L);
        when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString()))
            .thenReturn(new NovaFocusHistoryService.Accepted("joined-turn-"+mode.name(),7L,"ACCEPTED",true));
        when(history.terminal(anyString(),anyString(),anyString(),eq("COMPLETED"),anyString())).thenReturn(true);
        var answer=mock(NovaFocusAnswer.class);
        when(answer.answerResult(any(),any(),any(),any(),any(),any(),any(),any()))
            .thenReturn(new NovaFocusAnswer.Result("SNAPSHOT_USABLE: 1 | ok\njoined "+mode.name()+" answer",null));
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(answer);
        try(var focus=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),clock);
            var sessions=new ConversateSessionService()){
            ReflectionTestUtils.setField(sessions,"novaFocus",focus);
            var controller=new DisplayConversateController(sessions,owners,new InterviewDemoPublicAddress(),clock);
            ReflectionTestUtils.setField(controller,"phoneTestEnabled",true);
            ReflectionTestUtils.setField(controller,"novaFocus",focus);
            var mapper=new com.fasterxml.jackson.databind.ObjectMapper().findAndRegisterModules();
            var mvc=org.springframework.test.web.servlet.setup.MockMvcBuilders.standaloneSetup(controller)
                .setMessageConverters(new org.springframework.http.converter.json.MappingJackson2HttpMessageConverter(mapper)).build();
            var start=mapper.readTree(photoHttp(mvc,mapper,"phone-test",Map.of("clientId",client,"activate",true),200).getResponse().getContentAsString());
            String assistId=start.path("assistId").asText();long epoch=start.path("epoch").asLong();
            var connection=new java.util.LinkedHashMap<String,Object>(Map.of("assistId",assistId,"epoch",epoch,"clientId",client));
            var open=new java.util.LinkedHashMap<String,Object>(connection);open.put("renderTarget","fold");
            photoHttp(mvc,mapper,"focus/open",open,200);
            var input=new java.util.LinkedHashMap<String,Object>(connection);
            input.put("requestId","joined-photo-request");input.put("text","joined photo question");
            photoHttp(mvc,mapper,"focus/input",input,200);
            now.addAndGet(1200);focus.maintain();
            var polled=mapper.readTree(photoHttp(mvc,mapper,"poll",connection,200).getResponse().getContentAsString());
            var command=polled.path("focusControl");
            assertEquals("snapshot",command.path("kind").asText());
            String commandRequestId=command.path("requestId").asText(),commandCaptureId=command.path("captureId").asText();
            assertFalse(commandRequestId.isBlank());assertFalse(commandCaptureId.isBlank());
            var capture=new java.util.LinkedHashMap<String,Object>(connection);
            capture.put("clientId","b".repeat(32)); // Same binding permits a non-producer snapshot source.
            capture.put("requestId",command.path("requestId").asText());capture.put("captureId",command.path("captureId").asText());
            capture.put("source","phone");
            var claim=mapper.readTree(photoHttp(mvc,mapper,"focus/snapshot/claim",capture,200).getResponse().getContentAsString());
            assertTrue(claim.path("granted").asBoolean());
            var pixels=new java.awt.image.BufferedImage(24,24,java.awt.image.BufferedImage.TYPE_INT_RGB);
            for(int y=0;y<24;y++)for(int x=0;x<24;x++)pixels.setRGB(x,y,((x/3+y/3)%2==0)?0x00ff88:0x402010);
            var encoded=new java.io.ByteArrayOutputStream();assertTrue(javax.imageio.ImageIO.write(pixels,"png",encoded));
            String image=java.util.Base64.getEncoder().encodeToString(encoded.toByteArray());
            capture.put("imageBase64",image);capture.put("imageMediaType","image/png");
            var accepted=mapper.readTree(photoHttp(mvc,mapper,"focus/snapshot/result",capture,200).getResponse().getContentAsString());
            assertTrue(accepted.path("accepted").asBoolean());
            now.addAndGet(300);focus.maintain();
            long deadline=System.nanoTime()+java.util.concurrent.TimeUnit.SECONDS.toNanos(3);
            while(System.nanoTime()<deadline&&(!"ANSWER_READY".equals(focus.view(boundOwner,assistId,epoch).phase())
                ||Boolean.TRUE.equals(focus.diagnostics(boundOwner,assistId,epoch).get("busy"))))Thread.sleep(5);
            var finalView=mapper.readTree(photoHttp(mvc,mapper,"poll",connection,200).getResponse().getContentAsString()).path("focus");
            assertEquals("ANSWER_READY",finalView.path("phase").asText());
            assertEquals("joined-turn-"+mode.name(),finalView.path("turnId").asText());
            assertEquals("joined "+mode.name()+" answer",finalView.path("answerText").asText());
            var receipt=new java.util.LinkedHashMap<String,Object>();
            for(String key:java.util.List.of("serverInstanceId","activationId","turnId","renderReceiptTicket"))receipt.put(key,finalView.path(key).asText());
            receipt.put("answerVersion",finalView.path("answerVersion").asLong());
            for(String event:java.util.List.of("first_visible","presentation_done")){
                receipt.put("event",event);
                assertTrue(mapper.readTree(photoHttp(mvc,mapper,"focus/rendered",receipt,200).getResponse().getContentAsString()).path("received").asBoolean());
            }
            verify(history).accept(anyString(),anyString(),anyString(),eq(commandRequestId),eq("joined photo question"));
            var questions=org.mockito.ArgumentCaptor.forClass(String.class);
            verify(answer,times(1)).answerResult(any(),questions.capture(),eq(image),eq("image/png"),any(),any(),any(),any());
            assertTrue(questions.getValue().contains(mode.question(null,"i",true)),mode.name());
            assertTrue(questions.getValue().contains("joined photo question"),mode.name());
        }
    }
    private static org.springframework.test.web.servlet.MvcResult photoHttp(org.springframework.test.web.servlet.MockMvc mvc,
        com.fasterxml.jackson.databind.ObjectMapper mapper,String route,Object body,int status) throws Exception {
        var request=org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post("/api/assist/display/"+route)
            .contentType(org.springframework.http.MediaType.APPLICATION_JSON).content(mapper.writeValueAsBytes(body))
            .header("Origin","https://example.test").header("X-Display-Client","1")
            .with(http->{http.setScheme("https");http.setServerName("example.test");http.setServerPort(443);return http;});
        return mvc.perform(request).andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.status().is(status)).andReturn();
    }
}
