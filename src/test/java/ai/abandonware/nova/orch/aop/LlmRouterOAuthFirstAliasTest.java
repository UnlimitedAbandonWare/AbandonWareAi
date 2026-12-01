package ai.abandonware.nova.orch.aop;

import ai.abandonware.nova.config.LlmRouterProperties;
import ai.abandonware.nova.config.NovaModelGuardProperties;
import ai.abandonware.nova.orch.router.LlmRouterBandit;
import dev.langchain4j.model.chat.ChatModel;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import java.lang.reflect.Method;
import java.util.List;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

class LlmRouterOAuthFirstAliasTest {
    private static final Class<?> CALL_ARGS;
    static {
        try {
            CALL_ARGS = Class.forName("ai.abandonware.nova.orch.aop.LlmRouterAspect$CallArgs");
        } catch (ClassNotFoundException e) {
            throw new ExceptionInInitializerError(e);
        }
    }

    private static LlmRouterBandit.Selected sel(String key, String provider, String name) {
        var cfg = new LlmRouterProperties.ModelConfig();
        cfg.setEnabled(true); cfg.setProvider(provider); cfg.setName(name);
        cfg.setBaseUrl("https://api.openai.com/v1");
        return new LlmRouterBandit.Selected(key, cfg);
    }

    private static ChatModel invokeAlias(LlmRouterAspect aspect, LlmRouterBandit.Selected sel) throws Exception {
        var ctor = CALL_ARGS.getDeclaredConstructor(String.class, Double.class, Double.class,
                Double.class, Double.class, Integer.class, int.class, Integer.class);
        ctor.setAccessible(true);
        Object ca = ctor.newInstance("llmrouter.openai-economy", 0.0, null, null, null, 512, 30, 0);
        Method method = LlmRouterAspect.class.getDeclaredMethod("oauthFirstAliasModel",
                LlmRouterBandit.Selected.class, CALL_ARGS);
        method.setAccessible(true);
        return (ChatModel) method.invoke(aspect, sel, ca);
    }

    @Test void aliasRouteRedirectsToOAuthWhenCatalogCarriesSlug() throws Exception {
        var aspect = new LlmRouterAspect(new MockEnvironment(), new LlmRouterProperties(),
                mock(LlmRouterBandit.class), new NovaModelGuardProperties(), null, null, null, null);
        var oauth = mock(com.example.lms.llm.ChatGptOAuthRegistration.class);
        when(oauth.models(any())).thenReturn(List.of("gpt-5.6-luna"));
        var model = mock(ChatModel.class);
        when(oauth.modelFor(eq("chatgpt-oauth:gpt-5.6-luna"), anyLong())).thenReturn(model);
        org.springframework.test.util.ReflectionTestUtils.setField(aspect, "chatGptOAuth", oauth);
        assertThat(invokeAlias(aspect, sel("openai-economy", "openai", "gpt-5.6-luna")))
                .isSameAs(model);
    }

    @Test void aliasRouteFallsThroughWhenSlugMissingOrProviderNotOpenAi() throws Exception {
        var aspect = new LlmRouterAspect(new MockEnvironment(), new LlmRouterProperties(),
                mock(LlmRouterBandit.class), new NovaModelGuardProperties(), null, null, null, null);
        var oauth = mock(com.example.lms.llm.ChatGptOAuthRegistration.class);
        when(oauth.models(any())).thenReturn(List.of("gpt-5.6-terra"));
        org.springframework.test.util.ReflectionTestUtils.setField(aspect, "chatGptOAuth", oauth);
        assertThat(invokeAlias(aspect, sel("openai-economy", "openai", "gpt-5.6-luna"))).isNull();
        assertThat(invokeAlias(aspect, sel("openai-economy", "groq", "gpt-5.6-luna"))).isNull();
        assertThat(invokeAlias(aspect, sel("api3", "openai", "gpt-5.6-terra"))).isNull();
    }
}
