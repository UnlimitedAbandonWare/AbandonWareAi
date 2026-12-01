package com.example.lms.toolbelt;

import com.example.lms.config.LlmConfig;
import com.example.lms.guard.KeyResolver;
import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.llm.OpenAiModelParamMatrix;
import com.example.lms.llm.OpenAiTokenParamCompat;
import com.example.lms.search.TraceStore;
import com.example.lms.test.SecretFixtures;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.openai.OpenAiChatModel;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.support.BeanDefinitionRegistry;
import org.springframework.boot.context.properties.ConfigurationPropertiesBindingPostProcessor;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Offline characterization of a known primary-model initialization gap.
 * Calls the real primary factory, but never chat(), a provider, or a server.
 * A passing characterization does not claim the production gap is repaired.
 */
class Neo4jApiMatrixInitializationProbeTest {
    private static final String BASE = "https://api.openai.com/v1";
    private static final String MODEL = "gpt-6-astra";
    private static final String PREFIX = "llm.openai.param-matrix.";
    private static final String SCOPE = PREFIX + "by-base-url[api.openai.com].";
    private OpenAiModelParamMatrix previousMatrix;

    @BeforeEach
    void isolateStaticBridge() {
        previousMatrix = (OpenAiModelParamMatrix) ReflectionTestUtils.getField(
                OpenAiTokenParamCompat.class, "MATRIX");
        OpenAiTokenParamCompat.registerMatrix(null);
    }

    @AfterEach
    void restoreStaticBridge() {
        OpenAiTokenParamCompat.registerMatrix(previousMatrix);
        TraceStore.clear();
    }

    @Test
    void endpointExactRuleBindsAndReachesAnEarlyInitializedPrimary() {
        Snapshot result = construct(true, true, false);
        assertTrue(result.dottedEndpointBound());
        assertEquals("max_completion_tokens", result.boundTokenKey());
        assertNull(result.legacyCap());
        assertEquals(Integer.valueOf(512), result.completionCap());
    }

    @Test
    void globalModelRuleDoesNotDisplaceTheExistingEndpointDefault() {
        Snapshot result = construct(true, false, false);
        assertTrue(result.dottedEndpointBound());
        assertEquals("max_tokens", result.boundTokenKey());
        assertEquals(Integer.valueOf(512), result.legacyCap());
        assertNull(result.completionCap());
    }

    @Test
    void lateMatrixRegistrationLeavesThePrimaryWithFrozenLegacyParameters() {
        Snapshot result = construct(false, true, false);
        assertEquals("max_completion_tokens", result.boundTokenKey());
        // Known defect: subsequent bridge registration cannot rebuild this model.
        assertEquals(Integer.valueOf(512), result.legacyCap());
        assertNull(result.completionCap());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void aDependencyInTheFixtureMakesDefinitionOrderIrrelevant(boolean matrixFirst) {
        Snapshot result = construct(matrixFirst, true, true);
        assertEquals("max_completion_tokens", result.boundTokenKey());
        assertNull(result.legacyCap());
        assertEquals(Integer.valueOf(512), result.completionCap());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void realSpringManagedPrimaryAlsoDependsOnMatrixInitializationOrder(boolean matrixFirst) {
        Snapshot result = realConfiguration(matrixFirst, false);
        assertTrue(result.dottedEndpointBound());
        assertEquals("max_completion_tokens", result.boundTokenKey());
        if (matrixFirst) {
            assertNull(result.legacyCap());
            assertEquals(Integer.valueOf(512), result.completionCap());
        } else {
            assertEquals(Integer.valueOf(512), result.legacyCap());
            assertNull(result.completionCap());
        }
    }

    @Test
    void explicitDependencyRepairsTheRealPrimaryBeanUnderLateMatrixDefinition() {
        Snapshot result = realConfiguration(false, true);
        assertNull(result.legacyCap());
        assertEquals(Integer.valueOf(512), result.completionCap());
    }

    private static Snapshot realConfiguration(boolean matrixFirst, boolean dependency) {
        MockEnvironment environment = new MockEnvironment()
                .withProperty("llm.base-url", BASE)
                .withProperty("llm.chat-model", MODEL)
                .withProperty("llm.chat.temperature", "0.2")
                .withProperty("llm.max-tokens", "512")
                .withProperty(SCOPE + "token-param-default", "max_tokens")
                .withProperty(SCOPE + "by-model[" + MODEL + "]", "max_completion_tokens");
        try (AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext()) {
            context.setEnvironment(environment);
            context.registerBean("fixtureKeyResolver", KeyResolver.class,
                    Neo4jApiMatrixInitializationProbeTest::fixtureKeys);
            context.registerBean(ModelRuntimeHealthTracker.class);
            context.register(OpenAiModelParamMatrix.class, LlmConfig.class);
            context.addBeanFactoryPostProcessor(factory -> {
                String matrixName = "openAiModelParamMatrix";
                if (!matrixFirst) {
                    var definition = factory.getBeanDefinition(matrixName);
                    BeanDefinitionRegistry registry = (BeanDefinitionRegistry) factory;
                    registry.removeBeanDefinition(matrixName);
                    registry.registerBeanDefinition(matrixName, definition);
                }
                if (dependency) factory.getBeanDefinition("chatModel").setDependsOn(matrixName);
            });
            context.refresh();
            OpenAiChatModel model = assertInstanceOf(OpenAiChatModel.class,
                    context.getBean("chatModel", ChatModel.class));
            var parameters = model.defaultRequestParameters();
            assertEquals(MODEL, parameters.modelName());
            assertEquals(Double.valueOf(0.2), parameters.temperature());
            OpenAiModelParamMatrix bound = context.getBean(OpenAiModelParamMatrix.class);
            Snapshot result = new Snapshot(bound.getByBaseUrl().containsKey("api.openai.com"),
                    bound.tokenParamKey(MODEL, BASE), parameters.maxOutputTokens(),
                    parameters.maxCompletionTokens());
            System.out.printf("realConfiguration matrixFirst=%s dependency=%s "
                            + "boundKey=%s legacyCap=%s completionCap=%s%n",
                    matrixFirst, dependency, result.boundTokenKey(), result.legacyCap(),
                    result.completionCap());
            return result;
        }
    }

    private static Snapshot construct(boolean matrixFirst, boolean endpointExact,
                                      boolean forceDependency) {
        MockEnvironment environment = new MockEnvironment()
                .withProperty(SCOPE + "token-param-default", "max_tokens")
                .withProperty(endpointExact ? SCOPE + "by-model[" + MODEL + "]"
                                : PREFIX + "by-model[" + MODEL + "]",
                        "max_completion_tokens");
        try (AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext()) {
            context.setEnvironment(environment);
            ConfigurationPropertiesBindingPostProcessor.register(context);
            Runnable matrix = () -> context.registerBean("matrix", OpenAiModelParamMatrix.class);
            Runnable primary = () -> context.registerBean("primaryModel", ChatModel.class, () -> {
                if (forceDependency) context.getBean("matrix", OpenAiModelParamMatrix.class);
                return primary();
            });
            if (matrixFirst) { matrix.run(); primary.run(); }
            else { primary.run(); matrix.run(); }
            context.refresh();
            OpenAiModelParamMatrix bound = context.getBean("matrix", OpenAiModelParamMatrix.class);
            OpenAiChatModel model = assertInstanceOf(OpenAiChatModel.class,
                    context.getBean("primaryModel", ChatModel.class));
            var parameters = model.defaultRequestParameters();
            assertEquals(MODEL, parameters.modelName());
            assertEquals(Double.valueOf(0.2), parameters.temperature());
            Snapshot result = new Snapshot(bound.getByBaseUrl().containsKey("api.openai.com"),
                    bound.tokenParamKey(MODEL, BASE), parameters.maxOutputTokens(),
                    parameters.maxCompletionTokens());
            System.out.printf("matrixProbe matrixFirst=%s endpointExact=%s dependency=%s "
                            + "boundKey=%s legacyCap=%s completionCap=%s%n",
                    matrixFirst, endpointExact, forceDependency, result.boundTokenKey(),
                    result.legacyCap(), result.completionCap());
            return result;
        }
    }

    private static ChatModel primary() {
        return new LlmConfig().chatModel(BASE, fixtureKeys(), MODEL, 0.2, 12L, 512, 0,
                new ModelRuntimeHealthTracker());
    }

    private static KeyResolver fixtureKeys() {
        return new KeyResolver(new MockEnvironment()) {
            @Override public String resolveLocalApiKeyStrict() { return SecretFixtures.openAiKey(); }
        };
    }

    private record Snapshot(boolean dottedEndpointBound, String boundTokenKey,
                            Integer legacyCap, Integer completionCap) {}
}
