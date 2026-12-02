package com.example.lms.service;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class AgentVisibleDebugHypotheticalIncidentTest {

    @Test
    void hypotheticalIncidentDoesNotRequestLiveDebugEvidence() {
        String question = "\uB2E4\uC74C \uAC00\uC0C1 \uC7A5\uC560\uC758 \uCCAB \uB514\uBC84\uAE45 \uB2E8\uACC4\uB97C \uD55C\uAD6D\uC5B4\uB85C \uC815\uB9AC\uD574 \uC8FC\uC138\uC694. "
                + "\uC11C\uBC84 \uC9C4\uB2E8\uC5D0\uB294 retrieved=12, assembled=0\uC774\uB77C\uACE0\uB9CC \uB098\uC635\uB2C8\uB2E4. "
                + "\uD604\uC7AC \uC0C1\uD0DC\uB85C \uD655\uC778\uB41C \uC0AC\uC2E4\uACFC \uC7AC\uD604 \uC131\uACF5 \uAE30\uC900\uC744 \uC81C\uC2DC\uD574 \uC8FC\uC138\uC694.";

        assertFalse(AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(question));
        assertFalse(AgentVisibleDebugEvidenceBuilder.isAgentDebugPromptEvidenceQuery(question));
    }

    @Test
    void hypotheticalIncidentAnalysisInEnglishDoesNotRequestLiveDebugEvidence() {
        String question = "In this hypothetical incident, the current debug status is unknown. "
                + "Use the supplied metrics to propose debugging steps and a test.";

        assertFalse(AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(question));
        assertFalse(AgentVisibleDebugEvidenceBuilder.isAgentDebugPromptEvidenceQuery(question));
    }

    @Test
    void actualCurrentDebugStatusRemainsAvailable() {
        String question = "\uD604\uC7AC \uB514\uBC84\uADF8 \uC0C1\uD0DC\uB97C \uC54C\uB824 \uC8FC\uC138\uC694.";

        assertTrue(AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(question));
        assertTrue(AgentVisibleDebugEvidenceBuilder.isAgentDebugPromptEvidenceQuery(question));
    }

    @Test
    void leadingLiveStatusRequestRemainsAvailableBeforeSeparateHypotheticalQuestion() {
        String question = "Show current debug status. Separately, propose debugging steps for a hypothetical incident.";

        assertTrue(AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(question));
        assertTrue(AgentVisibleDebugEvidenceBuilder.isAgentDebugPromptEvidenceQuery(question));
    }
}

