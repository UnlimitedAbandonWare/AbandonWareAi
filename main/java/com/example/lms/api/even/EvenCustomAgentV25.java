package com.example.lms.api.even;

/** Exact compatibility routes for Even App's bearer-only Custom Agent. */
public final class EvenCustomAgentV25 {
    public static final String MODELS = "/v1/models";
    public static final String COMPLETIONS = "/v1/chat/completions";
    public static final String MODEL = "abandonware-ai";
    public static final long ANSWER_BUDGET_MS = 7_500;

    private EvenCustomAgentV25() {}

    static boolean enabled() {
        return Boolean.getBoolean("awx.g2.custom-agent.v25.enabled");
    }

    public static String draftDirectory() {
        return System.getProperty("awx.g2.custom-agent.v25.drafts-dir");
    }
}
