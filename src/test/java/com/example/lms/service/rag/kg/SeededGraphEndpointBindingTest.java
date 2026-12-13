package com.example.lms.service.rag.kg;

import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;

class SeededGraphEndpointBindingTest {
    private static final Map<String, String> NAMES = Map.of(
            "first", "Archive  intake", "last", "Ledger terminal", "middle", "Middle registry",
            "decoy", "Ledger terminal-old", "other", "Unrelated record");

    @Test
    void bindsExplicitNamesInRequestOrderOutsideOfSeedRank() {
        assertEquals(List.of("first", "last"), Neo4jKnowledgeGraphClient.orderedEndpointIds(
                "Archive intake: relationship between ARCHIVE INTAKE and Ledger terminal?",
                NAMES, NAMES.keySet()));
        assertEquals(List.of("last", "first"), Neo4jKnowledgeGraphClient.orderedEndpointIds(
                "Relationship between Ledger terminal and Archive intake?",
                NAMES, NAMES.keySet()));
    }

    @Test
    void rejectsIncompleteOrAmbiguousResolution() {
        assertEquals(List.of(), Neo4jKnowledgeGraphClient.orderedEndpointIds(
                "Between Archive intake and Ledger terminal-old?", NAMES, Set.of("first", "last")));
        assertEquals(List.of(), Neo4jKnowledgeGraphClient.orderedEndpointIds(
                "Between Archive intake, Middle registry, and Ledger terminal?", NAMES, NAMES.keySet()));
        assertEquals(List.of(), Neo4jKnowledgeGraphClient.orderedEndpointIds(
                "Between Archive intake and Ledger terminal?",
                Map.of("first", "Archive intake", "last", "Ledger terminal", "alias", "ledger terminal"),
                Set.of("first", "last")));
    }
}
