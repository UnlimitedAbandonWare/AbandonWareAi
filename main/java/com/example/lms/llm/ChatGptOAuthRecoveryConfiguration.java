package com.example.lms.llm;

import com.example.lms.service.ChatGptOAuthCliLoginFlow;
import com.example.lms.service.ChatGptOAuthCliLoginFlow.ApprovedManagementBinding;
import com.example.lms.service.ChatGptOAuthCliLoginFlow.ReviewedInstallation;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.ExistingLoginFlow;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import java.nio.file.Path;
import java.util.Map;

/**
 * Desktop renewal is available only with an explicitly reviewed server installation.
 * Browser requests cannot supply the reviewed installation or owner-binding values;
 * they must already exist as server-side configuration.
 */
@Configuration(proxyBeanMethods=false)
public class ChatGptOAuthRecoveryConfiguration {
    @Bean
    @ConditionalOnMissingBean(ApprovedManagementBinding.class)
    @ConditionalOnProperty(name="chatgpt.oauth.recovery.enabled", havingValue="true")
    ApprovedManagementBinding reviewedDesktopOAuthManagementBinding(
            @Value("${chatgpt.oauth.owner-hash:}") String ownerHash,
            @Value("${chatgpt.oauth.recovery.root:.}") String root,
            @Value("${chatgpt.oauth.recovery.python:}") String python,
            @Value("${chatgpt.oauth.recovery.python-sha256:}") String pythonSha256,
            @Value("${chatgpt.oauth.recovery.cli-sha256:}") String cliSha256,
            @Value("${chatgpt.oauth.recovery.redaction-sha256:}") String redactionSha256) {
        try {
            var installation = new ReviewedInstallation(Path.of(root).toAbsolutePath(), Path.of(python),
                    pythonSha256, cliSha256, redactionSha256);
            return new ApprovedManagementBinding(installation, ownerHash);
        } catch (IllegalArgumentException | IllegalStateException invalid) {
            return null;
        }
    }

    @Bean(destroyMethod="close")
    @ConditionalOnMissingBean(ExistingLoginFlow.class)
    ChatGptOAuthCliLoginFlow chatGptOAuthRecoveryFlow(ObjectProvider<ApprovedManagementBinding> approved,
            ChatGptOAuthRegistration registration,ObjectMapper mapper) {
        ObjectMapper strict=mapper.copy().enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
        return ChatGptOAuthCliLoginFlow.createIfApproved(approved.getIfAvailable(),registration::isRegisteredOwner,
                registration::recoveryStoreMatches,bytes->strict.readValue(bytes,Map.class)).orElse(null);
    }
}
