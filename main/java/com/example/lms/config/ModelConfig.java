package com.example.lms.config;

import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.openai.OpenAiChatModel;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.env.Environment;
import java.time.Duration;



/**
 * Configure the default {@link ChatModel} used by the application.  This
 * The legacy configuration supports the default OpenAI route and a configured local endpoint.
 *
 * The configuration reads the appropriate base URL, API key and model name
 * from the {@code llm.<provider>.*} namespace.  These values are defined in
 * {@code application.yml} and can be overridden via environment variables.
 */
// Disabled by default: canonical ChatModel beans live in LlmConfig.
@Configuration
@ConditionalOnProperty(name = "legacy.model-config.enabled", havingValue = "true")
public class ModelConfig {

  /**
   * Construct a {@link ChatModel} using the provider specified by
   * {@code llm.provider}.
   *
   * @param env Spring environment for property lookup
   * @return a configured {@link ChatModel}
   */
  @Bean
  public ChatModel chatModel(Environment env) {
    String provider = env.getProperty("llm.provider", "openai");
    // Resolve generic llm properties first
    String baseUrl = env.getProperty("llm.base-url");
    String apiKey  = env.getProperty("llm.api-key");
    String model   = env.getProperty("llm.chat-model");
    if (com.example.lms.llm.OpenAiCompatBaseUrl.isRetiredGroq(null, provider, baseUrl))
      throw new IllegalArgumentException("provider_retired");
    boolean localProvider = provider != null && provider.equalsIgnoreCase("local");
    if (localProvider) {
      String selectedApiKey = usableLocalKeyOrDefault(apiKey);
      return OpenAiChatModel.builder()
          .baseUrl(baseUrl)
          .apiKey(selectedApiKey)
          .modelName(model)
          .timeout(Duration.ofSeconds(30))
          .build();
    }
    // Fallback: OpenAI configuration.  If generic llm properties are blank
    // attempt to resolve provider specific openai.* values.
    String openBaseUrl = (baseUrl != null && !baseUrl.isBlank())
            ? baseUrl
            : env.getProperty("openai.api.url", "${llm.base-url}");
    if (com.example.lms.llm.OpenAiCompatBaseUrl.isRetiredGroq(null, provider, openBaseUrl))
      throw new IllegalArgumentException("provider_retired");
    String openApiKey  = usableExternalKey(apiKey);
    if (openApiKey == null) {
      openApiKey = usableExternalKey(env.getProperty("openai.api.key"));
    }
    String openModel   = (model != null && !model.isBlank())
            ? model
            : env.getProperty("openai.chat.model.default");
    return OpenAiChatModel.builder()
        .baseUrl(openBaseUrl)
        .apiKey(openApiKey)
        .modelName(openModel)
        .timeout(Duration.ofSeconds(30))
        .build();
  }

  private static String usableExternalKey(String apiKey) {
    return ConfigValueGuards.isMissing(apiKey) ? null : apiKey.trim();
  }

  private static String usableLocalKeyOrDefault(String apiKey) {
    return ConfigValueGuards.isMissingLocalOpenAiCompatKey(apiKey) ? "ollama" : apiKey.trim();
  }
}
