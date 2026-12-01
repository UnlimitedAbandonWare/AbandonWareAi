package ai.abandonware.subagent;

import com.abandonware.ai.agent.orchestrator.Orchestrator;
import com.abandonware.ai.agent.tool.request.ToolContext;
import com.abandonware.ai.agent.tool.request.ToolContextFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

/** Exact HTTP entry point for the production subagent flow. */
@RestController
public final class SubagentV1Controller {

    private static final String COST_POLICY_KEY = "costPolicy";
    private static final String COST_POLICY_PROPERTY = "agent.subagent.cost-policy";
    private static final String CONFIGURED_COST_POLICY = "configured";
    private static final String DEFAULT_COST_POLICY = "subscription_only";
    private static final String SUBSCRIPTION_ONLY_COST_POLICY = "subscription_only";
    private static final String INVALID_SERVER_COST_POLICY = "invalid_server_cost_policy";
    private static final String REJECTED_COST_POLICY = "rejected_cost_policy";

    private final Orchestrator orchestrator;
    private final ToolContextFactory contextFactory;
    private final Environment environment;

    public SubagentV1Controller(Orchestrator orchestrator, ToolContextFactory contextFactory) {
        this(orchestrator, contextFactory, null);
    }

    @Autowired
    public SubagentV1Controller(Orchestrator orchestrator,
                                ToolContextFactory contextFactory,
                                Environment environment) {
        this.orchestrator = orchestrator;
        this.contextFactory = contextFactory;
        this.environment = environment;
    }

    @PostMapping("/flows/subagent.v1:run")
    public Map<String, Object> run(@RequestBody Map<String, Object> input,
                                   @RequestParam(name = "trace", defaultValue = "off") String trace) {
        Map<String, Object> safeInput = input == null ? new LinkedHashMap<>() : new LinkedHashMap<>(input);
        String costPolicy = resolveCostPolicy(serverCostPolicy(), safeInput.get(COST_POLICY_KEY));
        safeInput.put(COST_POLICY_KEY, costPolicy);
        ToolContext context = contextFactory.fromCurrent(Map.of(
                "roomId", roomId(input),
                COST_POLICY_KEY, costPolicy));
        if ("on".equalsIgnoreCase(trace)) {
            context = context.withDebugTrace(true);
        }
        return orchestrator.execute("subagent.v1", safeInput, context);
    }

    private String serverCostPolicy() {
        String configured = environment == null ? null : environment.getProperty(COST_POLICY_PROPERTY);
        return configured == null || configured.isBlank() ? DEFAULT_COST_POLICY : configured.trim();
    }

    private static String resolveCostPolicy(String serverPolicy, Object requestedPolicy) {
        String server = serverPolicy == null ? "" : serverPolicy.trim();
        if (server.isEmpty()) {
            server = DEFAULT_COST_POLICY;
        }
        if (!knownCostPolicy(server)) {
            return INVALID_SERVER_COST_POLICY;
        }
        String requested = requestedPolicy == null ? "" : String.valueOf(requestedPolicy).trim();
        if (requested.isEmpty()) {
            return server;
        }
        if (!knownCostPolicy(requested)) {
            return REJECTED_COST_POLICY;
        }
        if (SUBSCRIPTION_ONLY_COST_POLICY.equals(requested)) {
            return SUBSCRIPTION_ONLY_COST_POLICY;
        }
        return CONFIGURED_COST_POLICY.equals(server) ? CONFIGURED_COST_POLICY : REJECTED_COST_POLICY;
    }

    private static boolean knownCostPolicy(String value) {
        return SUBSCRIPTION_ONLY_COST_POLICY.equals(value) || CONFIGURED_COST_POLICY.equals(value);
    }

    private static String roomId(Map<String, Object> input) {
        Object value = input == null ? null : input.get("roomId");
        String text = value == null ? "" : String.valueOf(value).trim();
        return text.isBlank() ? "n/a" : text;
    }
}
