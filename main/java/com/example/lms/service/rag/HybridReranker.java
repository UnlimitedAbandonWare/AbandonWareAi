package com.example.lms.service.rag;

import com.example.lms.service.onnx.OnnxCrossEncoderReranker;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.trace.SafeRedactor;
import dev.langchain4j.rag.content.Content;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Optional;

/**
 * HybridReranker delegates to the configured modern reranker backend first
 * (the {@code crossEncoderReranker} bean wired to BiEncoderReranker), then to
 * an optional ONNX cross-encoder reranker, and finally to the legacy lexical
 * reranker as a safe deterministic fallback.
 *
 * 기존 SimpleReranker 를 제거하지 않고 옆에 두고, 필요할 경우 언제든지
 * HybridReranker 를 비활성화할 수 있도록 설계되어 있습니다.
 */
@Service
@Primary
public class HybridReranker {

    private static final Logger log = LoggerFactory.getLogger(HybridReranker.class);

    private final LegacyLexicalReranker lexicalFallback;
    private final Optional<OnnxCrossEncoderReranker> onnxReranker;
    private final ObjectProvider<CrossEncoderReranker> modernReranker;

    @Autowired
    public HybridReranker(LegacyLexicalReranker lexical,
                          @Autowired(required = false) OnnxCrossEncoderReranker onnx,
                          @Qualifier("crossEncoderReranker") ObjectProvider<CrossEncoderReranker> modern) {
        this.lexicalFallback = lexical;
        this.onnxReranker = Optional.ofNullable(onnx);
        this.modernReranker = modern;
    }

    /**
     * Rerank the given candidates using a hybrid strategy:
     *  - First, the modern cross-encoder backend (BiEncoderReranker).
     *  - Second, if unavailable, the ONNX cross-encoder when provisioned.
     *  - If anything goes wrong, fall back to the legacy reranker and then to
     *    an order-preserving trim.
     */
    public List<Content> rerank(String query, List<Content> candidates, int limit) {
        if (candidates == null || candidates.isEmpty() || limit <= 0) {
            return Collections.emptyList();
        }

        // 1차: 모던 Bi-Encoder 백엔드 (API-first → 로컬 임베딩 체인)
        List<Content> modern = tryModern(query, candidates, limit);
        if (modern != null && !modern.isEmpty()) {
            return modern;
        }

        // 2차: ONNX Cross-Encoder 가 프로비저닝되어 있으면 정밀 재랭크 수행
        if (onnxReranker.isPresent()) {
            try {
                List<Content> ranked = onnxReranker.get().rerank(query, candidates, limit);
                if (ranked != null && !ranked.isEmpty()) {
                    return ranked;
                }
            } catch (Exception e) {
                log.warn("Smart rerank failed, falling back to lexical reranker. errorHash={} errorLength={}",
                        SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            }
        }

        // 3차: 앞서 시도한 백엔드를 다시 부르지 않는 결정적 트림
        try {
            List<Content> ranked = lexicalFallback.rerankFallback(candidates, limit);
            if (ranked != null && !ranked.isEmpty()) {
                return ranked;
            }
        } catch (Exception e) {
            log.warn("Lexical fallback failed, returning stable order. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
        }
        return new ArrayList<>(candidates.subList(0, Math.min(limit, candidates.size())));
    }

    private List<Content> tryModern(String query, List<Content> candidates, int limit) {
        try {
            CrossEncoderReranker backend = modernReranker == null ? null : modernReranker.getIfAvailable();
            if (backend == null) {
                return null;
            }
            List<Content> ranked = backend.rerank(query, candidates, limit);
            if (ranked != null && ranked.size() > limit) {
                return new ArrayList<>(ranked.subList(0, limit));
            }
            return ranked;
        } catch (Exception e) {
            log.warn("Modern rerank failed, trying next stage. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            return null;
        }
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }
}
