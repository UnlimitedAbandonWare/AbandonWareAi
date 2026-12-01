package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.example.lms.service.llm.RerankerSelector;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import dev.langchain4j.rag.content.Content;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Legacy lexical reranker based on token overlap (Dice coefficient).
 * <p>
 * 기존 SimpleReranker 의 구현을 그대로 보존하면서, Bean 이름을
 * "legacyLexicalReranker" 로 노출하여 HybridReranker 등에서 명시적으로
 * 참조할 수 있도록 한다.
 * <p>
 * 내부 토큰 중첩(Dice) 스코어링은 제거되었다. 대신 구성된 모던 리랭커
 * 백엔드({@link RerankerSelector} 가 선택한 Bi/Cross-Encoder)로 위임하고,
 * 위임이 불가하거나 재진입 호출이면 원본 순서를 유지한 채 상위 limit 개로
 * 자르는 결정적 폴백을 사용한다. Spring 컨텍스트 없이 직접 생성된 경우에도
 * 동일한 폴백 경로를 따른다.
 */
@Deprecated
@Component("legacyLexicalReranker")
public class LegacyLexicalReranker {

    /**
     * Reentrancy guard: modern delegates (BiEncoderReranker) use this bean as
     * their heuristic fallback, so a delegated call may call back into rerank
     * on the same thread. The flag bounds that recursion to one level.
     */
    private static final ThreadLocal<Boolean> DELEGATING = new ThreadLocal<>();

    /**
     * Resolved lazily: the configured reranker chain may itself depend on this
     * bean (BiEncoderReranker heuristic fallback), so an eager injection point
     * would form a circular reference.
     */
    @Autowired(required = false)
    private ObjectProvider<RerankerSelector> rerankerSelector;

    /**
     * Kept public: legacy call sites such as ConversateAnswerPipeline still
     * instantiate this class directly instead of injecting the bean.
     */
    public LegacyLexicalReranker() {
    }

    /**
     * 후보 Content 리스트를 재순위화합니다.
     * 모던 리랭커 백엔드가 주입되어 있으면 그 결과를 사용하고, 아니면 원본
     * 순서를 유지하는 상위 limit 개 트림을 반환합니다.
     */
    public List<Content> rerank(String query, List<Content> candidates, int limit) {
        if (candidates == null || candidates.isEmpty()) {
            return Collections.emptyList();
        }
        if (limit <= 0) {
            return Collections.emptyList();
        }

        if (!Boolean.TRUE.equals(DELEGATING.get())) {
            try {
                DELEGATING.set(Boolean.TRUE);
                List<Content> delegated = delegateToModern(query, candidates, limit);
                if (delegated != null && !delegated.isEmpty()) {
                    return delegated;
                }
            } finally {
                DELEGATING.remove();
            }
        }
        return rerankFallback(candidates, limit);
    }

    private List<Content> delegateToModern(String query, List<Content> candidates, int limit) {
        ObjectProvider<RerankerSelector> provider = rerankerSelector;
        if (provider == null) {
            return null;
        }
        try {
            RerankerSelector selector = provider.getIfAvailable();
            if (selector == null) {
                return null;
            }
            CrossEncoderReranker backend = selector.select();
            if (backend == null) {
                return null;
            }
            List<Content> ranked = backend.rerank(query, candidates, limit);
            if (ranked == null || ranked.isEmpty()) {
                return null;
            }
            if (ranked.size() > limit) {
                return new ArrayList<>(ranked.subList(0, limit));
            }
            return ranked;
        } catch (RuntimeException delegateFailure) {
            TraceStore.append("rerank.skip",
                    "legacy:delegate:" + delegateFailure.getClass().getSimpleName());
            return null;
        }
    }

    /** Preserves order after a modern caller has already attempted reranking. */
    List<Content> rerankFallback(List<Content> candidates, int limit) {
        if (candidates == null || candidates.isEmpty() || limit <= 0) {
            return Collections.emptyList();
        }
        return new ArrayList<>(candidates.subList(0, Math.min(limit, candidates.size())));
    }
}
