package com.example.lms.llm;

import com.example.lms.service.ChatGptOAuthCliLoginFlow;
import com.example.lms.service.ChatGptOAuthCliLoginFlow.ApprovedManagementBinding;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.ExistingLoginFlow;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.boot.autoconfigure.condition.ConditionalOnBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import java.util.Map;

/** No binding provider is supplied: default contains no execution bean and grants no new capability. */
@Configuration(proxyBeanMethods=false)
public class ChatGptOAuthRecoveryConfiguration {
    @Bean(destroyMethod="close")
    @ConditionalOnBean(ApprovedManagementBinding.class)
    @ConditionalOnMissingBean(ExistingLoginFlow.class)
    ChatGptOAuthCliLoginFlow chatGptOAuthRecoveryFlow(ObjectProvider<ApprovedManagementBinding> approved,
            ChatGptOAuthRegistration registration,ObjectMapper mapper) {
        ObjectMapper strict=mapper.copy().enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
        return ChatGptOAuthCliLoginFlow.createIfApproved(approved.getIfAvailable(),registration::isRegisteredOwner,
                registration::recoveryStoreMatches,bytes->strict.readValue(bytes,Map.class)).orElse(null);
    }
}
