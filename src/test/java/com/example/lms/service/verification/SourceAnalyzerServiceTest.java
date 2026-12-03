package com.example.lms.service.verification;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.example.lms.domain.enums.SourceCredibility;
import com.example.lms.service.rag.auth.AuthorityScorer;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.support.StaticListableBeanFactory;

class SourceAnalyzerServiceTest {
    private static final String QUESTION = "What does the company do?";
    private static final String PUBLISHER = "https://publisher.example/releases/press-leakproof";
    private static final String APPLE = "https://developer.apple.com/documentation/leakproof-pipes";

    @Test
    void reviewedPublicationHostsMatchExactlyAndRespectExplicitOverrides() {
        var analyzer = analyzerWithAuthorities("", "");
        String release = "https://www.python.org/downloads/release/python-3140/";
        String proposal = "https://peps.python.org/pep-0779/";
        assertEquals(SourceCredibility.OFFICIAL, analyzer.analyze("", release));
        assertEquals(SourceCredibility.OFFICIAL, analyzer.analyze("", proposal));
        assertEquals(SourceCredibility.COMMUNITY,
                analyzer.analyze("", "https://community.python.org/t/example"));
        assertEquals(SourceCredibility.COMMUNITY,
                analyzer.analyze("", "https://www.python.org.example.test/downloads/"));
        assertEquals(SourceCredibility.UNKNOWN,
                analyzerWithAuthorities("python.org", "").analyze("", release));
        assertEquals(SourceCredibility.UNKNOWN,
                analyzerWithAuthorities("", "python.org:0.55").analyze("", release));
    }

    private static SourceAnalyzerService analyzerWithAuthorities(String communityOverride, String communityWeights) {
        var scorer = new AuthorityScorer("", "", "", communityWeights, "", "", "", communityOverride, "",
                1.0, 0.85, 0.80, 0.70, 0.55, 0.25);
        var beans = new StaticListableBeanFactory();
        beans.addBean("authorityScorer", scorer);
        return new SourceAnalyzerService(beans.getBeanProvider(AuthorityScorer.class));
    }

    @Test
    void locatorWordsDoNotOverrideWeightedAuthority() {
        AuthorityScorer scorer = mock(AuthorityScorer.class);
        when(scorer.weightFor(PUBLISHER)).thenReturn(1.0);
        StaticListableBeanFactory beans = new StaticListableBeanFactory();
        beans.addBean("authorityScorer", scorer);
        var analyzer = new SourceAnalyzerService(beans.getBeanProvider(AuthorityScorer.class));

        assertEquals(SourceCredibility.OFFICIAL,
                analyzer.analyze(QUESTION, "The publisher produces web comics. " + PUBLISHER));
        assertEquals(SourceCredibility.FAN_MADE_SPECULATION,
                analyzer.analyze(QUESTION, "This might be an unconfirmed leak. " + PUBLISHER));
    }

    @Test
    void locatorsAreExcludedButVisibleLinkTextAndCommunitySignalsRemain() {
        var analyzer = new SourceAnalyzerService(new StaticListableBeanFactory().getBeanProvider(AuthorityScorer.class));

        assertEquals(SourceCredibility.OFFICIAL,
                analyzer.analyze(QUESTION, "[API documentation](" + APPLE + ")"));
        assertEquals(SourceCredibility.FAN_MADE_SPECULATION,
                analyzer.analyze(QUESTION, "[Unconfirmed leak](" + APPLE + ")"));
        assertEquals(SourceCredibility.FAN_MADE_SPECULATION,
                analyzer.analyze(QUESTION, "[A forum post](https://www.reddit.com/r/example/comments/123/)"));
    }

    @Test
    void markdownClosingDelimiterPreservesAdjacentVisibleSpeculation() {
        var analyzer = new SourceAnalyzerService(new StaticListableBeanFactory().getBeanProvider(AuthorityScorer.class));

        assertEquals(SourceCredibility.FAN_MADE_SPECULATION,
                analyzer.analyze(QUESTION, "[Release](" + APPLE + ")unconfirmed."));
        assertEquals(SourceCredibility.OFFICIAL,
                analyzer.analyze(QUESTION,
                        "[Release](https://developer.apple.com/documentation/release_(leakproof))"));
    }

    @Test
    void differentFieldsAndIncidentalWordsDoNotEstablishConflict() {
        var analyzer = new SourceAnalyzerService(new StaticListableBeanFactory().getBeanProvider(AuthorityScorer.class));

        assertEquals(SourceCredibility.UNKNOWN, analyzer.analyze("출시일과 가격은?", "출시일은 발표됐고 가격은 미정입니다."));
        assertEquals(SourceCredibility.UNKNOWN, analyzer.analyze("발표 내용은?", "정상 동작을 발표했으며 부정 사용을 방지합니다."));
        assertEquals(SourceCredibility.FAN_MADE_SPECULATION,
                analyzer.analyze("가격은?", "가격은 유출 자료를 바탕으로 한 추정입니다."));
    }
}
