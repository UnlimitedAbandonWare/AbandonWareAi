package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class NovaGuestDemoTest {
    @Test void guestGenerationUsesTheRealAdmissionContractWithoutPersistentStorage()throws Exception {
        var clock=mock(java.time.Clock.class);when(clock.millis()).thenReturn(0L);
        var history=mock(NovaFocusHistoryService.class);var answer=mock(NovaFocusAnswer.class);
        when(answer.answerResult(any(),any(),any(),any(),any(),any(),any(),any())).thenReturn(new NovaFocusAnswer.Result("synthetic guest answer",null));
        @SuppressWarnings("unchecked") var answers=(ObjectProvider<NovaFocusAnswer>)mock(ObjectProvider.class);when(answers.getIfAvailable()).thenReturn(answer);
        var admission=spy(new PublicChatAdmissionGuard());String owner="guest:00000000-0000-4000-8000-000000000001";
        try(var focus=new NovaFocusService(history,answers,admission,clock)){
            focus.attach(owner,"guest-demo","guest-assist",1);focus.open(owner,"guest-assist",1,"lens");focus.input(owner,"guest-assist",1,"request-real-guard","synthetic");
            when(clock.millis()).thenReturn(1300L);focus.maintain();
            for(int i=0;i<100&&focus.view(owner,"guest-assist",1).answerText().isEmpty();i++)Thread.sleep(10);
            assertEquals("synthetic guest answer",focus.view(owner,"guest-assist",1).answerText());
            verify(admission).tryAcquire(argThat(value->value.matches("[a-f0-9]{64}")));verifyNoInteractions(history);
        }
    }
    @Test void guestAttachNeverReadsOrRecoversPersistentOwnerProfile() {
        var history = mock(NovaFocusHistoryService.class);
        when(history.settings(anyString(), anyString())).thenReturn(
            new NovaFocusHistoryService.Settings(0, NovaFocusSettings.defaults()));
        @SuppressWarnings("unchecked") var answers = (ObjectProvider<NovaFocusAnswer>) mock(ObjectProvider.class);
        try (var focus = new NovaFocusService(history, answers, mock(PublicChatAdmissionGuard.class))) {
            focus.attach("guest:00000000-0000-4000-8000-000000000001", "guest-demo", "guest-assist", 1);
            assertNotNull(focus.view("guest:00000000-0000-4000-8000-000000000001", "guest-assist", 1));
            verifyNoInteractions(history);
        }
    }
}
