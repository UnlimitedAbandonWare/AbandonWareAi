package com.example.lms.web;

import com.example.lms.entity.CurrentModel;
import com.example.lms.entity.ModelEntity;
import com.example.lms.llm.DynamicChatModelFactory;
import com.example.lms.repository.CurrentModelRepository;
import com.example.lms.repository.ModelEntityRepository;
import com.example.lms.service.ModelSettingsService;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.ui.ExtendedModelMap;
import org.springframework.ui.Model;

import java.util.List;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class PageControllerTest {

    private static PageController controller(
            ModelEntityRepository modelRepo,
            CurrentModelRepository currentRepo,
            ModelSettingsService modelSettingsService,
            DynamicChatModelFactory warmupFactory) {
        PageController controller = new PageController(modelRepo, currentRepo, modelSettingsService);
        ReflectionTestUtils.setField(controller, "llmProvider", "ollama");
        ReflectionTestUtils.setField(controller, "uiDefaultModel", "gemma4:26b");
        ReflectionTestUtils.setField(controller, "backendDefaultModel", "gemma4:26b");
        ReflectionTestUtils.setField(controller, "localChatModel", "gemma4:26b");
        ReflectionTestUtils.setField(controller, "localChatModels", "gemma4:26b");
        ReflectionTestUtils.setField(controller, "allowRemoteModelSelection", false);
        ReflectionTestUtils.setField(controller, "dynamicChatModelFactory", warmupFactory);
        return controller;
    }

    @Test
    void chatUiAndModelSettingsPreserveSelectedGlobalOAuthModelUnderLocalDefaultProvider() {
        ModelEntityRepository modelRepo = mock(ModelEntityRepository.class);
        CurrentModelRepository currentRepo = mock(CurrentModelRepository.class);
        ModelSettingsService settingsService = mock(ModelSettingsService.class);
        DynamicChatModelFactory warmupFactory = mock(DynamicChatModelFactory.class);

        ModelEntity local = new ModelEntity();
        local.setModelId("gemma4:26b");
        local.setOwner("ollama");
        when(modelRepo.findAll()).thenReturn(List.of(local));

        CurrentModel current = new CurrentModel();
        current.setModelId("chatgpt-oauth:gpt-6.2-sol");
        when(currentRepo.findById(1L)).thenReturn(Optional.of(current));
        when(settingsService.globalOAuthModels()).thenReturn(List.of("chatgpt-oauth:gpt-6.2-sol"));

        PageController controller = controller(modelRepo, currentRepo, settingsService, warmupFactory);

        Model chatModel = new ExtendedModelMap();
        assertEquals("chat-ui", controller.chatUi(chatModel, null));
        assertEquals("chatgpt-oauth:gpt-6.2-sol", chatModel.getAttribute("currentModel"));
        @SuppressWarnings("unchecked")
        List<ModelEntity> chatModels = (List<ModelEntity>) chatModel.getAttribute("models");
        assertTrue(chatModels.stream().anyMatch(m -> "chatgpt-oauth:gpt-6.2-sol".equals(m.getModelId())));
        verify(warmupFactory).requestModelWarmup("chatgpt-oauth:gpt-6.2-sol");

        Model settingsModel = new ExtendedModelMap();
        assertEquals("model-settings", controller.showModelSettings(settingsModel));
        assertEquals("chatgpt-oauth:gpt-6.2-sol", settingsModel.getAttribute("currentModel"));
    }

    @Test
    void nonOAuthRemoteModelRemainsRejectedWhenRemoteSelectionIsDisabled() {
        ModelEntityRepository modelRepo = mock(ModelEntityRepository.class);
        CurrentModelRepository currentRepo = mock(CurrentModelRepository.class);
        ModelSettingsService settingsService = mock(ModelSettingsService.class);
        DynamicChatModelFactory warmupFactory = mock(DynamicChatModelFactory.class);

        ModelEntity local = new ModelEntity();
        local.setModelId("gemma4:26b");
        local.setOwner("ollama");
        when(modelRepo.findAll()).thenReturn(List.of(local));

        CurrentModel current = new CurrentModel();
        current.setModelId("gpt-4o");
        when(currentRepo.findById(1L)).thenReturn(Optional.of(current));
        when(settingsService.globalOAuthModels()).thenReturn(List.of("chatgpt-oauth:gpt-6.2-sol"));

        PageController controller = controller(modelRepo, currentRepo, settingsService, warmupFactory);

        Model chatModel = new ExtendedModelMap();
        assertEquals("chat-ui", controller.chatUi(chatModel, null));
        assertEquals("gemma4:26b", chatModel.getAttribute("currentModel"));
        verify(warmupFactory).requestModelWarmup("gemma4:26b");
    }
}
