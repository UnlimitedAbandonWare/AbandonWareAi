package com.example.lms.api;

import com.example.lms.learning.ops.OrchestrationEvaluationReadService;
import com.example.lms.learning.ops.RagLearningOpsDashboardService;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

@RestController
@RequestMapping("/api/diagnostics/rag/learning-ops")
public class RagLearningOpsDiagnosticsController {

    private final RagLearningOpsDashboardService service;
    private final ObjectProvider<OrchestrationEvaluationReadService> orchEvalProvider;

    public RagLearningOpsDiagnosticsController(RagLearningOpsDashboardService service) {
        this(service, null);
    }

    @Autowired
    public RagLearningOpsDiagnosticsController(
            RagLearningOpsDashboardService service,
            ObjectProvider<OrchestrationEvaluationReadService> orchEvalProvider) {
        this.service = service;
        this.orchEvalProvider = orchEvalProvider;
    }

    @GetMapping(value = {"", "/overview"}, produces = MediaType.APPLICATION_JSON_VALUE)
    public Map<String, Object> overview(@RequestParam(defaultValue = "50") int limit) {
        return service.overview(limit);
    }

    @GetMapping(value = "/samples", produces = MediaType.APPLICATION_JSON_VALUE)
    public Map<String, Object> samples(@RequestParam(defaultValue = "100") int limit) {
        return service.samples(limit);
    }

    @GetMapping(value = "/failures", produces = MediaType.APPLICATION_JSON_VALUE)
    public Map<String, Object> failures(@RequestParam(defaultValue = "100") int limit) {
        return service.failures(limit);
    }

    @GetMapping(value = "/metrics", produces = MediaType.APPLICATION_JSON_VALUE)
    public Map<String, Object> metrics() {
        return service.metrics();
    }

    @GetMapping(value = "/orchestration-eval", produces = MediaType.APPLICATION_JSON_VALUE)
    public Map<String, Object> orchestrationEval() {
        OrchestrationEvaluationReadService evalService = orchEvalProvider == null ? null : orchEvalProvider.getIfAvailable();
        if (evalService == null) {
            return Map.of("available", false, "reason", "service_unavailable");
        }
        return evalService.readLatestEvaluation();
    }

    @GetMapping(value = "/metrics/prometheus")
    public ResponseEntity<String> prometheus() {
        return ResponseEntity.ok()
                .contentType(MediaType.parseMediaType("text/plain; version=0.0.4; charset=utf-8"))
                .body(service.prometheus());
    }
}
