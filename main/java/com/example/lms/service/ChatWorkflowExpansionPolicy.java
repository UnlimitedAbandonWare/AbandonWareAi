package com.example.lms.service;

import java.util.function.Supplier;

/** Resolves the first applicable reason without evaluating later suppliers. */
final class ChatWorkflowExpansionPolicy {
    private ChatWorkflowExpansionPolicy() {}

    @SafeVarargs
    static String first(Supplier<String>... reasons) {
        for (Supplier<String> supplier : reasons) {
            String reason = supplier.get();
            if (reason != null) return reason;
        }
        return null;
    }
}
