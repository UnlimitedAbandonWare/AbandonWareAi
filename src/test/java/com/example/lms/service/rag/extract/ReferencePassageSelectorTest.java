package com.example.lms.service.rag.extract;

import org.jsoup.Jsoup;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class ReferencePassageSelectorTest {
    private static final String QUERY = "Python client.run timeout DeadlineExceeded";

    @Test
    void choosesCompleteAdjacentClausesInTheExactDefinition() {
        var page = Jsoup.parse("""
                <html><head><title>Python client reference</title></head><body><main>
                  <nav><h2><code>client.run</code></h2>
                    <p>Timeout always triggers DeadlineExceeded in navigation.</p></nav>
                  <dl><dt id="client.run">client.run()</dt><dd>
                    <p>On timeout the client aborts the request.</p>
                    <p>It propagates DeadlineExceeded to the caller.</p>
                    <p>Handler configuration is described elsewhere.</p>
                  </dd></dl>
                  <dl><dt id="other.run">other.run()</dt><dd>
                    <p>Other timeout reports mention DeadlineExceeded and dynamic settings.</p>
                  </dd></dl>
                </main></body></html>
                """);
        assertThat(ReferencePassageSelector.select(page, QUERY, "client.run")).hasValueSatisfying(passages ->
                assertThat(passages).hasSize(1).first().asString()
                        .contains("Python client reference", "client.run", "aborts the request",
                                "propagates DeadlineExceeded")
                        .doesNotContain("navigation", "dynamic settings", "elsewhere"));
    }

    @Test
    void refusesToJoinAcrossHeadingsOrNestedDefinitions() {
        var page = Jsoup.parse("""
                <article>
                  <h2><code>client.run</code></h2>
                  <p>On timeout the client cancels its own request.</p>
                  <h2><code>other.run</code></h2>
                  <p>DeadlineExceeded is reported by this separate method.</p>
                  <dl><dt id="client.run">client.run()</dt><dd>
                    <p>Timeout aborts the operation.</p>
                    <dl><dt id="other.run">other.run()</dt><dd>
                      <p>During timeout, DeadlineExceeded is deferred in this method.</p>
                    </dd></dl>
                  </dd></dl>
                </article>
                """);
        assertThat(ReferencePassageSelector.select(page, QUERY, "client.run")).hasValueSatisfying(passages ->
                assertThat(passages).isEmpty());
    }

    @Test
    void distinguishesAnotherReferenceFromAnOrdinaryGlossary() {
        var unrelatedReference = Jsoup.parse("""
                <h2><code>other.run</code></h2>
                <p>Unlike Python client.run, other.run raises DeadlineExceeded on timeout.</p>
                """);
        assertThat(ReferencePassageSelector.select(unrelatedReference, QUERY, "client.run"))
                .contains(java.util.List.of());

        var glossary = Jsoup.parse("<dl><dt id=timeout>Timeout</dt><dd>Glossary text.</dd></dl>");
        assertThat(ReferencePassageSelector.select(glossary, QUERY, "client.run")).isEmpty();
    }

    @Test
    void retainsQuotedSentencesAndDoesNotBridgeAnIncompleteParagraph() {
        var page = Jsoup.parse("""
                <h2><code>client.run</code></h2>
                <p>On timeout it logs "stopped."</p>
                <p>It raises DeadlineExceeded.</p>
                <ul><li>Additional notes</li></ul>
                <p>On timeout it logs a warning.</p>
                <p>See this incomplete note</p>
                <p>It may raise DeadlineExceeded elsewhere.</p>
                """);
        assertThat(ReferencePassageSelector.select(page, QUERY, "client.run")).hasValueSatisfying(passages ->
                assertThat(passages).hasSize(1).first().asString()
                        .contains("logs \"stopped.\"", "It raises DeadlineExceeded.")
                        .doesNotContain("elsewhere", "warning"));
    }

    @Test
    void recognizesBoundedSingleReferenceQueriesOnly() {
        assertThat(ReferencePassageSelector.subject(QUERY)).isEqualTo("client.run");
        assertThat(ReferencePassageSelector.subject("compare client.run and other.run for timeout")).isNull();
        assertThat(ReferencePassageSelector.subject("what is a timeout")).isNull();
        assertThat(ReferencePassageSelector.select(Jsoup.parse("<p>unstructured documentation</p>"),
                QUERY, "client.run")).isEmpty();
    }
}
