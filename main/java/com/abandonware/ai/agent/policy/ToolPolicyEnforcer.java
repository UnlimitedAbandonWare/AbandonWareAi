package com.abandonware.ai.agent.policy;

import com.abandonware.ai.agent.contract.ToolManifestEntry;
import com.abandonware.ai.agent.tool.ToolInvocationException;
import com.example.lms.trace.DecisiveChangeRecorder;
import com.example.lms.trace.TraceContext;
import com.example.lms.trace.SafeRedactor;
import org.springframework.beans.factory.annotation.Value;

import java.util.Arrays;
import java.util.Locale;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * shim policy enforcer invoked around tool calls.  Integrating a policy
 * enforcer allows administrators to deny certain tools based on user
 * attributes or other runtime criteria.
 */
public class ToolPolicyEnforcer {

    @Value("${agent.tools.policy.enabled:true}")
    private boolean enabled;

    @Value("${agent.tools.policy.disabled-ids:}")
    private String disabledIds;

    @Value("${agent.tools.policy.side-effect.require-admin:true}")
    private boolean sideEffectRequireAdmin;

    private volatile String cachedDisabledIdsRaw;
    private volatile Set<String> cachedDisabledIdSet = Set.of();

    public void beforeCall(String toolId) {
        // Backward-compatible hook. Rich checks happen in the overload below.
    }

    public void beforeCall(String toolId,
                           ToolManifestEntry entry,
                           boolean adminAuthorized,
                           boolean scopesSatisfied) {
        if (TraceContext.current().remainingMillis() == 0L) {
            throw new ToolInvocationException(408, "tool_budget_exhausted");
        }
        String id = toolId == null ? "" : toolId.trim();
        if (id.isBlank()) {
            throw ToolInvocationException.badRequest("missing_tool_id");
        }
        if (entry == null) {
            throw ToolInvocationException.notFound("tool_manifest_missing");
        }
        if (!entry.enabled()) {
            throw ToolInvocationException.forbidden("tool_disabled:" + safeReason(entry.disabledReason()));
        }
        if (entry.ownerTokenRequired() && !adminAuthorized) {
            throw ToolInvocationException.forbidden("owner_token_required");
        }
        if (!enabled) {
            return;
        }
        if (disabledIdSet().contains(id.toLowerCase(Locale.ROOT))) {
            DecisiveChangeRecorder.record(
                    DecisiveChangeRecorder.EventType.CONSTRAINT_ENFORCED,
                    "ToolPolicyEnforcer",
                    id,
                    "REQUESTED",
                    "POLICY_REJECTED",
                    "tool_disabled_by_policy",
                    "agent.tools.policy.disabled-ids");
            throw ToolInvocationException.forbidden("tool_disabled_by_policy");
        }
        if (entry.sideEffectRisk() && sideEffectRequireAdmin && !adminAuthorized && !scopesSatisfied) {
            DecisiveChangeRecorder.record(
                    DecisiveChangeRecorder.EventType.CONSTRAINT_ENFORCED,
                    "ToolPolicyEnforcer",
                    id,
                    "REQUESTED",
                    "POLICY_REJECTED",
                    "side_effect_requires_admin_or_scope",
                    "agent.tools.policy.side-effect.require-admin");
            throw ToolInvocationException.forbidden("side_effect_requires_admin_or_scope");
        }
    }

    public void afterCall(String toolId) {
        // Intentionally value-free; metrics/logging can be added without payloads.
    }

    private Set<String> disabledIdSet() {
        String raw = disabledIds;
        if (raw == null || raw.isBlank()) {
            return Set.of();
        }
        if (raw.equals(cachedDisabledIdsRaw)) {
            return cachedDisabledIdSet;
        }
        Set<String> computed = Arrays.stream(raw.split(","))
                .map(s -> s == null ? "" : s.trim().toLowerCase(Locale.ROOT))
                .filter(s -> !s.isBlank())
                .collect(Collectors.toUnmodifiableSet());
        cachedDisabledIdsRaw = raw;
        cachedDisabledIdSet = computed;
        return computed;
    }

    private static String safeReason(String reason) {
        return SafeRedactor.traceLabelOrFallback(reason, "disabled");
    }
}
