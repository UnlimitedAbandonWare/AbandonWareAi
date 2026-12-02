package com.example.lms.service;

import com.example.lms.entity.CurrentModel;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.repository.CurrentModelRepository;
import com.example.lms.repository.ModelEntityRepository;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.util.List;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ModelSettingsGlobalDefaultFocusedTest {
    @Test void globalModelSaveProjectsOnlyAvailableRoutesToTheChatSettingsStore() {
        var current = mock(CurrentModelRepository.class);
        var settings = mock(SettingsService.class);
        var oauth = mock(ChatGptOAuthRegistration.class);
        var service = new ModelSettingsService(mock(ModelEntityRepository.class), current, settings, oauth);
        String sol = "chatgpt-oauth:gpt-6.2-sol";
        when(oauth.models((String) null)).thenReturn(List.of(), List.of("gpt-5.6-luna", "gpt-6.2-sol"));
        when(current.findById(1L)).thenReturn(Optional.empty());

        assertThrows(IllegalArgumentException.class, () -> service.changeCurrentModel(sol));
        verifyNoInteractions(settings, current);
        service.changeCurrentModel("chatgpt-oauth:gpt-5.6-luna");

        var selection = ArgumentCaptor.forClass(CurrentModel.class);
        verify(current).save(selection.capture());
        assertEquals(sol, selection.getValue().getModelId());
        verify(settings).saveAllSettings(Map.of(SettingsService.KEY_OPENAI_MODEL, sol));
    }
}
