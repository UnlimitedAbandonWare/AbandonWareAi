package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.SystemMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.util.List;
import java.util.function.Supplier;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Executes the real instruction renderer and final message assembler with a fake model. */
class ChatWorkflowPolicy1219MessagesTest {
    @Test
    void jsonContractReachesFakeModelWithoutOptionalLengthSections() throws Exception {
        String question = "Return JSON only.";
        var context = ChatWorkflowPolicy1219RedTest.apply(PromptContext.builder()
                .userQuery(question).verbosityHint("ultra").minWordCount(1000)
                .targetTokenBudgetOut(5000).sectionSpec(List.of("요약", "근거", "다음 단계"))
                .fileContext("The verified count is 7 [D1].").build(), question);
        var builder = new StandardPromptBuilder();
        String instructions = builder.buildInstructions(context);
        var messages = ChatPromptMessageStep.assemble(new ChatPromptMessageStep.Input(context,
                ChatRequestDto.builder().message(question).build(), instructions,
                "[D1] The verified count is 7.", "", List::of, null,
                () -> UserMessage.from(question)), builder, null, "privacy").messages();
        assertFalse(instructions.contains("OPTIONAL SECTION OUTLINE"));
        assertFalse(instructions.contains("OUTPUT LENGTH POLICY"));
        assertTrue(instructions.contains("Respect evidence and uncertainty requirements"));
        assertTrue(messages.stream().anyMatch(m -> m instanceof SystemMessage s && s.text().contains("[D1]")));
        assertEquals(question, ((UserMessage) messages.get(messages.size() - 1)).singleText());
        ChatModel model = mock(ChatModel.class);
        when(model.chat(messages)).thenReturn(ChatResponse.builder().aiMessage(AiMessage.from("{\"count\":7}")).build());
        assertEquals("{\"count\":7}", model.chat(messages).aiMessage().text());
        verify(model).chat(messages);
    }

    @Test
    void suppressionSuppliersStopAtFirstApplicableReason() throws Exception {
        MethodAccess.first(() -> "exact_output_contract", () -> fail("late supplier evaluated"));
    }

    private static final class MethodAccess {
        @SafeVarargs
        static String first(Supplier<String>... suppliers) throws Exception {
            var method = Class.forName("com.example.lms.service.ChatWorkflowExpansionPolicy")
                    .getDeclaredMethod("first", Supplier[].class);
            method.setAccessible(true);
            String reason = (String) method.invoke(null, (Object) suppliers);
            assertEquals("exact_output_contract", reason);
            return reason;
        }
    }
}
