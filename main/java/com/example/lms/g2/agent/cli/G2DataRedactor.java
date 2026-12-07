package com.example.lms.g2.agent.cli;

import java.util.regex.Pattern;

/** Keeps credential-shaped data out of G2 prompts, retained history and released CLI text. */
public final class G2DataRedactor {
    private static final Pattern SENSITIVE = Pattern.compile(
            "awxe_[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{16,}"
            + "|eyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]+"
            + "|-----BEGIN [^-\\r\\n]*KEY-----[\\s\\S]*?(?:-----END [^-\\r\\n]*KEY-----|$)");
    private G2DataRedactor() { }
    public static boolean sensitive(String text) { return text != null && SENSITIVE.matcher(text).find(); }
    static String redact(String text) {
        return text == null ? "" : SENSITIVE.matcher(text).replaceAll("[인증정보 생략]");
    }
}
