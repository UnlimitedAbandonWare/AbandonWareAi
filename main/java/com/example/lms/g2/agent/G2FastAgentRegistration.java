package com.example.lms.g2.agent;

import java.lang.reflect.Method;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.config.BeanFactoryPostProcessor;
import org.springframework.beans.factory.config.ConfigurableListableBeanFactory;
import org.springframework.beans.factory.support.BeanDefinitionRegistry;
import org.springframework.beans.factory.support.RootBeanDefinition;
import org.springframework.stereotype.Component;
import org.springframework.util.ClassUtils;

/** Registers the real optional fast agent; never supplies a replacement for the Devin2 class. */
@Component
public class G2FastAgentRegistration implements BeanFactoryPostProcessor {
    public static final String NAME = "g2-fast-agent";
    private static final String TYPE = "com.example.lms.g2.fast.G2FastAgent";
    private static final Logger log = LoggerFactory.getLogger(G2FastAgentRegistration.class);
    private ConfigurableListableBeanFactory beans;
    private Method handle;

    @Override
    public void postProcessBeanFactory(ConfigurableListableBeanFactory beanFactory) {
        try {
            Class<?> type = ClassUtils.forName(TYPE, beanFactory.getBeanClassLoader());
            Method entry = type.getMethod("handle", String.class);
            String[] names = beanFactory.getBeanNamesForType(type, false, false);
            if (beanFactory.containsBean(NAME)) {
                Class<?> existing = beanFactory.getType(NAME, false);
                if (existing == null || !type.isAssignableFrom(existing)) {
                    log.warn("[AWX][g2-fast-agent] disabled reason=bean-name-conflict");
                    return;
                }
            } else if (names.length == 1) {
                beanFactory.registerAlias(names[0], NAME);
            } else if (names.length == 0 && beanFactory instanceof BeanDefinitionRegistry registry) {
                RootBeanDefinition definition = new RootBeanDefinition(type);
                definition.setAutowireMode(RootBeanDefinition.AUTOWIRE_CONSTRUCTOR);
                definition.setLazyInit(true);
                registry.registerBeanDefinition(NAME, definition);
            } else {
                log.warn("[AWX][g2-fast-agent] disabled reason=ambiguous-or-unavailable-bean");
                return;
            }
            beans = beanFactory;
            handle = entry;
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            log.info("[AWX][g2-fast-agent] disabled reason=class-or-contract-unavailable");
        }
    }

    public boolean isAvailable() {
        return handle != null;
    }

    /** Late binding lets SOL1 compile before the separately owned fast package is delivered. */
    Answer answer(String userInput) throws ReflectiveOperationException {
        if (!isAvailable()) return null;
        Object result = handle.invoke(beans.getBean(NAME), userInput);
        if (result == null || !Boolean.TRUE.equals(result.getClass().getMethod("ok").invoke(result))) return null;
        String content = stringProperty(result, "content");
        if (content == null || content.isBlank()) return null;
        String model = stringProperty(result, "model");
        return new Answer(content, model == null || model.isBlank() ? "unknown" : model);
    }

    private static String stringProperty(Object result, String... names) throws ReflectiveOperationException {
        if (result == null) return null;
        for (String name : names) {
            try {
                Method accessor = result.getClass().getMethod(name);
                if (accessor.getReturnType() == String.class) {
                    String value = (String) accessor.invoke(result);
                    if (value != null && !value.isBlank()) return value;
                }
            } catch (NoSuchMethodException absent) {
                // An unsupported result shape falls through to the existing answer pipeline.
            }
        }
        return null;
    }

    record Answer(String content, String model) {
        @Override public String toString() { return "G2FastAnswer[redacted]"; }
    }
}
