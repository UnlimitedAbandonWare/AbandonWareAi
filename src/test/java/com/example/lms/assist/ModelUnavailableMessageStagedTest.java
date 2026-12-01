package com.example.lms.assist;

import com.example.lms.api.ChatApiController;
import com.example.lms.llm.ModelSelectionException;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Staged RED->GREEN: all-providers-demoted (model_unavailable) must surface a
 * short Korean user-facing line plus the existing error code on /chat and on
 * the display conversate reply classification.
 */
class ModelUnavailableMessageStagedTest {

    @Test
    void modelSelectionExceptionExposesKoreanUserMessage() throws Exception {
        var m = ModelSelectionException.class.getDeclaredMethod("userMessage");
        String msg = (String) m.invoke(new ModelSelectionException("model_unavailable"));
        assertNotNull(msg);
        assertTrue(msg.contains("다시 시도"), "korean retry line expected, got: " + msg);
    }

    @SuppressWarnings("unchecked")
    private static ChatApiController bareController() throws Exception {
        var f = sun.misc.Unsafe.class.getDeclaredField("theUnsafe");
        f.setAccessible(true);
        var unsafe = (sun.misc.Unsafe) f.get(null);
        return (ChatApiController) unsafe.allocateInstance(ChatApiController.class);
    }

    @Test
    void chatErrorBodyCarriesKoreanMessageAndCode() throws Exception {
        var controller = bareController();
        var res = controller.modelSelectionUnavailable(new ModelSelectionException("model_unavailable"));
        assertEquals(503, res.getStatusCode().value());
        var body = res.getBody();
        assertNotNull(body);
        assertEquals("model_unavailable", body.get("reasonCode"));
        String message = String.valueOf(body.getOrDefault("message", ""));
        assertTrue(message.contains("다시 시도"), "korean message field expected, got: " + message);
    }

    @Test
    void displayClassifiesModelUnavailableAsConnectivity() {
        assertEquals("MODEL_UNAVAILABLE",
                ConversateLocalCardGenerator.classify(new ModelSelectionException("model_unavailable")));
    }

    @Test
    void nonStreamContentCarriesKoreanLineAndCode() throws Exception {
        var m = ModelSelectionException.class.getDeclaredMethod("userMessage");
        String msg = (String) m.invoke(new ModelSelectionException("rate_limited"));
        assertTrue(msg.contains("다시"), "korean user line expected, got: " + msg);
    }

    /** Standalone harness (no junit-platform-launcher in cache): runs same checks. */
    public static void main(String[] args) {
        var t = new ModelUnavailableMessageStagedTest();
        int fails = 0;
        String[] names = {"modelSelectionExceptionExposesKoreanUserMessage",
                "chatErrorBodyCarriesKoreanMessageAndCode",
                "displayClassifiesModelUnavailableAsConnectivity",
                "nonStreamContentCarriesKoreanLineAndCode"};
        Runnable[] runs = {() -> {
                try { t.modelSelectionExceptionExposesKoreanUserMessage(); }
                catch (Exception e) { throw new RuntimeException(e); }
            },
            () -> {
                try { t.chatErrorBodyCarriesKoreanMessageAndCode(); }
                catch (Exception e) { throw new RuntimeException(e); }
            },
            t::displayClassifiesModelUnavailableAsConnectivity,
            () -> {
                try { t.nonStreamContentCarriesKoreanLineAndCode(); }
                catch (Exception e) { throw new RuntimeException(e); }
            }};
        for (int i = 0; i < runs.length; i++) {
            try { runs[i].run(); System.out.println("PASS " + names[i]); }
            catch (Throwable e) { fails++; System.out.println("FAIL " + names[i] + " :: " + e); }
        }
        System.out.println("RESULT fails=" + fails + " of " + runs.length);
        System.exit(fails == 0 ? 0 : 1);
    }
}
