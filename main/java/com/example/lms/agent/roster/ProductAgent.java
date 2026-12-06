package com.example.lms.agent.roster;

import java.time.Duration;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public interface ProductAgent {
    String id();

    AgentResult run(AgentRequest request);

    default AgentResult runInternal(InternalAgentRequest request) {
        return AgentResult.failed(id(), "agent_unsupported", 0);
    }

    record EvidenceInput(String label, String title, String url, String snippet) { }

    record InternalAgentRequest(String question, String draftAnswer, List<EvidenceInput> evidence,
                                List<String> roles, boolean verifyOnly) { }

    default boolean available() {
        return true;
    }

    record AgentRequest(String message, List<Map<String, String>> history, String ownerHash,
                        String surface, Duration budget, Map<String, String> options) {
        public AgentRequest {
            message = message == null ? "" : message;
            history = history == null ? List.of() : List.copyOf(history);
            surface = surface == null || surface.isBlank() ? "api" : surface;
            budget = budget == null || budget.isNegative() || budget.isZero() ? Duration.ofSeconds(30) : budget;
            options = options == null ? Map.of() : Map.copyOf(options);
        }
    }

    record AgentResult(String agentId, String status, String text, List<Citation> citations,
                       String provider, String model, long latencyMs, String reasonCode, Map<String, Object> trace) {
        public AgentResult {
            status = status == null ? "FAILED" : status;
            text = text == null ? "" : text;
            citations = citations == null ? List.of() : List.copyOf(citations);
            trace = trace == null ? Map.of() : Collections.unmodifiableMap(new LinkedHashMap<>(trace));
        }

        public static AgentResult failed(String agentId, String reasonCode, long latencyMs) {
            return new AgentResult(agentId, "FAILED", "", List.of(), null, null, latencyMs, reasonCode, Map.of());
        }

        public boolean ok() {
            return "OK".equals(status) || "PARTIAL".equals(status);
        }
    }

    record Citation(String title, String url, String source) { }
}
