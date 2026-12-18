package com.example.lms.service.verification;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class BareLinkClaimsTest {
    private static final String ADDRESS = "https://archive.example/spec/encoding?rev=8";
    @AfterEach void clearTrace() { TraceStore.clear(); }

    @Test void verifiesUnchangedDocumentLocationOnce() { check(true); }
    @Test void rejectsAnExplicitlyUnsupportedLocation() { check(false); }

    @Test void partialMatchesAndExtraClaimsDoNotQualify() {
        assertFalse(ClaimVerifierService.isExactSourceLink(ADDRESS + "0", ADDRESS));
        assertFalse(ClaimVerifierService.isExactSourceLink("X" + ADDRESS, ADDRESS));
        assertFalse(ClaimVerifierService.isExactSourceLink(ADDRESS, ADDRESS + " other facts"));
        assertFalse(ClaimVerifierService.isExactSourceLink(null, ADDRESS));
        assertFalse(ClaimVerifierService.isExactSourceLink(ADDRESS, "encoding"));
    }

    private void check(boolean supported) {
        var calls = new AtomicInteger();
        var judge = new ClaimVerifierService(new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                var prompt = ((UserMessage) messages.get(messages.size() - 1)).singleText();
                calls.incrementAndGet();
                assertTrue(prompt.contains("CLAIMS:") && prompt.contains("CONTEXT:"));
                assertTrue(prompt.indexOf(ADDRESS) != prompt.lastIndexOf(ADDRESS));
                return ChatResponse.builder().aiMessage(AiMessage.from(
                        "{\"verdicts\":[" + supported + "]}")).build();
            }
        }, null);
        var result = judge.verifyClaims("Source " + ADDRESS + "\nEncoding specifications.", ADDRESS, "offline");
        assertEquals(1, calls.get());
        assertTrue(result.outcomeKnown());
        assertEquals(supported, result.acceptedForMemory());
        if (supported) assertEquals(ADDRESS, result.verifiedAnswer());
    }
}
