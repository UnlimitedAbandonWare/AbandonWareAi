package com.example.lms.service.rag;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import jakarta.annotation.PostConstruct;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Pattern;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

@Component
public class ModelBasedQueryComplexityClassifier implements QueryComplexityClassifier {

    private static final Logger log = LoggerFactory.getLogger(ModelBasedQueryComplexityClassifier.class);
    private static final Pattern DIGIT = Pattern.compile("\\d");
    private static final Pattern WHITESPACE = Pattern.compile("\\s+");
    private static final Pattern CLAUSE_DELIM = Pattern.compile("[.!?;:/]+");
    private static final Pattern LOGIC_OP = Pattern.compile(
            " and | or | vs |&&|\\|\\||그리고|또한|아울러|동시에|반면", Pattern.CASE_INSENSITIVE);
    private static final Pattern COMPLEX_KEYWORD = Pattern.compile(
            "compare|analyze|explain|분석|설명해|원인|장단점|구조|동작\\s*원리|작동\\s*방식|트레이드오프|어떻게\\s*다르|왜\\s+",
            Pattern.CASE_INSENSITIVE);
    // Mirrors QueryComplexityGate.COMPARISON_HINTS: comparison queries take the deep path.
    private static final Pattern COMPARISON_HINT = Pattern.compile("vs|비교|차이|대비", Pattern.CASE_INSENSITIVE);
    // Mirrors QueryComplexityGate.DIRECT_SEARCH: keyword-style queries take the fast path unless analytical/multi-clause.
    private static final Pattern DIRECT_SEARCH = Pattern.compile(
            "(?i)(site:|filetype:|\\binurl:|\\bintitle:|\".+\"|사양|스펙|가격|정의|다운로드|설치)");
    private static final Pattern ANALYTICAL_OVERRIDE = Pattern.compile(
            "(?iu)(?:분석|장단점|트레이드오프|원인|어떻게\\s*(?:계산|작동|동작|다르)|그리고\\s+.{4,}|[?？]\\s+[^?？]{5,}[?？])");

    // More than 24 whitespace-separated tokens require at least 25 + 24 = 49 chars;
    // shorter inputs can never trip the token-count signal and skip the split.
    private static final int TOKEN_SPLIT_MIN_LENGTH = 49;
    private static final int DEFAULT_CACHE_CAPACITY = 1024;

    @Value("${rag.queryComplexity.model.path:}")
    private String modelPath;

    @Value("${rag.queryComplexity.cache.maxSize:1024}")
    private int cacheMaxSize = DEFAULT_CACHE_CAPACITY;

    private volatile Map<String, QueryComplexityGate.Level> cache = newBoundedCache(DEFAULT_CACHE_CAPACITY);

    @PostConstruct
    void init() {
        // This implementation has no inference session. A file is not a loaded model.
        if (modelPath != null && !modelPath.isBlank())
            log.info("[AWX][rag][query-complexity] model disabled reason=inference_not_implemented");
        cache = newBoundedCache(cacheMaxSize);
    }

    // capacity <= 0 evicts every entry on insert, i.e. the cache is disabled but put stays safe.
    private static Map<String, QueryComplexityGate.Level> newBoundedCache(int capacity) {
        int cap = Math.max(0, capacity);
        return Collections.synchronizedMap(new LinkedHashMap<String, QueryComplexityGate.Level>(Math.min(Math.max(cap, 1), 256), 0.75f, true) {
            @Override
            protected boolean removeEldestEntry(Map.Entry<String, QueryComplexityGate.Level> eldest) {
                return size() > cap;
            }
        });
    }

    @Override
    public QueryComplexityGate.Level classify(String query) {
        String s = query == null ? "" : query.trim();
        if (s.isEmpty()) {
            return QueryComplexityGate.Level.SIMPLE;
        }
        String cacheKey = QueryComplexityClassifier.normalizeKey(s);
        Map<String, QueryComplexityGate.Level> c = cache;
        QueryComplexityGate.Level hit = c.get(cacheKey);
        if (hit != null) {
            return hit;
        }
        QueryComplexityGate.Level level = classifyUncached(s);
        c.put(cacheKey, level);
        return level;
    }

    private QueryComplexityGate.Level classifyUncached(String s) {
        if (COMPARISON_HINT.matcher(s).find()) {
            return QueryComplexityGate.Level.COMPLEX;
        }
        long questionMarks = s.chars().filter(ch -> ch == '?' || ch == '？').count();
        boolean analyticalOverride = ANALYTICAL_OVERRIDE.matcher(s).find() || questionMarks >= 2;
        if (questionMarks >= 2) {
            return QueryComplexityGate.Level.COMPLEX;
        }
        if (s.length() <= 16 || (DIRECT_SEARCH.matcher(s).find() && !analyticalOverride && s.length() <= 48)) {
            return QueryComplexityGate.Level.SIMPLE;
        }
        if (analyticalOverride && (LOGIC_OP.matcher(s).find() || COMPLEX_KEYWORD.matcher(s).find() || CLAUSE_DELIM.split(s).length >= 2)) {
            return QueryComplexityGate.Level.COMPLEX;
        }
        // Cheap signals first; remaining signals can add at most +1 each, so the
        // early exits below are exact (never change the final verdict).
        int score = 0;
        if (DIGIT.matcher(s).find()) ++score;
        if (LOGIC_OP.matcher(s).find()) ++score;
        if (COMPLEX_KEYWORD.matcher(s).find()) ++score;
        if (score >= 3) return QueryComplexityGate.Level.COMPLEX;
        if (score == 0) return QueryComplexityGate.Level.AMBIGUOUS;
        if (s.length() > 180 || (s.length() >= TOKEN_SPLIT_MIN_LENGTH && WHITESPACE.split(s).length > 24)) ++score;
        if (score >= 3) return QueryComplexityGate.Level.COMPLEX;
        if (score <= 1) return QueryComplexityGate.Level.AMBIGUOUS;
        if (CLAUSE_DELIM.split(s).length > 2) ++score;
        return score >= 3 ? QueryComplexityGate.Level.COMPLEX : QueryComplexityGate.Level.AMBIGUOUS;
    }
}
