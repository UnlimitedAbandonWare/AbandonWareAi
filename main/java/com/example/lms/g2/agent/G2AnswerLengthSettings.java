package com.example.lms.g2.agent;

import com.example.lms.service.SettingsService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public final class G2AnswerLengthSettings {
    public static final int MIN_CHARS = 60;
    public static final int MAX_CHARS = 600;
    private static final String KEY = "awx.g2.agent.answer.max-chars";

    private final SettingsService settings;
    private final int defaultChars;

    public G2AnswerLengthSettings(SettingsService settings,
            @Value("${awx.g2.agent.answer.max-chars:600}") int defaultChars) {
        this.settings = settings;
        this.defaultChars = Math.max(MIN_CHARS, Math.min(MAX_CHARS, defaultChars));
    }

    public int current() {
        int saved = parse(settings.get(KEY));
        return saved == 0 ? defaultChars : saved;
    }

    public void save(int maxChars) {
        if (maxChars < MIN_CHARS || maxChars > MAX_CHARS) throw new IllegalArgumentException("G2 answer length");
        settings.save(KEY, Integer.toString(maxChars));
    }

    public static int parse(String value) {
        if (value == null || !value.matches("[0-9]{2,3}")) return 0;
        int parsed = Integer.parseInt(value);
        return parsed >= MIN_CHARS && parsed <= MAX_CHARS ? parsed : 0;
    }
}
