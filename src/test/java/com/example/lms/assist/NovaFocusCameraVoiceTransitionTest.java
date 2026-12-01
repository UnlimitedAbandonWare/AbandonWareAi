package com.example.lms.assist;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

/** Persistent camera sessions switch to voice only after an accepted NOVA command. */
class NovaFocusCameraVoiceTransitionTest {
    private static final ObjectMapper JSON = new ObjectMapper();

    private NovaFocusState state(String cameraWake) throws Exception {
        var d = NovaFocusSettings.defaults();
        var settings = new NovaFocusSettings(true, d.wakeWord(), d.utteranceQuietMs(),
                d.followupIdleMs(), d.wakeListenTimeoutMs(), d.presentation(), false, false,
                new NovaFocusSettings.Snapshot(false, "FOLD_REAR", true), cameraWake);
        return new NovaFocusState("server", settings);
    }

    private ConversateQuestionPolicy.Utterance u(String id, int revision, boolean fin, String text) {
        return new ConversateQuestionPolicy.Utterance(id, id, revision, fin, text);
    }

    private boolean cameraMode(NovaFocusState s, long now) {
        var view = JSON.valueToTree(s.view(now).forTarget("fold"));
        assertTrue(view.has("cameraMode"), "session view must publish cameraMode");
        assertEquals(view.path("cameraMode"), JSON.valueToTree(s.view(now).forTarget("lens")).path("cameraMode"));
        return view.path("cameraMode").asBoolean();
    }

    private NovaFocusState.Command pending(NovaFocusState s, long now, String question) {
        assertNull(s.tick(now));
        var command = s.pendingCommand(now, 1);
        assertNotNull(command, "camera follow-up must get a fresh snapshot");
        assertEquals(question, s.pendingQuestion().question());
        assertEquals("FOLD_REAR", command.source());
        return command;
    }

    private void complete(NovaFocusState s, NovaFocusState.Command command, long now) {
        assertEquals(NovaFocusState.CLAIM_GRANTED, s.claimSnapshot(command.requestId(), command.captureId(), now));
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,
                s.acceptSnapshot(command.requestId(), command.captureId(), "QUJD", "image/jpeg", now + 1));
        var request = s.tick(now + 2);
        assertNotNull(request);
        assertEquals("QUJD", request.imageBase64());
        s.accepted(request, command.requestId());
        s.answer(request, command.requestId(), "fixture answer", "ticket-" + now, now + 3);
        var v=s.view(now+3);assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),"first_visible",now+3));assertTrue(s.receipt(v.serverInstanceId(),v.activationId(),v.turnId(),v.answerVersion(),v.renderReceiptTicket(),"presentation_done",now+4));
    }

    @Test void defaultAndConfiguredCameraWakePersistThroughTwoFollowupsThenNovaSwitchesToVoice() throws Exception {
        for (String wake : new String[]{"데빈", "사진봇"}) {
            var s = state(wake);
            assertTrue(s.input(u("first", 0, true, wake + " 첫 질문"), 0));
            var first = pending(s, 1200, "첫 질문");
            complete(s, first, 1210);
            assertTrue(cameraMode(s, 1213));
            s.input(u("second", 0, true, "두 번째 질문"), 2000);
            var second = pending(s, 3200, "두 번째 질문");
            assertNotEquals(first.captureId(), second.captureId());
            complete(s, second, 3210);
            assertTrue(cameraMode(s, 3213));
            s.input(u("third", 0, true, "세 번째 질문"), 4000);
            var third = pending(s, 5200, "세 번째 질문");
            assertNotEquals(second.captureId(), third.captureId());
            complete(s, third, 5210);
            assertTrue(cameraMode(s, 5213));
            var activation = s.activation();
            assertTrue(s.input(u("voice", 0, true, "노바 다음 음성 질문"), 6000));
            assertFalse(cameraMode(s, 6000));
            assertTrue(s.active());
            assertEquals(activation, s.activation());
            assertEquals("NOVA", s.diagnostics().get("wakeKind"));
            var voice = s.tick(7200);
            assertNotNull(voice);
            assertEquals("다음 음성 질문", voice.question());
            assertNull(voice.imageBase64());
            assertNull(s.pendingCommand(7200, 1));
        }
    }

    @Test void acceptedNovaRetiresPendingCaptureAndUsesItsNewVoiceQuestionWithoutAnImage() throws Exception {
        var s = state("데빈");
        s.input(u("photo", 0, true, "데빈 사진 질문"), 0);
        var command = pending(s, 1200, "사진 질문");
        assertEquals(NovaFocusState.CLAIM_GRANTED, s.claimSnapshot(command.requestId(), command.captureId(), 1210));
        var activation = s.activation();
        s.input(u("voice", 0, true, "노바 음성 질문"), 1300);
        assertNull(s.pendingCommand(1300, 1), "NOVA must retire the camera command immediately");
        assertEquals(NovaFocusState.CLAIM_REJECTED, s.claimSnapshot(command.requestId(), command.captureId(), 1310));
        assertEquals(NovaFocusState.SNAPSHOT_STALE,
                s.acceptSnapshot(command.requestId(), command.captureId(), "QUJD", "image/jpeg", 1310));
        assertFalse(s.failSnapshot(command.requestId(), command.captureId(), "late_failure", 1310));
        assertFalse(cameraMode(s, 1310));
        assertTrue(s.active());
        assertEquals(activation, s.activation());
        var voice = s.tick(2500);
        assertNotNull(voice);
        assertEquals("음성 질문", voice.question());
        assertNull(voice.imageBase64());
        assertTrue(voice.images().isEmpty());
    }

    @Test void novaDiscardsAcceptedButUnpublishedImageAndRejectsItsReplay() throws Exception {
        var s = state("데빈");
        s.input(u("photo", 0, true, "데빈 사진 질문"), 0);
        var command = pending(s, 1200, "사진 질문");
        s.claimSnapshot(command.requestId(), command.captureId(), 1210);
        assertEquals(NovaFocusState.SNAPSHOT_ACCEPTED,
                s.acceptSnapshot(command.requestId(), command.captureId(), "QUJD", "image/jpeg", 1220));
        s.input(u("voice", 0, true, "노바 음성 질문"), 1300);
        assertEquals(NovaFocusState.SNAPSHOT_STALE,
                s.acceptSnapshot(command.requestId(), command.captureId(), "QUJD", "image/jpeg", 1310));
        var request = s.tick(2500);
        assertNotNull(request);
        assertEquals("음성 질문", request.question());
        assertNull(request.imageBase64());
        assertTrue(request.images().isEmpty());
        assertFalse(cameraMode(s, 1310));
    }

    @Test void activeOpenNovaRetiresCaptureAndEntersVoiceFocus() throws Exception {
        var s = state("데빈");
        s.open(0, "fold", "CAMERA");
        s.input(u("photo", 0, true, "사진 질문"), 0);
        var command = pending(s, 1200, "사진 질문");
        s.open(1300, "fold", "NOVA");
        assertNull(s.pendingCommand(1300, 1));
        assertFalse(cameraMode(s, 1300));
        assertTrue(s.active());
        assertEquals("NOVA", s.diagnostics().get("wakeKind"));
        assertEquals(NovaFocusState.CLAIM_REJECTED, s.claimSnapshot(command.requestId(), command.captureId(), 1310));
    }

    @Test void interimStaleAndReplayCannotSwitchCameraModeButFreshFinalCan() throws Exception {
        var s = state("데빈");
        s.input(u("wake", 0, true, "데빈"), 0);
        s.input(u("voice", 2, false, "노바"), 100);
        assertTrue(cameraMode(s, 100));
        s.input(u("voice", 1, true, "노바"), 200);
        assertTrue(cameraMode(s, 200));
        s.input(u("voice", 3, true, "노바"), 300);
        assertFalse(cameraMode(s, 300));
        s.open(400, "fold", "CAMERA");
        assertTrue(cameraMode(s, 400));
        s.input(u("voice", 3, true, "노바"), 500);
        assertTrue(cameraMode(s, 500));
        s.input(u("mention", 0, true, "노바한테 물어볼까"), 600);
        assertTrue(cameraMode(s, 600));
        s.close("fixture_exit");
        assertFalse(cameraMode(s, 700));
    }
}
