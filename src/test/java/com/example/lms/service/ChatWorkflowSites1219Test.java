package com.example.lms.service;

import com.example.lms.rag.model.QueryDomain;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mock;

class ChatWorkflowSites1219Test {
    private static List<String> sites(String input, QueryDomain domain, int max, String official) {
        var flow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(flow, "officialDomainsCsv", official);
        ReflectionTestUtils.setField(flow, "detourCheapRetrySiteHintsCsv", "wikipedia.org,namu.wiki,hoyolab.com");
        ReflectionTestUtils.setField(flow, "detourCheapRetryMaxSites", max);
        return ReflectionTestUtils.invokeMethod(flow, "chooseDetourRetrySites", input, domain);
    }

    private static final String OFFICIAL =
            "youtube.com/hoyolab,x.com/hoyoverse,genshin.hoyoverse.com/hoyolab,hoyolab.com";

    @Test
    void preservesControls() {
        assertEquals(List.of("namu.wiki"), sites("다른 게임", QueryDomain.GAME, 1, OFFICIAL));
        assertEquals(List.of("wikipedia.org"), sites("Other", QueryDomain.GAME, 1, OFFICIAL));
        assertEquals(List.of("namu.wiki", "wikipedia.org", "terms.naver.com", "hoyolab.com"),
                sites("다른 게임", QueryDomain.GAME, 4, OFFICIAL));
        assertEquals(List.of("wikipedia.org"), sites(null, QueryDomain.GENERAL, 0, OFFICIAL));
        assertEquals(List.of("hoyolab.com"), sites("Genshin", QueryDomain.GAME, 1, "x.com,twitter.com"));
        assertEquals(List.of("genshin.hoyoverse.com", "hoyolab.com", "hoyoverse.com"),
                sites("genshin", QueryDomain.GAME, 3, OFFICIAL));
    }

    @Test
    void koreanAndEnglishChooseTheSameOfficialSite() {
        for (String spelling : List.of("원신", "genshin", "Genshin", "GENSHIN")) {
            assertEquals(List.of("genshin.hoyoverse.com"), sites(spelling, QueryDomain.GAME, 1, OFFICIAL));
        }
    }

    @Test
    void bothCandidateListsUseTheSameNamePredicate() {
        assertEquals(sites("Genshin", QueryDomain.GAME, 3, OFFICIAL),
                sites("원신", QueryDomain.GAME, 3, OFFICIAL));
    }
}
