package com.example.lms.service;

import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.util.HashUtil;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class QueryContextBoundaryTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void onlyTheProducingSearchModeCanAuthorizeReuse() {
        String query = "sensor calibration limits";
        var meta = new HashMap<String, Object>();
        meta.put("prefetch.web.query", query);
        meta.put("web.chatWorkflowPreparedQueryHash", HashUtil.sha256(query));
        meta.put("searchMode", "AUTO");
        var rows = new ArrayList<>(List.of("Sensor calibration limits. <a href=\"https://example.org/manual\">guide</a>"));
        meta.put("prefetch.web.snippets", rows);
        assertTrue(ChatWebRetrievalStep.matchingPrefetchedWebContents(meta, query, 1).isEmpty());
        meta.put("prefetch.web.snippets", ChatService.scopedPrefetch(rows, null));
        assertTrue(ChatWebRetrievalStep.matchingPrefetchedWebContents(meta, query, 1).isEmpty());
        meta.put("prefetch.web.snippets", ChatService.scopedPrefetch(rows, SearchMode.AUTO));
        rows.clear();
        assertEquals(1, ChatWebRetrievalStep.matchingPrefetchedWebContents(meta, query, 1).size());
        for (String key : List.of("prefetch.web.searchMode", "webProviders", "webFilterScope", "webFreshness")) {
            meta.put(key, "different");
            assertTrue(ChatWebRetrievalStep.matchingPrefetchedWebContents(meta, query, 1).isEmpty(), key);
            meta.remove(key);
        }
        meta.put("searchMode", "OFF");
        assertTrue(ChatWebRetrievalStep.matchingPrefetchedWebContents(meta, query, 1).isEmpty());
    }

    @Test
    void ordinalsUseTheOrderInTheUserTurn() {
        String question = "그중 두 번째 것의 공식 문서 링크만 줘.";
        assertEquals("Beta 파일 처리", FollowUpTopicCarryoverHelper.ordinalSubject(
                "첫 번째는 Alpha, 두 번째는 Beta야. 파일 처리를 비교 중이야.", question));
        assertEquals("Alpha", FollowUpTopicCarryoverHelper.ordinalSubject(
                "정정: 첫 번째는 Beta, 두 번째는 Alpha야.", question));
        assertEquals("Beta 파일 처리", FollowUpTopicCarryoverHelper.ordinalSubject(
                "Alpha와 Beta의 파일 처리를 비교해 줘.", question));
        for (String prior : List.of("", "첫 번째는 Alpha", "첫 번째는 Alpha, 두 번째는 Alpha야.", "새 주제야.")) {
            assertNull(FollowUpTopicCarryoverHelper.ordinalSubject(prior, question));
        }
    }

    @Test
    void explicitReplacementEndsTheTopicButReformattingDoesNot() {
        String replacement = "아까 도서관 얘기는 그만하고, 지금은 창작법을 알려 줘.";
        assertTrue(FollowUpTopicCarryoverHelper.startsNewTopic(replacement));
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(replacement, null));
        assertFalse(FollowUpTopicCarryoverHelper.startsNewTopic("표 말고 줄글로 바꿔 줘."));
        assertFalse(FollowUpTopicCarryoverHelper.startsNewTopic("아까 이야기를 이어서 지도도 찾아 줘."));
    }
}
