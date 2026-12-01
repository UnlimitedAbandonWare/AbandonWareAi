// 野껋럥以? src/main/java/com/example/lms/service/SettingsService.java
package com.example.lms.service;

import com.example.lms.domain.ConfigurationSetting;
import com.example.lms.repository.ConfigurationSettingRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.stream.Collectors;
import org.slf4j.LoggerFactory;
import org.slf4j.Logger;
import org.springframework.cache.annotation.CacheEvict;
import org.springframework.cache.annotation.Cacheable;




/**
 * ?袁⑸열 Key-Value ??쇱젟 ???關??
 *  ?? ??μ뵬 ????: save(key, value)
 *  ?? ??⑦겣 ????: saveAllSettings(Map) ?爰용? ?⑥눊援???已??紐낆넎??saveAll(Map) ?곕떽?
 *  ?? ?袁⑷퍥 鈺곌퀬??: getAllSettings()
 */
@Service
@RequiredArgsConstructor
public class SettingsService {
    private static final Logger log = LoggerFactory.getLogger(SettingsService.class);

    private final ConfigurationSettingRepository settingRepo;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.example.lms.config.ChatDefaultsProperties chatDefaults;

    /** Only persisted administrator values; configured factory fallbacks are not DB overrides. */
    @Transactional(readOnly = true)
    public Map<String, Object> getChatAdminOverrides() {
        Map<String, Object> result = new java.util.LinkedHashMap<>();
        Map<String, String> names = Map.of(KEY_OPENAI_MODEL, "model", KEY_TEMPERATURE, "temperature",
                KEY_TOP_P, "topP", KEY_FREQUENCY_PENALTY, "frequencyPenalty", KEY_PRESENCE_PENALTY, "presencePenalty",
                KEY_EXECUTION_MODE, "executionMode");
        for (var row : settingRepo.findAll()) {
            String key = names.get(row.getSettingKey());
            if (key == null || row.getSettingValue() == null) continue;
            boolean textSetting = "model".equals(key) || "executionMode".equals(key);
            if (!textSetting && numericValidationError(Map.of(row.getSettingKey(), row.getSettingValue())) != null) continue;
            Object value = textSetting ? row.getSettingValue() : Double.valueOf(row.getSettingValue());
            if ("model".equals(key)) value = normalizeRetiredDefaultModel((String) value, factoryChatModel());
            try { result.putAll(ChatPreferenceService.validate(Map.of(key, value))); }
            catch (IllegalArgumentException invalid) { log.warn("Stored chat default invalid key={}; inherited", key); }
        }
        return Map.copyOf(result);
    }

    /* ?????????? Key ?怨몃땾 (?뚢뫂?껅에?살쑎?癒?퐣 域밸챶?嚥????? ?????????? */
    public static final String KEY_SYSTEM_PROMPT      = "SYSTEM_PROMPT";
    public static final String KEY_TEMPERATURE        = "TEMPERATURE";
    public static final String KEY_TOP_P              = "TOP_P";
    public static final String KEY_FREQUENCY_PENALTY  = "FREQUENCY_PENALTY";
    public static final String KEY_PRESENCE_PENALTY   = "PRESENCE_PENALTY";
    public static final String KEY_OPENAI_MODEL       = "OPENAI_MODEL";
    public static final String KEY_FINE_TUNED_MODEL   = "FINE_TUNED_MODEL";
    public static final String KEY_EXECUTION_MODE    = "chat.defaults.executionMode";

    /** Retired 5.6-family default slugs; stored values resolve to the admitted Sol default. */
    private static final java.util.Set<String> RETIRED_DEFAULT_MODEL_SLUGS =
            java.util.Set.of("gpt-5.6-luna", "gpt-5.6-sol");

    /* ?????????? 疫꿸퀡??첎?(application.properties ?癒?퐣 雅뚯눘?? ?????????? */
    @Value("${gpt.system.prompt.default:You are a helpful assistant.}")
    private String defaultSystemPrompt;

    @Value("${openai.api.model.default:${llm.chat-model:gemma4:26b}}")
    private String defaultModel;

    @Value("${openai.api.temperature.default:${llm.chat.temperature:0.3}}")
    private String defaultTemperature;

    @Value("${openai.api.top-p.default:1.0}")
    private String defaultTopP;

    @Value("${openai.api.frequency-penalty.default:0.0}")
    private String defaultFreqPenalty;

    @Value("${openai.api.presence-penalty.default:0.0}")
    private String defaultPresPenalty;

    /* ?癒λ름?癒λ름?癒λ름?癒λ름?癒λ름?癒λ름??疫꿸퀡??CRUD ?癒λ름?癒λ름?癒λ름?癒λ름?癒λ름?癒λ름??*/

    /** ??μ뵬 Key-Value ??녾퐣??*/
@CacheEvict(cacheNames = "settings", allEntries = true)
    @Transactional
    public void save(String key, String value) {
        if (key != null) validateNumericSettings(java.util.Collections.singletonMap(key, value));
        if (key == null || value == null) return;
        ConfigurationSetting entity = settingRepo.findById(key)
                .orElse(new ConfigurationSetting(key, null));
        entity.setSettingValue(value);
        settingRepo.save(entity);
        log.debug("Setting saved key={} valueHash={} valueLength={}",
                key, com.example.lms.trace.SafeRedactor.hashValue(value), value.length());
    }

    /** ?????뚢뫂?껅에?살쑎揶쎛 ?紐꾪뀱??롫쐲 筌롫뗄苑????已??醫???*/
@CacheEvict(cacheNames = "settings", allEntries = true)
    @Transactional
    public void saveAll(Map<String, String> kv) {
        saveAllSettings(kv);               // ??? 筌롫뗄苑??뺤쨮 ?袁⑹뿫
    }

    /** ??쇱젫 ??⑦겣 ????嚥≪뮇彛?*/
@CacheEvict(cacheNames = "settings", allEntries = true)
    @Transactional
    public void saveAllSettings(Map<String, String> kv) {
        if (kv == null || kv.isEmpty()) return;
        validateNumericSettings(kv);

        List<ConfigurationSetting> entities = kv.entrySet().stream()
                .filter(e -> e.getValue() != null)
                .map(e -> settingRepo.findById(e.getKey())
                        .orElse(new ConfigurationSetting(e.getKey(), null)))
                .peek(cs -> cs.setSettingValue(kv.get(cs.getSettingKey())))
                .collect(Collectors.toList());

        settingRepo.saveAll(entities);
        log.debug("??⑦겣 ?????袁⑥┷ ??{}", kv.keySet());
    }

    /**
     * A stored 5.6-family default id resolves to the admitted Sol default so a stale
     * admin/session value cannot pin chat to a retired route. "chatgpt-oauth:" follows
     * the configured factory model when one is given, "openai:" keeps its provider
     * prefix; non-retired ids are returned unchanged.
     */
    public static String normalizeRetiredDefaultModel(String model, String factoryModel) {
        if (model == null) {
            return null;
        }
        String value = model.trim();
        String prefix = "";
        String slug = value;
        int colon = value.indexOf(':');
        if (colon > 0) {
            String scheme = value.substring(0, colon);
            if ("chatgpt-oauth".equals(scheme) || "openai".equals(scheme)) {
                prefix = scheme + ":";
                slug = value.substring(colon + 1);
            }
        }
        if (!RETIRED_DEFAULT_MODEL_SLUGS.contains(slug.toLowerCase(java.util.Locale.ROOT))) {
            return model;
        }
        String sol = com.example.lms.llm.ChatGptOAuthRegistration.DEFAULT_MAIN_MODEL;
        if ("chatgpt-oauth:".equals(prefix)) {
            return factoryModel != null && !factoryModel.isBlank() ? factoryModel : prefix + sol;
        }
        return "openai:".equals(prefix) ? prefix + sol : sol;
    }

    private String factoryChatModel() {
        return chatDefaults != null ? chatDefaults.getModel() : defaultModel;
    }

    public record InvalidNumericSetting(String key, String reason) {}

    public static InvalidNumericSetting numericValidationError(Map<String, String> settings) {
        for (Map.Entry<String, String> entry : settings.entrySet()) {
            String key = entry.getKey();
            double min;
            double max;
            if (KEY_TEMPERATURE.equals(key)) { min = 0; max = 2; }
            else if (KEY_TOP_P.equals(key)) { min = 0; max = 1; }
            else if (KEY_FREQUENCY_PENALTY.equals(key) || KEY_PRESENCE_PENALTY.equals(key)) {
                min = -2; max = 2;
            } else continue;
            double number;
            try {
                number = Double.parseDouble(entry.getValue().trim());
            } catch (RuntimeException invalid) {
                return new InvalidNumericSetting(key, "malformed_numeric");
            }
            if (!Double.isFinite(number)) return new InvalidNumericSetting(key, "non_finite");
            if (number < min || number > max) return new InvalidNumericSetting(key, "out_of_range");
        }
        return null;
    }

    private static void validateNumericSettings(Map<String, String> settings) {
        if (settings != null && settings.containsKey(KEY_EXECUTION_MODE))
            ChatPreferenceService.validate(java.util.Collections.singletonMap("executionMode", settings.get(KEY_EXECUTION_MODE)));
        InvalidNumericSetting invalid = numericValidationError(settings);
        if (invalid != null) throw new IllegalArgumentException(invalid.key() + ":" + invalid.reason());
    }

    /** ??μ뵬 鈺곌퀬??(??곸몵筌?null) */
    @Cacheable(cacheNames = "settings", key = "'k:' + #key", unless = "#result == null")
    @Transactional(readOnly = true)
    public String get(String key) {
        return settingRepo.findById(key)
                .map(ConfigurationSetting::getSettingValue)
                .orElse(null);
    }

    /** ??????筌롫뗄苑??뺣즲 癰귣벀??*/
@CacheEvict(cacheNames = "settings", allEntries = true)
    @Transactional
    public void delete(String key) {
        settingRepo.deleteById(key);
        log.debug("Setting ??????{}", key);
    }

    /** ?袁⑷퍥 鈺곌퀬??Map) - 疫꿸퀡??첎?癰귣쵑鍮 */
@Cacheable(cacheNames = "settings", key = "'all'")
    @Transactional(readOnly = true)
    public Map<String, String> getAllSettings() {
        // 1) DB values
        Map<String, String> db = settingRepo.findAll().stream()
                .collect(Collectors.toMap(ConfigurationSetting::getSettingKey,
                        ConfigurationSetting::getSettingValue));

        // 2) configured defaults
        Map<String, String> defaults = new ConcurrentHashMap<>();
        defaults.put(KEY_SYSTEM_PROMPT,     defaultSystemPrompt);
        defaults.put(KEY_TEMPERATURE,       defaultTemperature);
        defaults.put(KEY_TOP_P,             defaultTopP);
        defaults.put(KEY_FREQUENCY_PENALTY, defaultFreqPenalty);
        defaults.put(KEY_PRESENCE_PENALTY,  defaultPresPenalty);
        defaults.put(KEY_OPENAI_MODEL,      defaultModel);
        defaults.put(KEY_FINE_TUNED_MODEL,  "");

        // 3) 癰귣쵑鍮
        if (chatDefaults != null) {
            defaults.put(KEY_OPENAI_MODEL, chatDefaults.getModel());
            defaults.put(KEY_EXECUTION_MODE, chatDefaults.getExecutionMode().name());
            defaults.put(KEY_TEMPERATURE, String.valueOf(chatDefaults.getTemperature()));
            defaults.put(KEY_TOP_P, String.valueOf(chatDefaults.getTopP()));
            defaults.put(KEY_FREQUENCY_PENALTY, String.valueOf(chatDefaults.getFrequencyPenalty()));
            defaults.put(KEY_PRESENCE_PENALTY, String.valueOf(chatDefaults.getPresencePenalty()));
        }
        defaults.putAll(db);
        String mergedModel = normalizeRetiredDefaultModel(defaults.get(KEY_OPENAI_MODEL), factoryChatModel());
        if (mergedModel != null) defaults.put(KEY_OPENAI_MODEL, mergedModel);
        return defaults;
    }
}
