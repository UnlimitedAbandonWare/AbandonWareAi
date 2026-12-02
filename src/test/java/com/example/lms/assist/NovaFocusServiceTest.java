package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class NovaFocusServiceTest {
    @Test void sameOwnerSleepResumePreservesPairAndFencesOldEpochReceiptAndForeignOwner() throws Exception {
        try(var f=new EpochFixture()){
            doReturn(new NovaFocusAnswer.Result("answer",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"question");f.awaitAnswer(1);var old=f.service.view(f.owner,"assist",1);
            f.service.suspend(f.owner,"assist",2,"output_lost");f.time.now+=30000;f.service.maintain();
            assertNull(f.service.view(f.owner,"assist",1));assertNull(f.service.view("foreign","assist",2));
            assertFalse(f.service.audio(f.owner,"assist",1,new ConversateQuestionPolicy.Utterance("late","late",0,true,"late")));
            assertFalse(f.service.rendered(new NovaFocusService.Receipt(old.serverInstanceId(),old.activationId(),old.turnId(),old.answerVersion(),old.renderReceiptTicket(),"first_visible")));
            f.service.attach(f.owner,"live","replacement",1);var resumed=f.service.view(f.owner,"replacement",1);
            assertTrue(resumed.active());assertEquals(old.activationId(),resumed.activationId());assertEquals("answer",resumed.answerText());
            assertNotEquals(old.renderReceiptTicket(),resumed.renderReceiptTicket());assertNull(f.service.view(f.owner,"assist",2));
            assertTrue(f.service.rendered(new NovaFocusService.Receipt(resumed.serverInstanceId(),resumed.activationId(),resumed.turnId(),resumed.answerVersion(),resumed.renderReceiptTicket(),"first_visible")));
            f.service.close(f.owner,"replacement",1,"user_closed");f.service.attach(f.owner,"live","replacement",2);assertFalse(f.service.view(f.owner,"replacement",2).active());
        }
    }
    @Test void sleepCancellationKeepsBusyFenceUntilWorkerExitsAndLateResultCannotReplacePair() throws Exception {
        try(var f=new EpochFixture()){
            doReturn(new NovaFocusAnswer.Result("kept",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"first");f.awaitAnswer(1);f.presented(1);
            var started=new CountDownLatch(1);var release=new CountDownLatch(1);
            doAnswer(call->{started.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));return new NovaFocusAnswer.Result("stale",null);})
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask(1,"second");assertTrue(started.await(3,TimeUnit.SECONDS));f.service.suspend(f.owner,"assist",2,"producer_reclaimed");
                verify(f.answer).cancel(7L);f.service.attach(f.owner,"live","assist",2);
                f.service.input(f.owner,"assist",2,"third","third");f.time.now+=1200;f.service.maintain();
                assertEquals(true,f.service.diagnostics(f.owner,"assist",2).get("busy"));assertEquals("kept",f.service.view(f.owner,"assist",2).answerText());
                verify(f.answer,times(2)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            }finally{release.countDown();}
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",2).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
            assertEquals(false,f.service.diagnostics(f.owner,"assist",2).get("busy"));assertEquals("kept",f.service.view(f.owner,"assist",2).answerText());
            doReturn(new NovaFocusAnswer.Result("next",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.presented(2);f.service.maintain();f.awaitAnswer(2);assertEquals("next",f.service.view(f.owner,"assist",2).answerText());
        }
    }
    @Test void voiceExitImmediatelyCancelsInFlightAdapterAndLateResultCannotReopen() throws Exception {
        try(var f=new EpochFixture()){
            var started=new CountDownLatch(1);var release=new CountDownLatch(1);
            doAnswer(call->{started.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));return new NovaFocusAnswer.Result("late",null);})
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{f.ask(1,"question");assertTrue(started.await(3,TimeUnit.SECONDS));
                f.service.audio(f.owner,"assist",1,new ConversateQuestionPolicy.Utterance("exit","exit",0,true,"클린"));
                verify(f.answer).cancel(7L);assertFalse(f.service.view(f.owner,"assist",1).active());assertEquals("voice_exit",f.service.view(f.owner,"assist",1).reason());
            }finally{release.countDown();}
            f.time.now+=10000;f.service.maintain();assertFalse(f.service.view(f.owner,"assist",1).active());
        }
    }
    private static java.util.List<java.util.Map<String,Object>> observe(NovaFocusService service,
            com.example.lms.debug.DebugEventStore sink) {
        var rows=new java.util.concurrent.CopyOnWriteArrayList<java.util.Map<String,Object>>();
        doAnswer(call->{rows.add(new java.util.LinkedHashMap<>(call.getArgument(5)));return null;})
            .when(sink).emit(any(),any(),anyString(),anyString(),anyString(),anyMap(),isNull());
        if(org.springframework.util.ReflectionUtils.findField(NovaFocusService.class,"debugEvents")!=null)
            org.springframework.test.util.ReflectionTestUtils.setField(service,"debugEvents",sink);
        return rows;
    }
    @Test void focusBoundariesJoinOneRequestWithoutTextOrDuplicateReceipts() throws Exception {
        try(var f=new EpochFixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            doReturn(new NovaFocusAnswer.Result("private-answer-fixture",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"private-question-fixture");f.awaitAnswer(1);
            var v=f.service.view(f.owner,"assist",1);
            f.presented(1);
            for(String stage:List.of("first_visible","presentation_done"))
                assertTrue(f.service.rendered(new NovaFocusService.Receipt(v.serverInstanceId(),v.activationId(),
                    v.turnId(),v.answerVersion(),v.renderReceiptTicket(),stage)));
            assertFalse(f.service.rendered(new NovaFocusService.Receipt(v.serverInstanceId(),v.activationId(),
                v.turnId(),v.answerVersion()+1,v.renderReceiptTicket(),"first_visible")));
            awaitRows(rows,"focus_presentation_done");
            assertEquals(List.of("focus_question_confirmed","focus_generation_started","focus_model_attempt","focus_terminal",
                "focus_first_visible","focus_presentation_done"),rows.stream().map(r->r.get("stage")).toList());
            for(String key:List.of("ownerHash","sessionHash","activationHash","requestHash","serverInstanceHash")){
                assertEquals(1,rows.stream().map(r->r.get(key)).distinct().count(),key);
                assertTrue(((String)rows.get(0).get(key)).matches("hash:[0-9a-f]{12}"),key);
            }
            assertEquals(1L,rows.get(2).get("epoch"));
            assertNotNull(rows.get(2).get("latencyMs"));
            assertNull(rows.get(0).get("deviceHash"));
            assertNull(rows.get(0).get("connectionGeneration"));
            assertEquals("dom_callback_only",rows.get(4).get("evidenceBoundary"));
            assertEquals(false,rows.get(4).get("hardwareRenderedObserved"));
            String packet=rows.toString();
            for(String value:List.of("private-question-fixture","private-answer-fixture",v.renderReceiptTicket(),f.owner))
                assertFalse(packet.contains(value));
        }
    }
    @Test void acceptedPhotoTerminalCarriesFinalAuditAlongTheSameRequestLineage() throws Exception {
        try(var f=new EpochFixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            var d=NovaFocusSettings.defaults();
            var settings=new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),
                d.presentation(),d.recallEnabled(),d.rememberFactsEnabled(),new NovaFocusSettings.Snapshot(true,"FOLD_REAR"));
            when(f.history.settings(anyString(),anyString(),anyLong(),any())).thenReturn(new NovaFocusHistoryService.Settings(1,settings));
            assertEquals(1,f.service.configure(f.owner,"assist",1,0,settings).settingsVersion());
            var pixels=new java.awt.image.BufferedImage(32,32,java.awt.image.BufferedImage.TYPE_INT_RGB);
            for(int y=0;y<32;y++)for(int x=0;x<32;x++)pixels.setRGB(x,y,((x/4+y/4)%2==0)?0xffe0a0:0x203080);
            var encoded=new java.io.ByteArrayOutputStream();assertTrue(javax.imageio.ImageIO.write(pixels,"png",encoded));
            String image=Base64.getEncoder().encodeToString(encoded.toByteArray());
            doReturn(new NovaFocusAnswer.Result("SNAPSHOT_USABLE: 1 | ok\nprivate-photo-answer",null))
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"private-photo-question");
            var command=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(command);
            assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,command.requestId(),command.captureId(),"phone").get("granted"));
            assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,command.requestId(),command.captureId(),image,"image/png",null,"phone").get("accepted"));
            f.time.now+=300;f.service.maintain();f.awaitAnswer(1);
            var view=f.service.view(f.owner,"assist",1);assertEquals("private-photo-answer",view.answerText());
            f.presented(1);
            for(String stage:List.of("first_visible","presentation_done"))
                assertTrue(f.service.rendered(new NovaFocusService.Receipt(view.serverInstanceId(),view.activationId(),view.turnId(),view.answerVersion(),view.renderReceiptTicket(),stage)));
            ((ExecutorService)org.springframework.test.util.ReflectionTestUtils.getField(f.service,"diagnosticWriter")).submit(()->{}).get(2,TimeUnit.SECONDS);
            var stages=List.of("focus_snapshot_accepted","focus_generation_started","focus_model_attempt","focus_terminal","focus_first_visible","focus_presentation_done");
            var joined=rows.stream().filter(row->stages.contains(row.get("stage"))).toList();
            for(String stage:stages)assertEquals(1,joined.stream().filter(row->stage.equals(row.get("stage"))).count(),stage);
            for(String key:List.of("ownerHash","sessionHash","serverInstanceHash","requestHash","epoch"))
                assertEquals(1,joined.stream().map(row->row.get(key)).distinct().count(),key);
            assertTrue(((String)joined.stream().filter(row->"focus_snapshot_accepted".equals(row.get("stage"))).findFirst().orElseThrow().get("captureHash")).matches("hash:[0-9a-f]{12}"));
            var terminal=joined.stream().filter(row->"focus_terminal".equals(row.get("stage"))).findFirst().orElseThrow();
            assertEquals("success",terminal.get("outcome"));
            var terminalModel=(Map<?,?>)terminal.get("answerModel");
            var sessionModel=(Map<?,?>)f.service.diagnostics(f.owner,"assist",1).get("answerModel");
            assertEquals(List.of("phone"),sessionModel.get("focus.snapshot.imagesUsed"));
            assertEquals(List.of("phone"),sessionModel.get("focus.snapshot.sourcesSubmitted"));
            assertEquals("parsed",sessionModel.get("focus.snapshot.verdict"));
            for(String key:List.of("focus.snapshot.imagesUsed","focus.snapshot.sourcesSubmitted","focus.snapshot.verdict"))assertEquals(sessionModel.get(key),terminalModel.get(key),key);
            assertNull(terminalModel.get("focus.request.attemptCount"),"fake adapter cannot prove HTTP/provider count");
            for(var row:joined){
                if("focus_snapshot_accepted".equals(row.get("stage")))assertNull(row.get("hardwareRenderedObserved"));
                else assertEquals(false,row.get("hardwareRenderedObserved"),String.valueOf(row.get("stage")));
            }
            for(String raw:List.of(image,"private-photo-question","private-photo-answer",view.renderReceiptTicket(),f.owner))assertFalse(joined.toString().contains(raw));
            verify(f.answer,times(1)).answerResult(any(),any(),eq(image),eq("image/png"),any(),any(),any(),any());
        }
    }

    // Opt-in real browser binding: absent port means NOT_RUN, never a fake browser pass.
    @org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable(named="AWX_CAMERA_BROWSER_PORT",matches="1819[0-9]")
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(booleans={false,true})
    @org.junit.jupiter.api.Timeout(60)
    void acceptedPhotoReachesRealBrowserAndSameServiceReceipt(boolean corruptReceiptVersion) throws Exception {
        int port=Integer.parseInt(System.getenv("AWX_CAMERA_BROWSER_PORT"));
        var root=java.nio.file.Path.of("").toAbsolutePath().normalize();
        var artifacts=java.nio.file.Path.of(Objects.requireNonNull(System.getenv("AWX_CAMERA_BROWSER_OUTPUT"))).toAbsolutePath().normalize();
        assertTrue(artifacts.startsWith(root.resolve("data/agent-handoff/codex-autonomy")),"browser artifacts must remain task-scoped");
        java.nio.file.Files.createDirectories(artifacts);
        String mode=corruptReceiptVersion?"stale":"accepted";
        var requests=new java.util.concurrent.atomic.AtomicInteger();
        var accepted=new java.util.concurrent.CopyOnWriteArrayList<String>();
        var statuses=new java.util.concurrent.CopyOnWriteArrayList<Integer>();
        var server=com.sun.net.httpserver.HttpServer.create();
        var workers=Executors.newCachedThreadPool();server.setExecutor(workers);
        Process browser=null;
        java.nio.file.Files.write(artifacts.resolve(mode+"-bridge-progress.json"),NovaFocusModelSelectionTest.JSON.writeValueAsBytes(Map.of("requests",0,"accepted",List.of())));
        try(var f=new EpochFixture(typedAdapter(),"lens")){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            var d=NovaFocusSettings.defaults();
            var settings=new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),
                d.presentation(),d.recallEnabled(),d.rememberFactsEnabled(),new NovaFocusSettings.Snapshot(true,"FOLD_REAR"));
            when(f.history.settings(anyString(),anyString(),anyLong(),any())).thenReturn(new NovaFocusHistoryService.Settings(1,settings));
            f.service.configure(f.owner,"assist",1,0,settings);
            var pixels=new java.awt.image.BufferedImage(32,32,java.awt.image.BufferedImage.TYPE_INT_RGB);
            for(int y=0;y<32;y++)for(int x=0;x<32;x++)pixels.setRGB(x,y,((x/4+y/4)%2==0)?0xffe0a0:0x203080);
            var encoded=new java.io.ByteArrayOutputStream();assertTrue(javax.imageio.ImageIO.write(pixels,"png",encoded));
            String image=Base64.getEncoder().encodeToString(encoded.toByteArray());
            doReturn(new NovaFocusAnswer.Result("SNAPSHOT_USABLE: 1 | ok\nsynthetic photo answer",null))
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"synthetic-photo-question");
            var command=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(command);
            assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,command.requestId(),command.captureId(),"phone").get("granted"));
            assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,command.requestId(),command.captureId(),image,"image/png",null,"phone").get("accepted"));
            f.time.now+=300;f.service.maintain();f.awaitAnswer(1);
            var view=f.service.view(f.owner,"assist",1);assertEquals("synthetic photo answer",view.answerText());
            assertEquals("lens",view.renderTarget());assertNotNull(view.forTarget("lens").renderReceiptTicket(),"real browser must receive receipt authority");
            // Mirror the controller's existing immutable lens projection; keep all receipt identity fields.
            server.createContext("/api/assist/display/lens/text",exchange->{
                try{byte[] body=NovaFocusModelSelectionTest.JSON.writeValueAsBytes(new DisplayConversateController.LensText("","",null,0,0,null,f.service.view(f.owner,"assist",1).forTarget("lens")));
                    exchange.getResponseHeaders().set("Content-Type","application/json");exchange.getResponseHeaders().set("Cache-Control","no-store");
                    exchange.sendResponseHeaders(200,body.length);exchange.getResponseBody().write(body);
                }finally{exchange.close();}
            });
            server.createContext("/api/assist/display/focus/rendered",exchange->{
                try{
                    byte[] raw=exchange.getRequestBody().readNBytes(8193);
                    boolean ok=false;String event="invalid";
                    if("POST".equals(exchange.getRequestMethod())&&raw.length<=8192){
                        var receipt=NovaFocusModelSelectionTest.JSON.readValue(raw,NovaFocusService.Receipt.class);
                        event=receipt.event();ok=f.service.rendered(receipt);
                    }
                    requests.incrementAndGet();int status=ok?200:409;statuses.add(status);if(ok)accepted.add(event);
                    byte[] body=NovaFocusModelSelectionTest.JSON.writeValueAsBytes(ok?Map.of("received",true):Map.of("error","focus_receipt_stale"));
                    exchange.getResponseHeaders().set("Content-Type","application/json");exchange.getResponseHeaders().set("Cache-Control","no-store");
                    exchange.getResponseHeaders().set("X-Test-Receipt-Accepted",Boolean.toString(ok));exchange.getResponseHeaders().set("X-Test-Reason-Code",ok?"none":"focus_receipt_stale");
                    exchange.sendResponseHeaders(status,body.length);exchange.getResponseBody().write(body);
                    java.nio.file.Files.write(artifacts.resolve(mode+"-bridge-progress.json"),NovaFocusModelSelectionTest.JSON.writeValueAsBytes(Map.of("requests",requests.get(),"accepted",accepted,"httpStatuses",statuses)));
                }finally{exchange.close();}
            });
            String html="""
                <!doctype html><meta charset="utf-8"><title>Synthetic Focus fixture</title>
                <style>body{margin:0;background:#111;color:white}.stage{width:800px;height:580px;padding:24px;box-sizing:border-box}
                #nova-answer{width:740px;height:260px;font:26px/32.5px sans-serif;overflow:hidden}[hidden]{display:none!important}</style>
                <main class="stage"><div id="transcript"></div><div id="hint"></div><div id="status"></div>
                <section id="nova-focus" hidden><div id="nova-status"></div><div id="nova-draft"></div><div id="nova-question"></div><div id="nova-answer"></div></section></main>
                <script src="/assets/display/display-focus-flow.js"></script><script src="/assets/display/display-focus.js"></script><script src="/assets/display/meta/receiver.js"></script>
                """;
            var scripts=Set.of("/assets/display/display-focus-flow.js","/assets/display/display-focus.js","/assets/display/meta/receiver.js");
            server.createContext("/",exchange->{
                try{
                    String path=exchange.getRequestURI().getPath();byte[] body;String type;
                    if("/".equals(path)){body=html.getBytes(java.nio.charset.StandardCharsets.UTF_8);type="text/html; charset=utf-8";}
                    else if(scripts.contains(path)){body=java.nio.file.Files.readAllBytes(root.resolve("main/resources/static"+path));type="text/javascript; charset=utf-8";}
                    else{exchange.sendResponseHeaders(404,-1);return;}
                    exchange.getResponseHeaders().set("Content-Type",type);exchange.getResponseHeaders().set("Cache-Control","no-store");
                    exchange.sendResponseHeaders(200,body.length);exchange.getResponseBody().write(body);
                }finally{exchange.close();}
            });
            server.bind(new java.net.InetSocketAddress("127.0.0.1",port),0);server.start();
            var builder=new ProcessBuilder("node",root.resolve("src/test/js/camera-focus-browser.cjs").toString(),Integer.toString(port),artifacts.toString(),mode)
                .directory(root.toFile()).redirectOutput(artifacts.resolve(mode+"-driver.log").toFile()).redirectError(ProcessBuilder.Redirect.DISCARD);
            builder.environment().keySet().removeIf(k->!Set.of("PATH","PATHEXT","SYSTEMROOT","WINDIR","TEMP","TMP","USERPROFILE","LOCALAPPDATA","NODE_PATH","PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMW6432","SYSTEMDRIVE","COMSPEC","HOMEDRIVE").contains(k.toUpperCase(Locale.ROOT)));
            browser=builder.start();assertTrue(browser.waitFor(40,TimeUnit.SECONDS),"owned browser driver deadline");
            assertEquals(0,browser.exitValue(),"real browser proof failed; inspect sanitized driver result");
            ((ExecutorService)org.springframework.test.util.ReflectionTestUtils.getField(f.service,"diagnosticWriter")).submit(()->{}).get(2,TimeUnit.SECONDS);
            assertTrue(requests.get()>0,"no actual receipt reached server");
            if(corruptReceiptVersion){assertTrue(accepted.isEmpty());assertTrue(statuses.stream().allMatch(status->status==409));}
            else{assertEquals(List.of("first_visible","presentation_done"),accepted);assertEquals(List.of(200,200),statuses);}
            var stages=List.of("focus_snapshot_accepted","focus_generation_started","focus_model_attempt","focus_terminal","focus_first_visible","focus_presentation_done");
            var joined=rows.stream().filter(row->stages.contains(row.get("stage"))).toList();
            for(String stage:stages)assertEquals(corruptReceiptVersion&&Set.of("focus_first_visible","focus_presentation_done").contains(stage)?0:1,joined.stream().filter(row->stage.equals(row.get("stage"))).count(),stage);
            for(String key:List.of("ownerHash","sessionHash","serverInstanceHash","requestHash","epoch"))assertEquals(1,joined.stream().map(row->row.get(key)).distinct().count(),key);
            for(String raw:List.of(image,view.renderReceiptTicket(),f.owner,"synthetic-photo-question","synthetic photo answer"))assertFalse(joined.toString().contains(raw));
            var snapshot=joined.stream().filter(row->"focus_snapshot_accepted".equals(row.get("stage"))).findFirst().orElseThrow();
            var evidence=new LinkedHashMap<String,Object>();evidence.put("mode",mode);evidence.put("requestHash",snapshot.get("requestHash"));evidence.put("captureHash",snapshot.get("captureHash"));
            evidence.put("epoch",snapshot.get("epoch"));evidence.put("stages",joined.stream().map(row->row.get("stage")).toList());evidence.put("receiptHttpStatuses",statuses);
            evidence.put("receiptEventsAccepted",accepted);evidence.put("evidenceBoundary","real_edge_dom_same_service_synthetic_binding");evidence.put("hardwareRenderedObserved",false);evidence.put("providerWireObserved",false);
            java.nio.file.Files.write(artifacts.resolve(mode+"-service.json"),NovaFocusModelSelectionTest.JSON.writerWithDefaultPrettyPrinter().writeValueAsBytes(evidence));
            verify(f.answer,times(1)).answerResult(any(),any(),eq(image),eq("image/png"),any(),any(),any(),any());
        }finally{
            if(browser!=null&&browser.isAlive()){browser.descendants().forEach(ProcessHandle::destroy);browser.destroyForcibly();browser.waitFor(2,TimeUnit.SECONDS);}
            server.stop(0);workers.shutdownNow();assertTrue(workers.awaitTermination(3,TimeUnit.SECONDS));
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(booleans={false,true})
    @org.junit.jupiter.api.Timeout(15)
    void photoRetryReminderContinuationHasSeparateSyntheticHttpBoundAndExactCancel(boolean cancelAtSeventh) throws Exception {
        var adapterCalls=new java.util.concurrent.atomic.AtomicInteger();
        var modelCalls=new java.util.concurrent.atomic.AtomicInteger();
        var receivedHttp=new java.util.concurrent.atomic.AtomicInteger();
        var cancellationEvents=new java.util.concurrent.atomic.AtomicInteger();
        var seventhReceived=new CountDownLatch(1);var releaseSeventh=new CountDownLatch(1);var seventhExited=new CountDownLatch(1);
        var registry=spy(new com.example.lms.service.chat.ChatRunRegistry());
        org.springframework.test.util.ReflectionTestUtils.setField(registry,"replayCapacity",16);
        org.springframework.test.util.ReflectionTestUtils.setField(registry,"ttlSeconds",300);
        var admitted=new java.util.concurrent.atomic.AtomicReference<com.example.lms.service.chat.ChatRunExecutionContext>();
        var chat=mock(com.example.lms.service.ChatService.class);
        var adapter=spy(new NovaFocusAnswerService(chat,mock(com.example.lms.api.PublicRequestBudgetGuard.class),registry));
        var server=com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress("127.0.0.1",0),0);
        var serverWorkers=Executors.newCachedThreadPool();server.setExecutor(serverWorkers);
        server.createContext("/synthetic",exchange->{
            int call=receivedHttp.incrementAndGet();
            try{
                if(cancelAtSeventh&&call==7){seventhReceived.countDown();releaseSeventh.await();}
                byte[] body=Integer.toString(call).getBytes(java.nio.charset.StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(call==2||call==6?503:200,body.length);exchange.getResponseBody().write(body);
            }catch(InterruptedException stopped){Thread.currentThread().interrupt();}
             catch(java.io.IOException closed){if(!(cancelAtSeventh&&call==7))throw new RuntimeException("synthetic fixture transport failed",closed);}
            finally{exchange.close();}
        });
        server.start();
        var client=java.net.http.HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
        var uri=java.net.URI.create("http://127.0.0.1:"+server.getAddress().getPort()+"/synthetic");
        org.springframework.test.util.ReflectionTestUtils.invokeMethod(com.example.lms.llm.TimedChatModelCaller.class,"resetSharedExecutorForTest",1,1);
        try(var f=new EpochFixture(adapter)){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            var d=NovaFocusSettings.defaults();
            var settings=new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),
                d.presentation(),d.recallEnabled(),d.rememberFactsEnabled(),new NovaFocusSettings.Snapshot(true,"FOLD_REAR"));
            var settingsTree=(com.fasterxml.jackson.databind.node.ObjectNode)NovaFocusModelSelectionTest.JSON.valueToTree(settings);
            settingsTree.set("answerSelection",NovaFocusModelSelectionTest.JSON.readTree("{\"mode\":\"FIXED\",\"modelId\":\"gpt-5.6-sol\"}"));
            settings=NovaFocusModelSelectionTest.JSON.treeToValue(settingsTree,NovaFocusSettings.class);assertNull(settings.answerSelection().routing());
            when(f.history.settings(anyString(),anyString(),anyLong(),any())).thenReturn(new NovaFocusHistoryService.Settings(1,settings));
            assertEquals(1,f.service.configure(f.owner,"assist",1,0,settings).settingsVersion());
            var pixels=new java.awt.image.BufferedImage(32,32,java.awt.image.BufferedImage.TYPE_INT_RGB);
            for(int y=0;y<32;y++)for(int x=0;x<32;x++)pixels.setRGB(x,y,((x/4+y/4)%2==0)?0xffe0a0:0x203080);
            var encoded=new java.io.ByteArrayOutputStream();assertTrue(javax.imageio.ImageIO.write(pixels,"png",encoded));
            String image=Base64.getEncoder().encodeToString(encoded.toByteArray());
            dev.langchain4j.model.chat.ChatModel model=new dev.langchain4j.model.chat.ChatModel(){
                @Override public dev.langchain4j.model.chat.response.ChatResponse doChat(dev.langchain4j.model.chat.request.ChatRequest request){
                    int entry=modelCalls.incrementAndGet();
                    try{
                        var response=client.send(java.net.http.HttpRequest.newBuilder(uri).timeout(Duration.ofSeconds(5))
                            .POST(java.net.http.HttpRequest.BodyPublishers.noBody()).build(),java.net.http.HttpResponse.BodyHandlers.ofString());
                        int received=Integer.parseInt(response.body());assertEquals(entry,received);
                        if(response.statusCode()==503)throw new com.example.lms.llm.ModelSelectionException("backend_unavailable");
                        String text=(received%2==1)?"synthetic prefix\n":received==8?"SNAPSHOT_USABLE: 1 | ok\nsynthetic final":"synthetic unmarked";
                        return dev.langchain4j.model.chat.response.ChatResponse.builder().aiMessage(dev.langchain4j.data.message.AiMessage.from(text))
                            .finishReason(received%2==1?dev.langchain4j.model.output.FinishReason.LENGTH:dev.langchain4j.model.output.FinishReason.STOP).build();
                    }catch(InterruptedException stopped){Thread.currentThread().interrupt();throw new CancellationException("synthetic transport cancelled");}
                     catch(java.io.IOException failed){throw new AssertionError("synthetic transport failed",failed);}
                    finally{if(entry==7)seventhExited.countDown();}
                }
            };
            doAnswer(call->{adapterCalls.incrementAndGet();assertEquals(image,call.getArgument(2));return call.callRealMethod();})
                .when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            when(chat.continueChat(any(),isNull(),any())).thenAnswer(call->{
                com.example.lms.dto.ChatRequestDto dto=call.getArgument(0);
                var run=com.example.lms.service.chat.ChatRunExecutionContext.current();assertNotNull(run);admitted.set(run);
                run.observeCancellation("synthetic-composition",at->cancellationEvents.incrementAndGet());
                assertEquals(image,dto.getImageBase64());
                // This OpenAI-shaped test id selects the existing continuation branch; no provider is contacted.
                var response=com.example.lms.llm.TimedChatModelCaller.chatResponse(model,
                    List.of(dev.langchain4j.data.message.UserMessage.from(dev.langchain4j.data.message.TextContent.from(dto.getMessage()),
                        dev.langchain4j.data.message.ImageContent.from(dto.getImageBase64(),dto.getImageMediaType()))),
                    Duration.ofSeconds(5),"chat_draft","gpt-5.6-sol",null,null);
                return com.example.lms.service.ChatResult.of(response.aiMessage().text(),"gpt-5.6-sol",false);
            });
            f.ask(1,"synthetic-photo-question");var command=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(command);
            assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,command.requestId(),command.captureId(),"phone").get("granted"));
            assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,command.requestId(),command.captureId(),image,"image/png",null,"phone").get("accepted"));
            f.time.now+=300;f.service.maintain();
            if(cancelAtSeventh){
                assertTrue(seventhReceived.await(3,TimeUnit.SECONDS));f.service.close(f.owner,"assist",1,"user_closed");
                assertTrue(seventhExited.await(2,TimeUnit.SECONDS));
                long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(2);
                while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy"))&&System.nanoTime()<until)Thread.sleep(5);
                assertEquals(false,f.service.diagnostics(f.owner,"assist",1).get("busy"));
                assertFalse(f.service.view(f.owner,"assist",1).active());assertEquals("",f.service.view(f.owner,"assist",1).answerText());
                assertEquals(1,cancellationEvents.get());assertEquals(7,modelCalls.get());assertEquals(7,receivedHttp.get());
                verify(registry).cancelExact(7L,admitted.get().clientToken());
            }else{
                f.awaitAnswer(1);assertTrue(f.service.view(f.owner,"assist",1).answerText().contains("synthetic final"));f.presented(1);
                assertEquals(8,modelCalls.get());assertEquals(8,receivedHttp.get());assertEquals(0,cancellationEvents.get());
            }
            awaitRows(rows,"focus_terminal");
            ((ExecutorService)org.springframework.test.util.ReflectionTestUtils.getField(f.service,"diagnosticWriter")).submit(()->{}).get(2,TimeUnit.SECONDS);
            assertEquals(4,adapterCalls.get());assertEquals(1,rows.stream().filter(row->"focus_generation_started".equals(row.get("stage"))).count());
            assertEquals(4,rows.stream().filter(row->"focus_model_attempt".equals(row.get("stage"))&&"attempted".equals(row.get("outcome"))).count());
            assertEquals(List.of(1,2,1,2),rows.stream().filter(row->"focus_model_attempt".equals(row.get("stage"))&&"attempted".equals(row.get("outcome"))).map(row->row.get("attempt")).toList());
            assertEquals(1,rows.stream().filter(row->"focus_terminal".equals(row.get("stage"))).count());
            assertEquals(cancelAtSeventh?0:1,rows.stream().filter(row->"focus_terminal".equals(row.get("stage"))&&"success".equals(row.get("outcome"))).count());
            assertEquals(cancelAtSeventh?0:1,rows.stream().filter(row->"focus_first_visible".equals(row.get("stage"))).count());
            assertEquals(cancelAtSeventh?0:1,rows.stream().filter(row->"focus_presentation_done".equals(row.get("stage"))).count());
            verify(f.history,times(1)).accept(anyString(),anyString(),anyString(),anyString(),anyString());
        }finally{
            releaseSeventh.countDown();server.stop(0);serverWorkers.shutdownNow();assertTrue(serverWorkers.awaitTermination(2,TimeUnit.SECONDS));
            Boolean stopped=org.springframework.test.util.ReflectionTestUtils.invokeMethod(com.example.lms.llm.TimedChatModelCaller.class,"shutdownSharedExecutorForTest",1000L);
            assertEquals(Boolean.TRUE,stopped);
            org.springframework.test.util.ReflectionTestUtils.invokeMethod(registry,"shutdown");
        }
    }
    @Test void blockedDiagnosticSinkDoesNotHoldCaptureStateAndKeepsOriginalEpoch() throws Exception {
        try(var f=new EpochFixture()){
            var sink=mock(com.example.lms.debug.DebugEventStore.class);var rows=observe(f.service,sink);
            var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
            doAnswer(call->{
                java.util.Map<String,Object> row=call.getArgument(5);rows.add(new java.util.LinkedHashMap<>(row));
                if("focus_terminal".equals(row.get("stage"))){entered.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));}
                return null;
            }).when(sink).emit(any(),any(),anyString(),anyString(),anyString(),anyMap(),isNull());
            doReturn(new NovaFocusAnswer.Result("answer",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask(1,"question");assertTrue(entered.await(3,TimeUnit.SECONDS));
                var capture=CompletableFuture.runAsync(()->{
                    f.service.attach(f.owner,"live","assist",2);
                    f.service.audio(f.owner,"assist",2,new ConversateQuestionPolicy.Utterance("next","next",1,true,"short"));
                    assertNotNull(f.service.view(f.owner,"assist",2));
                });
                capture.get(1,TimeUnit.SECONDS);
                release.countDown();f.awaitAnswer(2);f.presented(2);awaitRows(rows,"focus_first_visible");
                var render=rows.stream().filter(r->"focus_first_visible".equals(r.get("stage"))).findFirst().orElseThrow();
                assertEquals(1L,render.get("epoch"));assertEquals(2L,render.get("currentEpoch"));
            }finally{release.countDown();}
        }
    }
    @Test void failedDiagnosticSinkCannotChangeAnswerReceiptOrFollowup() throws Exception {
        try(var f=new EpochFixture()){
            var sink=mock(com.example.lms.debug.DebugEventStore.class);observe(f.service,sink);
            doThrow(new IllegalStateException("synthetic_sink_failed"))
                .when(sink).emit(any(),any(),anyString(),anyString(),anyString(),anyMap(),isNull());
            doReturn(new NovaFocusAnswer.Result("answer",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"one");f.awaitAnswer(1);f.presented(1);
            assertEquals("PRESENTING",f.service.view(f.owner,"assist",1).phase());
            f.ask(1,"two");f.awaitAnswer(1);assertEquals("answer",f.service.view(f.owner,"assist",1).answerText());
            verify(f.history,times(2)).terminal(any(),any(),any(),eq("COMPLETED"),any());
        }
    }
    private static void awaitRows(List<Map<String,Object>> rows,String stage) throws Exception {
        long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
        while(System.nanoTime()<until){if(rows.stream().anyMatch(r->stage.equals(r.get("stage"))))return;Thread.sleep(5);}
        fail("diagnostic stage missing: "+stage);
    }
    @Test void slowRenderSinkReleasesTheHttpControllerMonitor() throws Exception {
        try(var f=new EpochFixture()){
            var sink=mock(com.example.lms.debug.DebugEventStore.class);observe(f.service,sink);
            var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
            doAnswer(call->{if("focus_first_visible".equals(((Map<?,?>)call.getArgument(5)).get("stage"))){
                entered.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));}return null;})
                .when(sink).emit(any(),any(),anyString(),anyString(),anyString(),anyMap(),isNull());
            doReturn(new NovaFocusAnswer.Result("answer",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"short");f.awaitAnswer(1);var v=f.service.view(f.owner,"assist",1);
            var controller=new DisplayConversateController(mock(ConversateSessionService.class),
                mock(com.example.lms.web.ClientOwnerKeyResolver.class),mock(InterviewDemoPublicAddress.class));
            org.springframework.test.util.ReflectionTestUtils.setField(controller,"novaFocus",f.service);
            var http=new org.springframework.mock.web.MockHttpServletRequest("POST","/api/conversate/display/focus/rendered");
            http.setScheme("http");http.setServerName("127.0.0.1");http.setServerPort(18180);http.setRemoteAddr("127.0.0.1");
            http.addHeader("X-Display-Client","1");http.addHeader("Origin","http://127.0.0.1:18180");
            try{
                CompletableFuture.runAsync(()->assertEquals(200,controller.focusRendered(new NovaFocusService.Receipt(
                    v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),"first_visible"),http).getStatusCode().value())).get(1,TimeUnit.SECONDS);
                assertTrue(entered.await(3,TimeUnit.SECONDS));
                CompletableFuture.runAsync(()->{synchronized(controller){assertNotNull(f.service.view(f.owner,"assist",1));}}).get(1,TimeUnit.SECONDS);
            }finally{release.countDown();}
        }
    }
    @Test void generatedAnswerAndUnconfirmedPresentationHaveSeparateOutcomes() throws Exception {
        try(var f=new EpochFixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            doReturn(new NovaFocusAnswer.Result("answer",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"short");f.awaitAnswer(1);f.time.now+=180000;f.service.maintain();
            awaitRows(rows,"focus_terminal");
            assertEquals("success",rows.stream().filter(r->"focus_terminal".equals(r.get("stage"))).findFirst().orElseThrow().get("outcome"));
            assertFalse(rows.stream().anyMatch(r->"focus_lifecycle_closed".equals(r.get("stage"))));
            var waiting=f.service.view(f.owner,"assist",1);assertTrue(waiting.active());assertEquals("WAITING",waiting.phase());
            assertEquals("presentation_unconfirmed",waiting.reason());assertEquals("answer",waiting.answerText());assertTrue(waiting.renderReceiptTicket().isEmpty());
            assertEquals(false,f.service.diagnostics(f.owner,"assist",1).get("busy"));assertEquals(false,f.service.diagnostics(f.owner,"assist",1).get("snapshotPending"));
            assertEquals(false,rows.stream().filter(r->"focus_terminal".equals(r.get("stage"))).findFirst().orElseThrow().get("hardwareRenderedObserved"));
            f.ask(1,"after-unconfirmed");assertEquals(1,f.service.diagnostics(f.owner,"assist",1).get("bufferedQuestions"));assertTrue(f.service.view(f.owner,"assist",1).active());
            verify(f.answer,times(1)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            assertFalse(rows.stream().anyMatch(r->"focus_lifecycle_closed".equals(r.get("stage"))));
        }
    }
    @Test void overflowAndShutdownNeverWaitForTheDiagnosticSink() throws Exception {
        try(var f=new EpochFixture()){
            var sink=mock(com.example.lms.debug.DebugEventStore.class);observe(f.service,sink);
            var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
            doAnswer(call->{entered.countDown();assertTrue(release.await(5,TimeUnit.SECONDS));return null;})
                .when(sink).emit(any(),any(),anyString(),anyString(),anyString(),anyMap(),isNull());
            doReturn(new NovaFocusAnswer.Result("answer",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                for(int i=0;i<20;i++){
                    f.ask(1,"short-"+i);f.awaitAnswer(1);f.presented(1);
                    f.service.close(f.owner,"assist",1,"user_closed");f.service.open(f.owner,"assist",1,"fold");
                }
                assertTrue(entered.await(1,TimeUnit.SECONDS));
                assertTrue(((Number)f.service.diagnostics(f.owner,"assist",1).get("diagnosticDropped")).longValue()>0);
                CompletableFuture.runAsync(()->{
                    f.service.audio(f.owner,"assist",1,new ConversateQuestionPolicy.Utterance("fresh","fresh",1,true,"short"));
                    assertNotNull(f.service.view(f.owner,"assist",1));
                }).get(1,TimeUnit.SECONDS);
                CompletableFuture.runAsync(f.service::close).get(1,TimeUnit.SECONDS);
            }finally{release.countDown();}
        }
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings={"backend_timeout","backend_unavailable"})
    void syntheticApiFailureRetainsItsCauseAndObservedElapsed(String code) throws Exception {
        try(var f=new EpochFixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            doThrow(new com.example.lms.llm.ModelSelectionException(code)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"short");awaitRows(rows,"focus_terminal");
            var terminal=rows.stream().filter(r->"focus_terminal".equals(r.get("stage"))).findFirst().orElseThrow();
            assertEquals(code,terminal.get("reasonCode"));assertEquals(code.equals("backend_timeout")?"timeout":"error",terminal.get("outcome"));
            assertTrue(((Number)terminal.get("latencyMs")).longValue()>=0);assertNull(terminal.get("renderLatencyMs"));
        }
    }
    @Test void firstAttemptRuntimeFailureRetriesAndDeliversTheAnswer() throws Exception {
        try(var f=new EpochFixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            f.service.close(f.owner,"assist",1,"user_closed");f.service.open(f.owner,"assist",1,"fold");
            doThrow(new RuntimeException(new java.util.concurrent.TimeoutException("timed out")))
                .doReturn(new NovaFocusAnswer.Result("recovered-answer",null))
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"short");f.awaitAnswer(1);
            assertEquals("recovered-answer",f.service.view(f.owner,"assist",1).answerText());
            assertTrue(f.service.view(f.owner,"assist",1).active());
            verify(f.answer,times(2)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            awaitRows(rows,"focus_terminal");
            assertEquals(List.of("focus_started","focus_question_confirmed","focus_generation_started",
                "focus_model_attempt","focus_model_attempt","focus_model_attempt","focus_terminal"),rows.stream().map(r->r.get("stage")).toList());
            assertEquals("attempted",rows.get(3).get("outcome"));assertEquals(1,rows.get(3).get("attempt"));
            assertEquals("failed",rows.get(4).get("outcome"));assertEquals(1,rows.get(4).get("attempt"));
            assertEquals("llm_timeout",rows.get(4).get("reasonCode"));assertEquals("RuntimeException",rows.get(4).get("exceptionClass"));
            assertEquals("attempted",rows.get(5).get("outcome"));assertEquals(2,rows.get(5).get("attempt"));
            assertEquals("success",rows.get(6).get("outcome"));
        }
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings={"current","partial"})
    void failedAttemptCallbacksCannotRemainCurrentDuringRetry(String probe) throws Exception {
        try(var f=new EpochFixture()){
            var oldCurrent=new java.util.concurrent.atomic.AtomicReference<java.util.function.BooleanSupplier>();
            var oldPartial=new java.util.concurrent.atomic.AtomicReference<java.util.function.Consumer<String>>();
            var retryCurrent=new java.util.concurrent.atomic.AtomicReference<java.util.function.BooleanSupplier>();
            var attempts=new java.util.concurrent.atomic.AtomicInteger();
            var retryStarted=new CountDownLatch(1);var finish=new CountDownLatch(1);
            doAnswer(call->{
                if(attempts.incrementAndGet()==1){
                    oldCurrent.set(call.getArgument(6));oldPartial.set(call.getArgument(7));
                    throw new RuntimeException(new TimeoutException("synthetic timeout"));
                }
                retryCurrent.set(call.getArgument(6));retryStarted.countDown();
                assertTrue(finish.await(5,TimeUnit.SECONDS));
                java.util.function.Consumer<String> partial=call.getArgument(7);
                partial.accept("recovered");
                return new NovaFocusAnswer.Result("recovered-answer",null);
            }).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask(1,"retry-callback-probe");assertTrue(retryStarted.await(3,TimeUnit.SECONDS));
                assertTrue(retryCurrent.get().getAsBoolean(),"live retry must remain current");
                if(probe.equals("current"))assertFalse(oldCurrent.get().getAsBoolean(),"failed attempt must be stale before retry publishes");
                else assertThrows(CancellationException.class,()->oldPartial.get().accept("stale first attempt"));
                assertEquals("",f.service.view(f.owner,"assist",1).answerText());
            }finally{finish.countDown();}
            f.awaitAnswer(1);
            assertEquals("recovered-answer",f.service.view(f.owner,"assist",1).answerText());
            assertFalse(retryCurrent.get().getAsBoolean(),"completed successful attempt must also become stale");
            assertEquals(2,attempts.get());
            verify(f.answer,times(2)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        }
    }
    @Test void followupWithoutCurrentPartialRetriesDespitePreviousAnswerVersion() throws Exception {
        try(var f=new EpochFixture()){
            doReturn(new NovaFocusAnswer.Result("first-answer",null)).when(f.answer)
                .answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"first");f.awaitAnswer(1);f.presented(1);
            long previousVersion=f.service.view(f.owner,"assist",1).answerVersion();
            assertTrue(previousVersion>0);
            doThrow(new RuntimeException(new java.util.concurrent.TimeoutException("synthetic timeout")))
                .doReturn(new NovaFocusAnswer.Result("recovered-followup",null)).when(f.answer)
                .answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"followup");f.awaitAnswer(1);
            assertEquals("recovered-followup",f.service.view(f.owner,"assist",1).answerText());
            assertTrue(f.service.view(f.owner,"assist",1).answerVersion()>previousVersion);
            verify(f.answer,times(3)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        }
    }
    @Test void currentPartialStillPinsTheFirstAttemptAfterPreviousAnswer() throws Exception {
        try(var f=new EpochFixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            doReturn(new NovaFocusAnswer.Result("first-answer",null)).when(f.answer)
                .answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"first");f.awaitAnswer(1);f.presented(1);
            doAnswer(call->{
                java.util.function.Consumer<String> partial=call.getArgument(7);
                partial.accept("current partial");
                throw new RuntimeException(new java.util.concurrent.TimeoutException("synthetic timeout"));
            }).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"followup");
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(System.nanoTime()<deadline&&rows.stream().filter(r->"focus_terminal".equals(r.get("stage"))).count()<2)Thread.sleep(5);
            assertEquals(2,rows.stream().filter(r->"focus_terminal".equals(r.get("stage"))).count());
            verify(f.answer,times(2)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        }
    }
    @Test void allAttemptsFailingKeepsFocusWithUnavailableAndTheRealReasonCode() throws Exception {
        try(var f=new EpochFixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            doThrow(new IllegalStateException("synthetic_provider_failed")).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"short");awaitRows(rows,"focus_terminal");
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
            verify(f.answer,times(2)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            var terminal=rows.stream().filter(r->"focus_terminal".equals(r.get("stage"))).findFirst().orElseThrow();
            assertEquals("llm_failed_unknown",terminal.get("reasonCode"));assertEquals("error",terminal.get("outcome"));
            assertEquals("IllegalStateException",terminal.get("exceptionClass"));assertEquals("IllegalStateException",terminal.get("exceptionRootClass"));
            var view=f.service.view(f.owner,"assist",1);
            assertTrue(view.active());assertEquals("focus_answer_unavailable",view.reason());assertEquals("",view.answerText());
            assertEquals("WAITING",view.phase());assertEquals(false,f.service.diagnostics(f.owner,"assist",1).get("busy"));
            assertEquals(false,f.service.diagnostics(f.owner,"assist",1).get("snapshotPending"));
            assertFalse(rows.stream().anyMatch(r->"focus_lifecycle_closed".equals(r.get("stage"))));
            doReturn(new NovaFocusAnswer.Result("recovered",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"after-failure");f.awaitAnswer(1);assertTrue(f.service.view(f.owner,"assist",1).active());
            assertEquals("recovered",f.service.view(f.owner,"assist",1).answerText());
            verify(f.answer,times(3)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        }
    }
    @Test void deterministicFocusFailuresDoNotSpendASecondAttempt() throws Exception {
        try(var f=new EpochFixture()){
            doThrow(new com.example.lms.llm.ModelSelectionException("model_unavailable")).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"short");
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
            verify(f.answer,times(1)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            assertEquals("focus_answer_unavailable",f.service.view(f.owner,"assist",1).reason());
        }
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({"401,false","403,false","429,false","429,true","0,true"})
    void providerAuthAndRateLimitsCannotReplayTheFocusAdapter(int status,boolean wrapped) throws Exception {
        try(var f=new EpochFixture()){
            var rows=observe(f.service,mock(com.example.lms.debug.DebugEventStore.class));
            RuntimeException failure=status==0?new com.example.lms.llm.ModelSelectionException("rate_limited")
                :new dev.langchain4j.exception.HttpException(status,"synthetic_rate_limit");
            if(wrapped)failure=new RuntimeException("synthetic_wrapper",failure);
            doThrow(failure).doReturn(new NovaFocusAnswer.Result("unexpected-replay",null)).when(f.answer)
                .answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"probe");awaitRows(rows,"focus_terminal");
            verify(f.answer,times(1)).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            assertEquals("",f.service.view(f.owner,"assist",1).answerText());
            assertEquals("focus_answer_unavailable",f.service.view(f.owner,"assist",1).reason());
            if(status==429||status==0)assertEquals("llm_rate_limited",rows.stream()
                .filter(r->"focus_terminal".equals(r.get("stage"))).findFirst().orElseThrow().get("reasonCode"));
        }
    }
    private static NovaFocusAnswer typedAdapter(){
        var adapter=mock(NovaFocusAnswer.class);
        doCallRealMethod().when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any());
        doCallRealMethod().when(adapter).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
        doCallRealMethod().when(adapter).answerResultImages(any(),any(),anyList(),any(),any(),any(),any());
        return adapter;
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings={"completed","failed","changed","closed"})
    void earlySafeSentenceReachesLensButCannotPersistFailedRevision(String outcome) throws Exception {
        try(var f=new EpochFixture()){
            var first=new CountDownLatch(1);var finish=new CountDownLatch(1);
            doAnswer(call->{
                java.util.function.Consumer<String> partial=call.getArgument(7);
                partial.accept("첫 문장입니다.");first.countDown();assertTrue(finish.await(3,TimeUnit.SECONDS));
                if(outcome.equals("failed"))throw new IllegalStateException("synthetic_provider_failed");
                if(outcome.equals("closed"))partial.accept("첫 문장입니다. 늦은 문장입니다.");
                return new NovaFocusAnswer.Result(outcome.equals("changed")?"최종 본문이 달라졌습니다.":"첫 문장입니다. 최종 문장입니다.",null);
            }).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask(1,"early");assertTrue(first.await(3,TimeUnit.SECONDS));
                var early=f.service.view(f.owner,"assist",1);
                assertEquals("THINKING",early.phase());assertEquals("첫 문장입니다.",early.forTarget("fold").answerText());
                assertEquals("첫 문장입니다.",early.forTarget("lens").answerText());
                assertFalse(early.answerComplete());assertTrue(early.answerPrefixStable());
                verify(f.history,never()).terminal(any(),any(),any(),eq("COMPLETED"),any());
                if(outcome.equals("closed"))f.service.close(f.owner,"assist",1,"user_closed");
                finish.countDown();
                long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
                while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy"))&&System.nanoTime()<until)Thread.sleep(5);
                assertFalse(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy")));
                if(outcome.equals("completed")){
                    assertEquals(early.answerVersion(),f.service.view(f.owner,"assist",1).answerVersion());
                    verify(f.history).terminal(any(),any(),any(),eq("COMPLETED"),eq("첫 문장입니다. 최종 문장입니다."));
                }else{
                    assertEquals("",f.service.view(f.owner,"assist",1).forTarget("fold").answerText());
                    assertEquals("",f.service.view(f.owner,"assist",1).forTarget("lens").answerText());
                    verify(f.history,never()).terminal(any(),any(),any(),eq("COMPLETED"),any());
                }
            }finally{finish.countDown();}
        }
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({"false,true","true,true","false,false","true,false"})
    void settingsSavePreservesAcceptedSnapshotWhenMemoryScopeIsCurrent(boolean streaming,boolean scopeCurrent) throws Exception {
        try(var f=new EpochFixture()){
            var memory=mock(FocusMemoryService.class);
            var scope=new FocusMemoryScope("c".repeat(64),0,0,1,false);
            when(memory.scope(f.owner,"live")).thenReturn(scope);when(memory.current(scope)).thenReturn(true);
            org.springframework.test.util.ReflectionTestUtils.setField(f.service,"memories",memory);
            var contexts=new java.util.concurrent.CopyOnWriteArrayList<NovaFocusHistoryService.Context>();
            var started=new CountDownLatch(1);var finish=new CountDownLatch(1);
            doAnswer(call->{
                contexts.add(call.getArgument(4));java.util.function.Consumer<String> partial=call.getArgument(7);
                if(streaming)partial.accept("첫 문장입니다.");
                started.countDown();assertTrue(finish.await(3,TimeUnit.SECONDS));
                if(streaming)partial.accept("첫 문장입니다. 두 번째 문장입니다.");
                return new NovaFocusAnswer.Result("첫 문장입니다. 두 번째 문장입니다. 최종 문장입니다.",null);
            }).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask(1,"first");assertTrue(started.await(3,TimeUnit.SECONDS));
                var before=f.service.view(f.owner,"assist",1);
                var tree=NovaFocusModelSelectionTest.JSON.valueToTree(NovaFocusSettings.defaults());
                ((com.fasterxml.jackson.databind.node.ObjectNode)tree.path("presentation")).put("charIntervalMs",90);
                ((com.fasterxml.jackson.databind.node.ObjectNode)tree).put("answerLengthChars",480);
                ((com.fasterxml.jackson.databind.node.ObjectNode)tree).set("answerSelection",NovaFocusModelSelectionTest.JSON.readTree("{\"mode\":\"FIXED\",\"modelId\":\"fixture-model-b\"}"));
                var changed=NovaFocusModelSelectionTest.JSON.treeToValue(tree,NovaFocusSettings.class);
                when(f.history.settings(f.owner,"live",0,changed)).thenReturn(new NovaFocusHistoryService.Settings(1,changed));
                assertEquals(1,f.service.configure(f.owner,"assist",1,0,changed).settingsVersion());
                var saved=f.service.view(f.owner,"assist",1);
                assertEquals(before.activationId(),saved.activationId());assertEquals(before.turnId(),saved.turnId());
                assertEquals(before.presentation(),saved.presentation());assertEquals(before.answerLengthChars(),saved.answerLengthChars());
                if(streaming)assertEquals("첫 문장입니다.",saved.answerText());
                when(memory.current(scope)).thenReturn(scopeCurrent);finish.countDown();
                long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
                while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
                assertFalse(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy")));
                if(scopeCurrent){
                    var completed=f.service.view(f.owner,"assist",1);
                    assertEquals("ANSWER_READY",completed.phase());assertEquals(before.presentation(),completed.presentation());
                    assertEquals(before.answerLengthChars(),completed.answerLengthChars());
                    assertEquals("첫 문장입니다. 두 번째 문장입니다. 최종 문장입니다.",completed.answerText());
                    assertEquals(0,contexts.get(0).settingsVersion());
                    f.presented(1);f.ask(1,"second");f.awaitAnswer(1);
                    assertEquals(2,contexts.size());assertEquals(1,contexts.get(1).settingsVersion());
                    assertEquals("fixture-model-b",contexts.get(1).answerSelection().modelId());
                    assertEquals(480,f.service.view(f.owner,"assist",1).answerLengthChars());
                    assertEquals(90,f.service.view(f.owner,"assist",1).presentation().charIntervalMs());
                }else{
                    assertEquals("",f.service.view(f.owner,"assist",1).answerText());
                    verify(f.history,never()).terminal(any(),any(),any(),eq("COMPLETED"),any());
                }
            }finally{finish.countDown();}
        }
    }
    @Test void workerDiagnosticsAreOwnerBoundAllowlistedAndClearedOnClose() throws Exception {
        try(var f=new EpochFixture()){
            when(f.answer.answer(anyLong(),anyString(),any(),any(),any())).thenAnswer(call->{
                com.example.lms.search.TraceStore.put("focus.selection.fallbackCount",1);
                com.example.lms.search.TraceStore.put("focus.request.evidenceBoundary","model_adapter");
                com.example.lms.search.TraceStore.put("focus.privatePayload","synthetic-private");
                return "answer";
            });
            f.ask(1,"first");f.awaitAnswer(1);
            var metadata=(Map<?,?>)f.service.diagnostics(f.owner,"assist",1).get("answerModel");
            assertEquals(Map.of("focus.selection.fallbackCount",1,"focus.request.evidenceBoundary","model_adapter"),metadata);
            assertThrows(IllegalArgumentException.class,()->f.service.diagnostics("b".repeat(64),"assist",1));
            assertThrows(IllegalArgumentException.class,()->f.service.diagnostics(f.owner,"assist",2));
            f.service.attach(f.owner,"live","assist",2);
            assertEquals(metadata,f.service.diagnostics(f.owner,"assist",2).get("answerModel"));
            f.service.close(f.owner,"assist",2,"user_closed");
            assertEquals(Map.of(),f.service.diagnostics(f.owner,"assist",2).get("answerModel"));
        }
    }
    @Test void audioEpochRebindKeepsInFlightAnswerAndRejectsOldAudio() throws Exception {
        try(var f=new EpochFixture()){
            var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
            var current=new java.util.concurrent.atomic.AtomicReference<java.util.function.BooleanSupplier>();
            when(f.answer.answer(anyLong(),anyString(),any(),any(),any())).thenAnswer(call->{
                current.set(call.getArgument(4));entered.countDown();
                assertTrue(release.await(3,TimeUnit.SECONDS));return "answer";
            });
            try{
                f.ask(1,"first");assertTrue(entered.await(3,TimeUnit.SECONDS));
                String activation=f.service.view(f.owner,"assist",1).activationId();
                f.service.attach(f.owner,"live","assist",2);
                assertTrue(current.get().getAsBoolean());
                assertEquals("THINKING",f.service.view(f.owner,"assist",2).phase());
                assertEquals(activation,f.service.view(f.owner,"assist",2).activationId());
                assertFalse(f.service.audio(f.owner,"assist",1,new ConversateQuestionPolicy.Utterance("old","old",1,true,"stale")));
                assertNull(f.service.view(f.owner,"assist",1));verify(f.answer,never()).cancel(anyLong());
                release.countDown();f.awaitAnswer(2);
                assertEquals("answer",f.service.view(f.owner,"assist",2).answerText());
            }finally{release.countDown();}
        }
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings={"assist_replaced","explicit_reopen"})
    void oldProviderCompletionCannotCloseTheReplacementActivation(String boundary) throws Exception {
        try(var f=new EpochFixture()){
            var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
            doAnswer(call->{
                if("first".equals(call.getArgument(1))){entered.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));return new NovaFocusAnswer.Result("old-late",null);}
                return new NovaFocusAnswer.Result("replacement-answer",null);
            }).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask(1,"first");assertTrue(entered.await(3,TimeUnit.SECONDS));
                String oldActivation=f.service.view(f.owner,"assist",1).activationId();
                String replacement=boundary.equals("assist_replaced")?"replacement":"assist";
                if(boundary.equals("assist_replaced")){
                    f.service.attach(f.owner,"live",replacement,1);
                    assertNull(f.service.view(f.owner,"assist",1));
                    assertFalse(f.service.audio(f.owner,"assist",1,new ConversateQuestionPolicy.Utterance("old","old",1,true,"stale")));
                }else f.service.close(f.owner,"assist",1,"user_closed");
                f.service.open(f.owner,replacement,1,"fold");
                var reopened=f.service.view(f.owner,replacement,1);
                assertNotEquals(oldActivation,reopened.activationId());assertEquals("LISTENING",reopened.phase());
                verify(f.answer).cancel(7L);
                release.countDown();
                long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
                while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,replacement,1).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
                assertFalse(Boolean.TRUE.equals(f.service.diagnostics(f.owner,replacement,1).get("busy")));
                var after=f.service.view(f.owner,replacement,1);
                assertTrue(after.active(),"old completion must leave the replacement activation active");
                assertEquals(reopened.activationId(),after.activationId());assertEquals(reopened.stateVersion(),after.stateVersion());
                assertEquals("LISTENING",after.phase());assertEquals("",after.answerText());
                verify(f.history,never()).terminal(any(),any(),any(),eq("COMPLETED"),any());
                f.service.input(f.owner,replacement,1,"next","next");f.time.now+=1200;f.service.maintain();
                deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
                while(!"ANSWER_READY".equals(f.service.view(f.owner,replacement,1).phase())&&System.nanoTime()<deadline)Thread.sleep(5);
                assertEquals("replacement-answer",f.service.view(f.owner,replacement,1).answerText());
                verify(f.history).terminal(any(),any(),any(),eq("COMPLETED"),eq("replacement-answer"));
            }finally{release.countDown();}
        }
    }
    @Test void currentRequestWithChangedMemoryStillClosesActivation() throws Exception {
        try(var f=new EpochFixture()){
            var memories=mock(FocusMemoryService.class);
            var scope=new FocusMemoryScope("c".repeat(64),1,1,1,true);
            when(memories.scope(f.owner,"live")).thenReturn(scope);
            when(memories.current(scope)).thenReturn(false);
            org.springframework.test.util.ReflectionTestUtils.setField(f.service,"memories",memories);
            doReturn(new NovaFocusAnswer.Result("obsolete-memory-answer",null)).when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            f.ask(1,"current");
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy"))&&System.nanoTime()<deadline)Thread.sleep(5);
            assertFalse(Boolean.TRUE.equals(f.service.diagnostics(f.owner,"assist",1).get("busy")));
            var after=f.service.view(f.owner,"assist",1);
            assertFalse(after.active());assertEquals("memory_changed",after.reason());assertEquals("",after.answerText());
            verify(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            verify(f.history,never()).terminal(any(),any(),any(),eq("COMPLETED"),any());
        }
    }
    @Test void audioEpochRebindPreservesRecentPairsButExplicitCloseClearsThem() throws Exception {
        try(var f=new EpochFixture()){
            var contexts=new java.util.concurrent.CopyOnWriteArrayList<NovaFocusHistoryService.Context>();
            when(f.answer.answer(anyLong(),anyString(),any(),any(),any())).thenAnswer(call->{contexts.add(call.getArgument(2));return "answer";});
            f.ask(1,"first");f.awaitAnswer(1);f.presented(1);
            f.service.attach(f.owner,"live","assist",2);f.ask(2,"second");f.awaitAnswer(2);
            assertEquals(1,contexts.get(1).recent().size());
            assertEquals("first",contexts.get(1).recent().get(0).question());
            f.service.close(f.owner,"assist",2,"user_closed");f.service.open(f.owner,"assist",2,"fold");
            f.ask(2,"third");f.awaitAnswer(2);assertTrue(contexts.get(2).recent().isEmpty());
        }
    }
    @Test void audioEpochOldAttachCannotRollBindingBack() {
        try(var f=new EpochFixture()){
            f.service.attach(f.owner,"live","assist",2);f.service.attach(f.owner,"live","assist",1);
            assertNotNull(f.service.view(f.owner,"assist",2));assertNull(f.service.view(f.owner,"assist",1));
        }
    }
    private static final class EpochFixture implements AutoCloseable {
        final String owner="a".repeat(64);
        final Time time=new Time();
        final NovaFocusHistoryService history=mock(NovaFocusHistoryService.class);
        final NovaFocusAnswer answer;
        final NovaFocusService service;
        EpochFixture(){this(typedAdapter());}
        EpochFixture(NovaFocusAnswer answer){this(answer,"fold");}
        EpochFixture(NovaFocusAnswer answer,String renderTarget){
            this.answer=answer;
            @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
            when(provider.getIfAvailable()).thenReturn(answer);
            when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,NovaFocusSettings.defaults()));
            when(history.open(anyString(),anyString())).thenReturn(7L);
            var sequence=new java.util.concurrent.atomic.AtomicInteger();
            when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenAnswer(call->
                new NovaFocusHistoryService.Accepted("turn-"+sequence.incrementAndGet(),7L,"ACCEPTED",true));
            when(history.terminal(anyString(),anyString(),anyString(),eq("COMPLETED"),anyString())).thenReturn(true);
            service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time);
            service.attach(owner,"live","assist",1);service.open(owner,"assist",1,renderTarget);
        }
        void ask(long epoch,String question){service.input(owner,"assist",epoch,question,question);time.now+=1200;service.maintain();}
        void awaitAnswer(long epoch) throws Exception {
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(System.nanoTime()<deadline){
                if("ANSWER_READY".equals(service.view(owner,"assist",epoch).phase())&&!Boolean.TRUE.equals(service.diagnostics(owner,"assist",epoch).get("busy")))return;
                Thread.sleep(5);
            }
            fail("answer did not complete");
        }
        void presented(long epoch){
            var v=service.view(owner,"assist",epoch);
            for(String event:List.of("first_visible","presentation_done"))assertTrue(service.rendered(new NovaFocusService.Receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),event)));
        }
        public void close(){service.close();}
    }
    @Test void acceptedInstructionAIsFrozenWhileNextTurnUsesSavedInstructionB() throws Exception {
        try(var f=new EpochFixture()){
            var tree=(com.fasterxml.jackson.databind.node.ObjectNode)NovaFocusModelSelectionTest.JSON.valueToTree(NovaFocusSettings.defaults());
            tree.put("answerInstruction","지침 A");tree.put("answerPreset","CUSTOM");
            var a=NovaFocusModelSelectionTest.JSON.treeToValue(tree,NovaFocusSettings.class);
            when(f.history.settings(f.owner,"live",0,a)).thenReturn(new NovaFocusHistoryService.Settings(1,a));
            f.service.configure(f.owner,"assist",1,0,a);
            var contexts=new java.util.concurrent.CopyOnWriteArrayList<NovaFocusHistoryService.Context>();
            var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
            doAnswer(call->{contexts.add(call.getArgument(4));entered.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));return new NovaFocusAnswer.Result("합성 답변",null);})
                .when(f.answer).answerResult(any(),any(),any(),any(),any(),any(),any(),any());
            try{
                f.ask(1,"first");assertTrue(entered.await(3,TimeUnit.SECONDS));
                tree.put("answerInstruction","지침 B");var b=NovaFocusModelSelectionTest.JSON.treeToValue(tree,NovaFocusSettings.class);
                when(f.history.settings(f.owner,"live",1,b)).thenReturn(new NovaFocusHistoryService.Settings(2,b));
                f.service.configure(f.owner,"assist",1,1,b);release.countDown();f.awaitAnswer(1);
                assertEquals("지침 A",contexts.get(0).answerInstruction());assertEquals(1,contexts.get(0).settingsVersion());
                f.presented(1);f.ask(1,"second");f.awaitAnswer(1);
                assertEquals(2,contexts.size());assertEquals("지침 B",contexts.get(1).answerInstruction());assertEquals(2,contexts.get(1).settingsVersion());
            }finally{release.countDown();}
        }
    }
    @Test void memorySearchRequiresOwnerEpochAndNeverCallsChat(){
        var history=mock(NovaFocusHistoryService.class);var memory=mock(FocusMemoryService.class);
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,NovaFocusSettings.defaults()));
        var scope=new FocusMemoryScope("c".repeat(64),1,1,1,true);
        when(memory.scope("a".repeat(64),"channel")).thenReturn(scope);
        when(memory.retrieve(eq(scope),eq("query"),any())).thenAnswer(a->{
            assertTrue(((java.util.function.BooleanSupplier)a.getArgument(2)).getAsBoolean());
            return new FocusMemoryService.Result(List.of(),FocusMemoryService.Status.OK,"SCOPED_VECTOR_LOCAL_GRAPH",1,0,0,2,1,false,"");
        });
        try(var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),new Time())){
            org.springframework.test.util.ReflectionTestUtils.setField(service,"memories",memory);
            service.attach("a".repeat(64),"channel","assist",1);clearInvocations(provider);
            assertThrows(IllegalArgumentException.class,()->service.memorySearch("b".repeat(64),"assist",1,"query"));
            assertThrows(IllegalArgumentException.class,()->service.memorySearch("a".repeat(64),"assist",2,"query"));
            assertThrows(IllegalArgumentException.class,()->service.memorySearch("a".repeat(64),"assist",1," "));
            assertEquals(1,service.memorySearch("a".repeat(64),"assist",1,"query").vectorHits());
            verifyNoInteractions(provider);verify(memory,times(1)).retrieve(eq(scope),eq("query"),any());
        }
    }
    static class Time extends Clock {
        volatile long now;public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId z){return this;}public Instant instant(){return Instant.ofEpochMilli(now);}
    }
    @Test void independentWorkerAndCloseFenceLateProviderCompletion() throws Exception {
        var history=mock(NovaFocusHistoryService.class);var answer=typedAdapter();
        when(answer.answer(anyLong(),anyString(),any(),any())).thenCallRealMethod();
        when(answer.answer(anyLong(),anyString(),any(),any(),any())).thenCallRealMethod();
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(answer);
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,NovaFocusSettings.defaults()));
        when(history.open(anyString(),anyString())).thenReturn(7L);
        when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Accepted("turn",7L,"ACCEPTED",true));
        when(history.context(anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Context(List.of(),"",List.of()));
        var started=new CountDownLatch(1);var release=new CountDownLatch(1);var finished=new CountDownLatch(1);
        when(answer.answer(anyLong(),anyString(),any())).thenAnswer(call->{started.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));finished.countDown();return "late";});
        var time=new Time();String owner="a".repeat(64);
        try(var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time)){
            service.attach(owner,"live","assist",1);service.open(owner,"assist",1,"fold");
            service.input(owner,"assist",1,"r","question");time.now=1200;service.maintain();assertTrue(started.await(3,TimeUnit.SECONDS));
            assertEquals("THINKING",service.view(owner,"assist",1).phase());
            service.close(owner,"assist",1,"closed");release.countDown();assertTrue(finished.await(3,TimeUnit.SECONDS));
            assertFalse(service.active("assist"));verify(history,never()).terminal(anyString(),anyString(),anyString(),eq("COMPLETED"),anyString());
            verify(answer).cancel(7L);assertNull(service.view(owner,"assist",2));
        }finally{release.countDown();}
    }
    @Test void persistedManualRetryDoesNotQueueAndConflictingPayloadFailsSynchronously(){
        var history=mock(NovaFocusHistoryService.class);var answer=typedAdapter();
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(answer);
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,NovaFocusSettings.defaults()));
        when(history.open(anyString(),anyString())).thenReturn(7L);
        String owner="a".repeat(64),key=NovaFocusState.typedRequestId("retry");
        when(history.knownRequest(owner,"live",key,"question")).thenReturn(true);
        when(history.knownRequest(owner,"live",key,"different")).thenThrow(new IllegalArgumentException("focus_request_conflict"));
        var time=new Time();
        try(var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time)){
            service.attach(owner,"live","assist",1);service.open(owner,"assist",1,"fold");
            service.input(owner,"assist",1,"retry"," question ");time.now=1200;service.maintain();
            assertEquals("focus_request_already_accepted",service.view(owner,"assist",1).reason());
            assertEquals("",service.view(owner,"assist",1).draftText());
            var conflict=assertThrows(IllegalArgumentException.class,()->service.input(owner,"assist",1,"retry","different"));
            assertEquals("focus_request_conflict",conflict.getMessage());
            verify(history,never()).accept(anyString(),anyString(),anyString(),anyString(),anyString());
            verifyNoInteractions(answer);
        }
    }
    @Test void settingsAndHistoryRequireExistingOwnerEpoch(){
        var history=mock(NovaFocusHistoryService.class);
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,NovaFocusSettings.defaults()));
        try(var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),new Time())){
            service.attach("a".repeat(64),"live","assist",1);
            String cacheScope=service.localStore("a".repeat(64),"assist",1).cacheScope();
            assertTrue(cacheScope.matches("[a-f0-9]{64}"));
            service.attach("b".repeat(64),"live","other",1);
            assertNotEquals(cacheScope,service.localStore("b".repeat(64),"other",1).cacheScope());
            assertThrows(IllegalArgumentException.class,()->service.inputAccepted("b".repeat(64),"assist",1,"r","question"));
            assertThrows(IllegalArgumentException.class,()->service.settings("b".repeat(64),"assist",1));
            assertThrows(IllegalArgumentException.class,()->service.settings("a".repeat(64),"assist",2));
            assertThrows(IllegalStateException.class,()->service.open("a".repeat(64),"assist",1,"lens"));
            assertFalse(service.rendered(new NovaFocusService.Receipt("wrong","wrong","wrong",1,"0".repeat(64),"presentation_done")));
            verify(history,never()).open(anyString(),anyString());
        }
    }
    @Test void snapshotLifecycleClaimsOnceAndFeedsGenerateWithOneImage() throws Exception {
        var history=mock(NovaFocusHistoryService.class);var answer=typedAdapter();
        when(answer.answer(anyLong(),anyString(),any(),any())).thenCallRealMethod();
        when(answer.answer(anyLong(),anyString(),any(),any(),any())).thenCallRealMethod();
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(answer);
        var d=NovaFocusSettings.defaults();
        var snap=new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(true,"FOLD_REAR"));
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,snap));
        when(history.open(anyString(),anyString())).thenReturn(7L);
        when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Accepted("turn",7L,"ACCEPTED",true));
        when(history.context(anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Context(List.of(),"",List.of()));
        var entered=new CountDownLatch(1);
        when(answer.answer(anyLong(),anyString(),anyString(),anyString(),any(),any(),any())).thenAnswer(call->{
            entered.countDown();assertEquals("QUJD",call.getArgument(2));assertEquals("image/jpeg",call.getArgument(3));return "seen";});
        var time=new Time();String owner="a".repeat(64);
        try(var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time)){
            service.attach(owner,"live","assist",1);service.open(owner,"assist",1,"fold");
            service.input(owner,"assist",1,"r","question");time.now=1200;service.maintain();
            var cmd=service.snapshotCommand(owner,"assist",1,time.now);assertNotNull(cmd);assertEquals("FOLD_REAR",cmd.source());
            assertNull(service.snapshotCommand("b".repeat(64),"assist",1,time.now));
            assertThrows(IllegalArgumentException.class,()->service.snapshotClaim("b".repeat(64),"assist",1,cmd.requestId(),cmd.captureId()));
            assertThrows(IllegalArgumentException.class,()->service.snapshotClaim(owner,"assist",2,cmd.requestId(),cmd.captureId()));
            var claim=service.snapshotClaim(owner,"assist",1,cmd.requestId(),cmd.captureId());
            assertEquals(true,claim.get("claimed"));assertEquals(true,claim.get("granted"));
            // 같은 명령의 두 번째 claim은 합류로만 기록되고 새 촬영을 승인하지 않는다.
            assertEquals(false,service.snapshotClaim(owner,"assist",1,cmd.requestId(),cmd.captureId()).get("granted"));
            var accepted=service.snapshotResult(owner,"assist",1,cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",null);
            assertEquals(true,accepted.get("accepted"));assertEquals(false,accepted.get("duplicate"));
            assertEquals(true,service.snapshotResult(owner,"assist",1,cmd.requestId(),cmd.captureId(),"QUJD","image/jpeg",null).get("duplicate"));
            time.now=1400;service.maintain();assertTrue(entered.await(3,TimeUnit.SECONDS));
            verify(history).accept(owner,"live",cmd.activationId(),cmd.requestId(),"question");
        }
    }
    @Test void snapshotErrorReportFailsQuestionButKeepsIt() {
        var history=mock(NovaFocusHistoryService.class);var answer=typedAdapter();
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        var d=NovaFocusSettings.defaults();
        var snap=new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(true,"META_GLASSES"));
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,snap));
        when(provider.getIfAvailable()).thenReturn(answer);
        when(history.open(anyString(),anyString())).thenReturn(7L);
        when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Accepted("turn",7L,"ACCEPTED",true));
        var time=new Time();String owner="a".repeat(64);
        try(var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time)){
            service.attach(owner,"live","assist",1);service.open(owner,"assist",1,"fold");
            service.input(owner,"assist",1,"r","question");time.now=1200;service.maintain();
            var cmd=service.snapshotCommand(owner,"assist",1,time.now);assertNotNull(cmd);assertEquals("META_GLASSES",cmd.source());
            var failed=service.snapshotResult(owner,"assist",1,cmd.requestId(),cmd.captureId(),null,null,"device_unavailable");
            assertEquals(true,failed.get("failed"));
            var view=service.view(owner,"assist",1);
            assertEquals("device_unavailable",view.reason());assertEquals("question",view.questionText());
            assertNull(service.snapshotCommand(owner,"assist",1,time.now));
            // 촬영 실패는 질문과 오류를 보존하되 사진 없는 모델 요청을 자동 발행하지 않는다(0830b431).
            time.now=1400;service.maintain();
            assertEquals("WAITING",service.view(owner,"assist",1).phase());
            verify(answer,never()).answer(anyLong(),anyString(),any(),any(),any());
        }
    }
    @Test void turningVoiceWakeOffCancelsFocusWorkAndPreservesBinding() throws Exception {
        var history=mock(NovaFocusHistoryService.class);var answer=typedAdapter();
        when(answer.answer(anyLong(),anyString(),any(),any())).thenCallRealMethod();
        when(answer.answer(anyLong(),anyString(),any(),any(),any())).thenCallRealMethod();
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(answer);
        var d=NovaFocusSettings.defaults();var enabled=new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation());
        when(history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,enabled));
        when(history.settings(anyString(),anyString(),eq(0L),eq(d))).thenReturn(new NovaFocusHistoryService.Settings(1,d));
        when(history.open(anyString(),anyString())).thenReturn(7L);
        when(history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Accepted("turn",7L,"ACCEPTED",true));
        when(history.context(anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Context(List.of(),"",List.of()));
        var entered=new CountDownLatch(1);var release=new CountDownLatch(1);
        when(answer.answer(anyLong(),anyString(),any())).thenAnswer(call->{entered.countDown();release.await(3,TimeUnit.SECONDS);return "late";});
        var time=new Time();String owner="a".repeat(64);
        try(var service=new NovaFocusService(history,provider,new PublicChatAdmissionGuard(),time)){
            service.attach(owner,"live","assist",1);service.open(owner,"assist",1,"fold");service.input(owner,"assist",1,"r","question");
            time.now=1200;service.maintain();assertTrue(entered.await(3,TimeUnit.SECONDS));
            service.configure(owner,"assist",1,0,d);assertFalse(service.active("assist"));verify(answer).cancel(7L);
            assertNotNull(service.view(owner,"assist",1));verify(history).terminal(owner,"live","turn","CANCELLED",null);
            release.countDown();
        }finally{release.countDown();}
    }
}
