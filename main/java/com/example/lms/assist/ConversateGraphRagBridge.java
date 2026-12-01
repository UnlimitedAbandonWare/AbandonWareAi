package com.example.lms.assist;

import java.util.*;

/**
 * GraphRAG bridge for the Conversate pipeline (Even AI Conversate model on Meta Ray-Ban Display).
 * Hybrid policy: a lexical (BM25) SHOW answer always wins; when the lexical path cannot show
 * a card (NO_MATCH / EVIDENCE_CONFLICT / clarification) but the prepared-materials knowledge
 * graph yields a multi-hop path connecting the question's entities, the bridge emits a
 * GRAPH cue card that satisfies the lens paging contract (detailPages <= 120 code points).
 * No provider calls, no writes; same admission boundary as ConversateAnswerPipeline.
 */
public final class ConversateGraphRagBridge {
    private final ConversateAnswerPipeline lexical;
    private final int maxHops;

    public ConversateGraphRagBridge(ConversateAnswerPipeline lexical) { this(lexical, 3); }
    public ConversateGraphRagBridge(ConversateAnswerPipeline lexical, int maxHops) {
        this.lexical = Objects.requireNonNull(lexical); this.maxHops = Math.max(1, Math.min(maxHops, 3));
    }

    /**
     * Hybrid answer over authorized prepared materials.
     * Lexical SHOW -> passthrough unchanged. Otherwise graph rescue -> SHOW/GRAPH card.
     * No seeds or no paths -> the original lexical outcome is returned untouched.
     */
    public ConversateAnswerPipeline.Outcome answer(String question, List<PreparedMaterialReader.Material> materials, long now) {
        var base = lexical.answer(question, materials, now);
        if (materials == null || materials.isEmpty()) return base;
        if (base.card() != null && "SHOW".equals(base.card().decision())) return base;
        var paths = paths(question, materials);
        if (paths.isEmpty()) return base;
        var path = paths.get(0);
        var pages = ConversateAnswerPipeline.detailPages(path.describe());
        var card = new ConversateSessionService.Card(
                "SHOW", "GRAPH", pages.get(0), path.sourceIds(), now + 20_000, null, List.of(), pages);
        var stages = new ConversateAnswerPipeline.Stages(null, null, null, null, null, null, null, null,
                Map.of("graphHops", path.hopCount(), "graphPaths", paths.size()));
        return new ConversateAnswerPipeline.Outcome("GRAPH_MATCH", card, 0, 0, 0, base.searchAttempts(), base.queryRefinements(), stages);
    }

    /** Raw multi-hop paths for callers/tests that want graph context without a card. */
    public List<ConversateGraphContext.Path> paths(String question, List<PreparedMaterialReader.Material> materials) {
        return ConversateGraphContext.from(materials).paths(question, maxHops);
    }
}
