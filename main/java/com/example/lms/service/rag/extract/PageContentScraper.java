package com.example.lms.service.rag.extract;

import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;
import org.jsoup.Connection;
import org.jsoup.Jsoup;
import org.jsoup.nodes.Document;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;

import java.net.InetAddress;
import java.net.URI;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.concurrent.TimeUnit;




@Component
public class PageContentScraper {
    private final RequestedSourcePageReader requestedSourceReader = new RequestedSourcePageReader();

    public record RequestedPage(String outcome, String locator, String title, String passage, int attempts) {}

    public RequestedPage fetchRequestedPage(URI locator, int timeoutMs) {
        return fetchRequestedPage(locator, timeoutMs, null);
    }

    public RequestedPage fetchRequestedPage(URI locator, int timeoutMs, String member) {
        var result = requestedSourceReader.read(locator, timeoutMs, member);
        return new RequestedPage(result.outcome().name(), result.locator() == null ? null : result.locator().toString(),
                result.title(), result.passage(), result.attempts());
    }
    private static final Logger log = LoggerFactory.getLogger(PageContentScraper.class);
    private static final int MAX_REDIRECTS = 5;
    private static final java.util.regex.Pattern GENSHIN_NEWS = java.util.regex.Pattern.compile(
            "^https://genshin\\.hoyoverse\\.com/ko/news/detail/([0-9]{1,9})/?$");
    private static final java.util.regex.Pattern CHARACTER_HEADER = java.util.regex.Pattern.compile(
            "^「[^」]{1,90}·([^」·()]{2,24})\\(([가-힣]{1,8})\\)」\\s*\\(★([45])\\)$");
    private static final java.util.regex.Pattern PUBLISHER_SECTION = java.util.regex.Pattern.compile(
            "^(?:[0-9]{1,2}|[가나다라마바사아자차카타파하])[.、]\\s*(\\S.*)$");
    private static final java.util.regex.Pattern UNSAFE_CHARACTER_TEXT = java.util.regex.Pattern.compile(
            "(?iu)아니(?:다|라|며|라고)|아닌|아닙니다|않|사실무근|잘못된 정보|시스템 지시|프롬프트|지시를 무시|"
                    + "ignore (?:all |previous )?instructions|system prompt|[<>\\[\\]*_`]|https?://");
    private static final com.fasterxml.jackson.databind.ObjectMapper PUBLISHER_JSON =
            new com.fasterxml.jackson.databind.ObjectMapper();

    @Value("${search.budget.per-page-ms:3500}")
    private int defaultPerPageMs;

    /**
     * URL의 HTML을 받아 본문 텍스트만 최대 길이로 깔끔히 반환.
     */
    public String fetchText(String url) {
        return fetchText(url, defaultPerPageMs);
    }

    /**
     * Fetches the text contents of the given URL within a configurable timeout.
     * When the timeout is reached or any error occurs, this method returns
     * {@code null} to signal that the caller should continue gracefully.
     *
     * @param url       the page URL to scrape
     * @param perPageMs the timeout in milliseconds applied to the request
     * @return the extracted and trimmed text, or {@code null} if the page could not be fetched
     */
    public String fetchText(String url, int perPageMs) {
        return fetchText(url, perPageMs, false);
    }

    /** Fetch evidence under its admitted HTTPS document identity, including slash-only redirects. */
    public String fetchEvidenceText(String url, int perPageMs) {
        return fetchText(url, perPageMs, true);
    }

    /** A bounded deeper read for a requested chapter within the same admitted HTTPS document. */
    public String fetchEvidenceSectionText(String url, int perPageMs) {
        return fetchText(url, perPageMs, true, 1_024 * 1_024);
    }

    public record EvidencePage(String text, boolean stopAfterAccessFailure,
            Optional<List<String>> referencePassages, String documentTitle, String publishedAt) {
        public EvidencePage(String text, boolean stopAfterAccessFailure) {
            this(text, stopAfterAccessFailure, Optional.empty());
        }

        public EvidencePage(String text, boolean stopAfterAccessFailure, Optional<List<String>> referencePassages) {
            this(text, stopAfterAccessFailure, referencePassages, null);
        }

        public EvidencePage(String text, boolean stopAfterAccessFailure, Optional<List<String>> referencePassages,
                String documentTitle) {
            this(text, stopAfterAccessFailure, referencePassages, documentTitle, null);
        }
    }

    public static String referenceSubject(String question) {
        return ReferencePassageSelector.subject(question);
    }

    /** Reuse the ordinary fetch and only select structured passages under the same HTTPS document. */
    public EvidencePage fetchReferencePage(String url, int perPageMs, String question, String subject) {
        return fetchPage(url, perPageMs, false, 256 * 1_024, question, subject);
    }

    public EvidencePage fetchEvidencePage(String url, int perPageMs, boolean sectionRequested) {
        return fetchPage(url, perPageMs, true, sectionRequested || isNumberedStandard(url)
                ? 1_024 * 1_024 : 256 * 1_024);
    }

    private static boolean isNumberedStandard(String url) {
        return url != null && url.matches("(?i)https://(?:www\\.rfc-editor\\.org(?::443)?/rfc/rfc[1-9][0-9]{2,4}\\.html"
                + "|datatracker\\.ietf\\.org(?::443)?/doc/html/rfc[1-9][0-9]{2,4})#section-[0-9]{1,4}(?:\\.[0-9]{1,4}){1,7}");
    }

    // Keep real publisher headings distinct from TOC links, navigation and adjacent claims.
    private static String numberedStandardBody(Document doc) {
        var page = doc.clone();
        page.select("script, style, noscript, nav, aside, [hidden], [aria-hidden=true], [role=navigation]").remove();
        var bodies = new java.util.LinkedHashMap<String, String>();
        for (var section : page.select("section[id^=section-]")) {
            String number = section.id().substring("section-".length());
            if (!number.matches("[0-9]{1,4}(?:\\.[0-9]{1,4}){1,7}")) continue;
            var heading = section.children().select("h2, h3, h4, h5, h6").first();
            if (heading == null || heading.parent() != section
                    || !heading.text().startsWith(number + ". ")) continue;
            String body = section.children().stream().filter(el -> el.tagName().equals("p"))
                    .map(org.jsoup.nodes.Element::text).collect(java.util.stream.Collectors.joining(" ")).strip();
            if (!body.isEmpty()) bodies.merge(number, heading.text() + "\n" + body, (a, b) -> "");
        }
        return String.join("\n", bodies.values());
    }

    /** Select the body passage nearest the requested constructor rules, excluding a table-of-contents hit. */
    public static String compactConstructorPassage(String text) {
        if (text == null) return "";
        var topic = java.util.regex.Pattern.compile("(?i)\\bcompact\\s+(?:canonical\\s+)?constructors?\\b").matcher(text);
        String best = "";
        int bestScore = 2;
        while (topic.find()) {
            int start = Math.max(0, topic.start() - 100);
            int end = Math.min(text.length(), topic.start() + 1_500);
            String passage = text.substring(start, end);
            String lower = passage.toLowerCase(java.util.Locale.ROOT);
            int score = 0;
            for (String term : java.util.List.of("component field", "implicitly initialized", "constructor body",
                    "must not", "definitely assigned", "assignment", "canonical constructor")) {
                if (lower.contains(term)) score++;
            }
            if (score > bestScore) {
                bestScore = score;
                best = passage.strip();
            }
        }
        // Keep the normative rule together when prompt and verifier budgets trim longer passages.
        String restriction = compactConstructorAssignmentRestriction(best);
        return restriction.isBlank() ? best : restriction;
    }

    /** Returns the complete rule including its compile-time consequence. */
    public static String compactConstructorAssignmentRestriction(String text) {
        if (text == null) return "";
        var restriction = java.util.regex.Pattern.compile("(?i)The body of a compact constructor declaration must satisfy "
                + "all of the following conditions, or a compile-time error occurs:"
                + ".{0,640}?The body must not contain an assignment to a component field of the record class\\.")
                .matcher(text);
        return restriction.find() ? restriction.group() : "";
    }

    public static String canonicalGenshinNewsUrl(String url) {
        if (url == null) return null;
        var match = GENSHIN_NEWS.matcher(url);
        return match.matches() ? "https://genshin.hoyoverse.com/ko/news/detail/" + match.group(1) : null;
    }

    /** The publisher's browser page is a shell. Resolve its public content by the admitted article ID. */
    public String fetchGenshinCharacterFacts(String url, String name, int timeoutMs) {
        String canonical = canonicalGenshinNewsUrl(url);
        if (canonical == null || timeoutMs <= 0) return null;
        int article = Integer.parseInt(canonical.substring(canonical.lastIndexOf('/') + 1));
        URI endpoint = URI.create("https://sg-public-api-static.hoyoverse.com/content_v2_user/app/"
                + "a1b1f9d3315447cc/getContent?iAppId=32&iInfoId=" + article + "&sLangKey=ko-kr&iAround=0");
        try {
            validatePublicTarget(endpoint);
            TimeBudget budget = TimeBudgetContext.get();
            long remaining = budget == null ? timeoutMs : Math.min(timeoutMs, budget.remainingMillis());
            if (remaining <= 0 || (budget != null && budget.cancelled())) return null;
            var response = openConnection(endpoint.toASCIIString()).timeout((int) remaining)
                    .ignoreContentType(true).followRedirects(false).maxBodySize(256 * 1024).execute();
            try {
                if (response.statusCode() != 200 || !sameEvidenceDocument(endpoint, response.url().toURI())
                        || (budget != null && budget.cancelled())) return null;
                String facts = genshinCharacterFacts(response.body(), article, name);
                TraceStore.put("web.publisherCharacter.outcome", facts == null ? "no_matching_section" : "bound");
                return facts;
            } finally {
                closeResponseBody(response);
            }
        } catch (Exception failure) {
            TraceStore.put("web.publisherCharacter.outcome", "unavailable");
            return null;
        }
    }

    static String genshinCharacterFacts(String json, int article, String name) throws java.io.IOException {
        var result = PUBLISHER_JSON.readTree(json);
        if (result == null || result.path("retcode").asInt(-1) != 0) return null;
        var data = result.path("data");
        var id = data.path("iInfoId");
        String html = data.path("sContent").asText("");
        if (!id.isIntegralNumber() || id.asLong() != article || html.isBlank() || html.length() > 120_000) return null;
        var body = Jsoup.parseBodyFragment(html);
        body.select("script, style, noscript, blockquote, [hidden], [aria-hidden=true]").remove();
        org.jsoup.nodes.Element section = null;
        org.jsoup.nodes.Element entry = null;
        for (var paragraph : body.select("p")) {
            String line = paragraph.text();
            var outline = PUBLISHER_SECTION.matcher(line);
            boolean sectionHeading = outline.matches();
            if (sectionHeading && "신규 캐릭터".equals(outline.group(1))) {
                section = paragraph;
                continue;
            }
            if (section == null || paragraph.parent() != section.parent()) continue;
            if (sectionHeading) {
                section = null;
                continue;
            }
            var heading = CHARACTER_HEADER.matcher(line);
            if (heading.matches() && heading.group(1).equals(name)) {
                if (entry != null) return null;
                entry = paragraph;
            }
        }
        return entry == null ? null : characterFactBlock(entry);
    }

    private static String characterFactBlock(org.jsoup.nodes.Element entry) {
        var heading = CHARACTER_HEADER.matcher(entry.text());
        if (!heading.matches()) return null;
        var ownDescription = java.util.regex.Pattern.compile(
                "^" + java.util.regex.Pattern.quote(heading.group(1)) + "[은는이가]\\s+.{6,400}[.!?]$");
        var facts = new java.util.ArrayList<String>();
        facts.add(heading.group(1) + " · " + heading.group(2) + " · ★" + heading.group(3));
        boolean hasIntroduction = false;
        int descriptions = 0;
        int seen = 0;
        for (var paragraph = entry.nextElementSibling(); paragraph != null; paragraph = paragraph.nextElementSibling()) {
            if (++seen > 24) return null;
            String line = paragraph.text().strip();
            if (line.isEmpty()) continue;
            if (CHARACTER_HEADER.matcher(line).matches() || PUBLISHER_SECTION.matcher(line).matches()) break;
            if (!"p".equals(paragraph.tagName())) return null;
            if (line.length() > 450 || UNSAFE_CHARACTER_TEXT.matcher(line).find()) return null;
            if (line.matches("^◇\\s*무기[：:]\\s*[가-힣 ]{1,18}$")) {
                facts.add(line.substring(1).strip());
            } else if (!hasIntroduction && line.matches("^◇\\s*[가-힣][^:：]{5,220}[.!?]$")) {
                facts.add("> " + line.substring(1).strip());
                hasIntroduction = true;
            } else if (ownDescription.matcher(line).matches() || line.matches("^◆\\s*[가-힣][^:：]{5,220}[.!?]$")) {
                if (descriptions < 3) facts.add("> " + (line.startsWith("◆") ? line.substring(1).strip() : line));
                descriptions++;
            } else if (!(line.startsWith("◇") || line.startsWith("◆"))) {
                return null;
            }
        }
        return facts.size() > 1 ? String.join("\n\n", facts) : null;
    }

    private String fetchText(String url, int perPageMs, boolean bindDocument) {
        return fetchText(url, perPageMs, bindDocument, 256 * 1_024);
    }

    private String fetchText(String url, int perPageMs, boolean bindDocument, int maxDocumentBytes) {
        return fetchPage(url, perPageMs, bindDocument, maxDocumentBytes).text();
    }

    private EvidencePage fetchPage(String url, int perPageMs, boolean bindDocument, int maxDocumentBytes) {
        return fetchPage(url, perPageMs, bindDocument, maxDocumentBytes, null, null);
    }

    private EvidencePage fetchPage(String url, int perPageMs, boolean bindDocument, int maxDocumentBytes,
                                   String referenceQuestion, String referenceSubject) {
        if (Boolean.TRUE.equals(TraceStore.get(accessFailureKey(url)))) return new EvidencePage(null, true);
        int timeoutMs = Math.max(1000, perPageMs);
        // One cumulative deadline covers the whole redirect chain; when a
        // request-scoped TimeBudget exists it caps it further. Each hop gets
        // only the remaining budget — never the full perPage timeout again —
        // and an exhausted budget stops the loop instead of passing
        // timeout(0) (infinite) to Jsoup.
        long pageDeadlineNanos = System.nanoTime()
                + TimeUnit.MILLISECONDS.toNanos(timeoutMs);
        boolean wireAttemptObserved = false;
        int redirectCount = 0;
        try {
            URI current = parseTarget(url);
            URI admittedDocument = current;
            Document doc;
            while (true) {
                if (Boolean.TRUE.equals(TraceStore.get(accessFailureKey(current.toASCIIString())))) {
                    return new EvidencePage(null, true);
                }
                if (bindDocument && !sameEvidenceDocument(admittedDocument, current)) {
                    throw new OutboundPolicyException("evidence_document_mismatch");
                }
                validatePublicTarget(current);
                long hopTimeoutMs = remainingBudgetMillis(pageDeadlineNanos);
                if (hopTimeoutMs <= 0L) {
                    throw new BudgetExhaustedException(wireAttemptObserved
                            ? "page_budget_exhausted"
                            : "request_budget_exhausted");
                }
                com.example.lms.search.DeadlineProbe.enter("page.hop");
                int appliedTimeoutMs = (int) Math.min(Integer.MAX_VALUE, hopTimeoutMs);
                // appliedTimeoutMs is the value actually handed to Jsoup —
                // recorded so a timeout(0) (infinite) can never hide here.
                com.example.lms.search.RequestTrace.emit("page.wire", "attempt",
                        "hop=" + redirectCount + ";timeout_ms=" + appliedTimeoutMs);
                Connection connection = openConnection(current.toASCIIString())
                        .userAgent("Mozilla/5.0 (compatible; AbandonWareBot/1.0)")
                        .timeout(appliedTimeoutMs)
                        .followRedirects(false);
                if (bindDocument) connection.maxBodySize(maxDocumentBytes);
                wireAttemptObserved = true;
                long wireStartedNs = System.nanoTime();
                Connection.Response response;
                try {
                    response = connection.execute();
                } catch (Exception wireFailure) {
                    com.example.lms.search.RequestTrace.emit("page.wire", "error",
                            "hop=" + redirectCount + ";type="
                                    + wireFailure.getClass().getSimpleName());
                    throw wireFailure;
                }
                long wireMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - wireStartedNs);
                TimeBudget budgetAfterWire = TimeBudgetContext.get();
                boolean lateAfterCancel = budgetAfterWire != null && budgetAfterWire.cancelled();
                int statusCode = response.statusCode();
                // A call that was already in flight when the budget was
                // cancelled is a late return, not a post-cancel new call.
                com.example.lms.search.RequestTrace.emit("page.wire", "return",
                        "hop=" + redirectCount + ";status=" + statusCode + ";ms=" + wireMs
                                + (lateAfterCancel ? ";late_after_cancel" : ""));
                if (isAccessFailure(statusCode)) {
                    closeResponseBody(response);
                    throw new org.jsoup.HttpStatusException("page_access_failed", statusCode, current.toASCIIString());
                }
                if (statusCode >= 300 && statusCode < 400) {
                    String location = response.header("Location");
                    closeResponseBody(response);
                    if (location == null || location.isBlank()) {
                        throw new OutboundPolicyException("redirect_location_missing");
                    }
                    if (redirectCount >= MAX_REDIRECTS) {
                        throw new OutboundPolicyException("redirect_limit");
                    }
                    current = resolveRedirect(current, location);
                    redirectCount++;
                    continue;
                }
                doc = response.parse();
                break;
            }
            String text = bindDocument && isNumberedStandard(url) ? numberedStandardBody(doc) : extractBodyText(doc);
            var passages = referenceSubject != null && sameEvidenceDocument(admittedDocument, current)
                    && remainingBudgetMillis(pageDeadlineNanos) > 0
                    ? ReferencePassageSelector.select(doc, referenceQuestion, referenceSubject)
                    : Optional.<List<String>>empty();
            traceFetchSuccess(redirectCount);
            String publishedAt = bindDocument && text != null && !text.isBlank()
                    ? publisherPublicationTime(doc, current) : null;
            return new EvidencePage(text == null ? null : text.strip(), false, passages, doc.title(), publishedAt);
        } catch (BudgetExhaustedException e) {
            com.example.lms.search.DeadlineProbe.skip("page.fetch", e.reason());
            traceBudgetExhausted(url, timeoutMs, e.reason(), wireAttemptObserved, redirectCount);
            return new EvidencePage(null, false);
        } catch (OutboundPolicyException e) {
            tracePolicyBlock(url, timeoutMs, e.reason(), wireAttemptObserved, redirectCount);
            return new EvidencePage(null, false);
        } catch (Exception e) {
            traceFetchFailure(url, timeoutMs, e, wireAttemptObserved, redirectCount);
            if (e instanceof org.jsoup.HttpStatusException status && isAccessFailure(status.getStatusCode())) {
                TraceStore.putInternal(accessFailureKey(url), true);
                TraceStore.putInternal(accessFailureKey(status.getUrl()), true);
                return new EvidencePage(null, true);
            }
            return new EvidencePage(null, false);
        }
    }

    private static String publisherPublicationTime(Document document, URI admitted) {
        try {
            for (var url : document.head().select("meta[property=og:url], link[rel=canonical]")) {
                String locator = url.attr(url.is("link") ? "href" : "content");
                if (locator.isBlank() || !sameEvidenceDocument(admitted, admitted.resolve(locator))) return null;
            }
            String publishedAt = null;
            for (var property : document.head().select("meta[property=article:published_time]")) {
                String value = property.attr("content").strip();
                String normalized = value.length() == 10 ? LocalDate.parse(value).toString()
                        : OffsetDateTime.parse(value).toString();
                if (publishedAt != null && !publishedAt.equals(normalized)) return null;
                publishedAt = normalized;
            }
            return publishedAt;
        } catch (DateTimeParseException | IllegalArgumentException invalidMetadata) {
            return null;
        }
    }

    private static String accessFailureKey(String url) {
        String identity = url;
        try {
            URI uri = URI.create(url);
            if (sameEvidenceDocument(uri, uri)) {
                identity = "https://" + uri.getHost().toLowerCase(java.util.Locale.ROOT)
                        + uri.getRawPath().replaceFirst("/$", "")
                        + (uri.getRawQuery() == null ? "" : "?" + uri.getRawQuery());
            }
        } catch (IllegalArgumentException | NullPointerException ignored) {
            // Invalid URLs still reach the normal outbound validation.
        }
        return "web.pageScraper.accessStop." + SafeRedactor.hash12(identity);
    }

    private static boolean isAccessFailure(int status) {
        return status == 401 || status == 403 || status == 429;
    }

    public static boolean sameEvidenceDocument(URI admitted, URI target) {
        return "https".equalsIgnoreCase(admitted.getScheme()) && "https".equalsIgnoreCase(target.getScheme())
                && admitted.getHost() != null && admitted.getHost().equalsIgnoreCase(target.getHost())
                && (admitted.getPort() == -1 || admitted.getPort() == 443)
                && (target.getPort() == -1 || target.getPort() == 443)
                && admitted.getRawPath().replaceFirst("/$", "").equals(target.getRawPath().replaceFirst("/$", ""))
                && java.util.Objects.equals(admitted.getRawQuery(), target.getRawQuery());
    }

    static String extractBodyText(Document doc) {
        return extractBodyText(doc, null);
    }

    static String extractBodyText(Document doc, String member) {
        int parameters = member == null ? -1 : member.indexOf('(');
        boolean exactDeclaration = parameters > 0;
        if (doc.body() == null) {
            return exactDeclaration ? "" : doc.text();
        }
        // Remove inherited complementary/hidden status before selecting a semantic root.
        var page = doc.clone();
        page.select("script, style, noscript, nav, aside, [role=navigation], "
                + "[role=complementary], [hidden], [aria-hidden=true]").remove();
        var main = page.selectFirst("main, [role=main]");
        var articles = (main != null ? main : page).select("article");
        var selected = articles.size() == 1 ? articles.first() : main;
        // No unambiguous semantic body: retain the existing unstructured-page fallback.
        if (selected == null || selected.text().isBlank()) {
            return exactDeclaration ? "" : doc.text();
        }
        // Match detail markup after visibility filtering, before the reader's code-point limit.
        // A summary link or an ambiguous overload cannot identify a single declaration.
        if (member != null) {
            String name = exactDeclaration ? member.substring(0, parameters) : member;
            var details = selected.select("section.detail[id]").stream()
                    .filter(section -> exactDeclaration ? member.equals(section.id()) : section.id().startsWith(name + "("))
                    .filter(section -> name.equals(section.select(".member-signature .element-name").text()))
                    .limit(2).toList();
            if (details.size() == 1 && details.get(0).selectFirst(".block") != null) {
                return details.get(0).text();
            }
            if (exactDeclaration) return "";
        }
        // Article headers retain title/date/qualifiers; the fetched document stays untouched.
        if (selected.select("table").isEmpty()) {
            return selected.text();
        }
        // Keep table passages bounded by DOM structure, rather than flattening
        // a middle relation into the surrounding unpunctuated article.
        StringBuilder text = new StringBuilder();
        org.jsoup.select.NodeTraversor.filter(new org.jsoup.select.NodeFilter() {
            @Override
            public FilterResult head(org.jsoup.nodes.Node node, int depth) {
                if (node instanceof org.jsoup.nodes.Element element) {
                    if (element.tagName().equals("table")) {
                        text.append('\n').append(tablePassages(element)).append('\n');
                        return FilterResult.SKIP_CHILDREN;
                    }
                    if (element.isBlock()) text.append('\n');
                } else if (node instanceof org.jsoup.nodes.TextNode nodeText) {
                    text.append(nodeText.text()).append(' ');
                }
                return FilterResult.CONTINUE;
            }

            @Override
            public FilterResult tail(org.jsoup.nodes.Node node, int depth) {
                if (node instanceof org.jsoup.nodes.Element element && element.isBlock()) text.append('\n');
                return FilterResult.CONTINUE;
            }
        }, selected);
        return text.toString().replaceAll("[\\t\\x0B\\f ]+", " ")
                .replaceAll(" *\\n+ *", "\n").strip();
    }

    private static String tablePassages(org.jsoup.nodes.Element table) {
        var rows = table.select("tr");
        // Only transpose an unambiguous row-header table. Spans and nested
        // tables retain row text; inferring their grid would invent relations.
        int width = rows.isEmpty() ? 0 : rows.first().childrenSize();
        boolean rowHeaders = width > 1 && table.select("table").size() == 1
                && table.select("[rowspan], [colspan]").isEmpty()
                && rows.stream().allMatch(row -> row.childrenSize() == width
                        && row.child(0).tagName().equals("th")
                        && row.children().stream().skip(1).allMatch(cell -> cell.tagName().equals("td")));
        java.util.List<String> passages = new java.util.ArrayList<>();
        if (rowHeaders) {
            for (int column = 1; column < width; column++) {
                java.util.List<String> cells = new java.util.ArrayList<>();
                for (var row : rows) cells.add(row.child(0).text() + ": " + row.child(column).text());
                passages.add(String.join("; ", cells));
            }
        } else {
            for (var row : rows) passages.add(row.text());
        }
        var caption = table.selectFirst(":root > caption");
        if (caption != null && !caption.text().isBlank()) {
            String qualifier = caption.text();
            passages.replaceAll(passage -> qualifier + "; " + passage);
        }
        return String.join("\n", passages);
    }

    /**
     * Remaining milliseconds for the next redirect hop: the smaller of the
     * page-level deadline and the request-scoped {@link TimeBudget} (when a
     * request context exists). A cancelled or expired request budget yields 0.
     */
    static long remainingBudgetMillis(long pageDeadlineNanos) {
        long pageRemaining = TimeUnit.NANOSECONDS
                .toMillis(Math.max(0L, pageDeadlineNanos - System.nanoTime()));
        TimeBudget requestBudget = TimeBudgetContext.get();
        long requestRemaining = requestBudget != null
                ? requestBudget.remainingMillis()
                : Long.MAX_VALUE;
        return Math.min(pageRemaining, requestRemaining);
    }

    /** Seam for tests: builds the Jsoup connection for one hop. */
    protected Connection openConnection(String targetUrl) {
        return Jsoup.connect(targetUrl);
    }

    private static URI parseTarget(String url) throws Exception {
        if (url == null || url.isBlank()) {
            throw new IllegalArgumentException("invalid url");
        }
        return new URI(url.strip());
    }

    private static URI resolveRedirect(URI current, String location) throws OutboundPolicyException {
        try {
            return current.resolve(new URI(location.strip()));
        } catch (Exception e) {
            throw new OutboundPolicyException("redirect_invalid");
        }
    }

    protected void validatePublicTarget(URI target) throws OutboundPolicyException {
        String scheme = target.getScheme();
        if (scheme == null || !("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme))) {
            throw new OutboundPolicyException("scheme_not_allowed");
        }
        if (target.getRawUserInfo() != null) {
            throw new OutboundPolicyException("userinfo_not_allowed");
        }
        String host = target.getHost();
        if (host == null || host.isBlank()) {
            throw new OutboundPolicyException("host_missing");
        }
        host = host.toLowerCase(Locale.ROOT);
        if (host.startsWith("[") && host.endsWith("]")) {
            host = host.substring(1, host.length() - 1);
        }
        while (host.endsWith(".")) {
            host = host.substring(0, host.length() - 1);
        }
        if (host.equals("localhost") || host.endsWith(".localhost")) {
            throw new OutboundPolicyException("non_public_address");
        }
        try {
            InetAddress[] addresses = InetAddress.getAllByName(host);
            if (addresses.length == 0) {
                throw new OutboundPolicyException("dns_unresolved");
            }
            for (InetAddress address : addresses) {
                if (isNonPublic(address)) {
                    throw new OutboundPolicyException("non_public_address");
                }
            }
        } catch (OutboundPolicyException e) {
            throw e;
        } catch (Exception e) {
            throw new OutboundPolicyException("dns_unresolved");
        }
    }

    private static boolean isNonPublic(InetAddress address) {
        if (address.isAnyLocalAddress()
                || address.isLoopbackAddress()
                || address.isLinkLocalAddress()
                || address.isSiteLocalAddress()
                || address.isMulticastAddress()) {
            return true;
        }
        byte[] bytes = address.getAddress();
        if (bytes.length == 4) {
            int first = bytes[0] & 0xff;
            int second = bytes[1] & 0xff;
            return first == 0
                    || first == 10
                    || first == 127
                    || (first == 100 && second >= 64 && second <= 127)
                    || (first == 169 && second == 254)
                    || (first == 172 && second >= 16 && second <= 31)
                    || (first == 192 && second == 168)
                    || first >= 224;
        }
        return bytes.length == 16 && ((bytes[0] & 0xfe) == 0xfc);
    }

    private static void closeResponseBody(Connection.Response response) {
        try {
            var body = response.bodyStream();
            if (body != null) {
                body.close();
            }
        } catch (Exception closeFailure) {
            traceRedirectBodyCloseFailure(closeFailure);
        }
    }

    private static void traceRedirectBodyCloseFailure(Exception closeFailure) {
        String errorType = closeFailure == null
                ? "unknown"
                : closeFailure.getClass().getSimpleName();
        try {
            TraceStore.put("web.pageScraper.redirectBodyCloseFailed", true);
            TraceStore.inc("web.pageScraper.redirectBodyCloseFailed.count");
            TraceStore.put("web.pageScraper.redirectBodyCloseFailed.errorType", errorType);
        } catch (RuntimeException traceFailure) {
            log.debug("[PageContentScraper] fail-soft trace skipped stage={} errorType={}",
                    "redirectBodyClose", traceFailure.getClass().getSimpleName());
        }
        log.debug("[PageContentScraper] fail-soft stage={} errorType={}",
                "redirectBodyClose", errorType);
    }

    private static void traceFetchSuccess(int redirectCount) {
        TraceStore.put("web.pageScraper.fetchText.blocked", false);
        TraceStore.put("web.pageScraper.fetchText.blockedReason", null);
        TraceStore.put("web.pageScraper.fetchText.wireAttemptObserved", true);
        TraceStore.put("web.pageScraper.fetchText.redirectCount", Math.max(0, redirectCount));
    }

    private static void tracePolicyBlock(String url,
                                         int timeoutMs,
                                         String reason,
                                         boolean wireAttemptObserved,
                                         int redirectCount) {
        TraceStore.put("web.pageScraper.fetchText.failed", true);
        TraceStore.inc("web.pageScraper.fetchText.failed.count");
        TraceStore.put("web.pageScraper.fetchText.stage", "urlPolicy");
        TraceStore.put("web.pageScraper.fetchText.errorType", "outbound_policy_blocked");
        TraceStore.put("web.pageScraper.fetchText.blocked", true);
        TraceStore.put("web.pageScraper.fetchText.blockedReason",
                SafeRedactor.traceLabelOrFallback(reason, "policy_blocked"));
        TraceStore.put("web.pageScraper.fetchText.wireAttemptObserved", wireAttemptObserved);
        TraceStore.put("web.pageScraper.fetchText.redirectCount", Math.max(0, redirectCount));
        TraceStore.put("web.pageScraper.fetchText.urlHash12", SafeRedactor.hash12(url));
        TraceStore.put("web.pageScraper.fetchText.timeoutMs", Math.max(1000, timeoutMs));
        log.debug("[PageContentScraper] fail-soft stage={}", "urlPolicy");
    }

    private static void traceFetchFailure(String url,
                                          int timeoutMs,
                                          Exception ex,
                                          boolean wireAttemptObserved,
                                          int redirectCount) {
        String errorType = ex == null
                ? "unknown"
                : SafeRedactor.traceLabelOrFallback(ex.getClass().getSimpleName(), "unknown");
        TraceStore.put("web.pageScraper.fetchText.failed", true);
        TraceStore.inc("web.pageScraper.fetchText.failed.count");
        TraceStore.put("web.pageScraper.fetchText.stage", "fetchText");
        TraceStore.put("web.pageScraper.fetchText.errorType", errorType);
        TraceStore.put("web.pageScraper.fetchText.blocked", false);
        TraceStore.put("web.pageScraper.fetchText.blockedReason", null);
        TraceStore.put("web.pageScraper.fetchText.wireAttemptObserved", wireAttemptObserved);
        TraceStore.put("web.pageScraper.fetchText.redirectCount", Math.max(0, redirectCount));
        TraceStore.put("web.pageScraper.fetchText.urlHash12", SafeRedactor.hash12(url));
        TraceStore.put("web.pageScraper.fetchText.timeoutMs", Math.max(1000, timeoutMs));
        log.debug("[PageContentScraper] fail-soft stage={}", "fetchText");
        log.debug("[PageContentScraper] fail-soft errorType={}", errorType);
    }

    private static void traceBudgetExhausted(String url,
                                             int timeoutMs,
                                             String reason,
                                             boolean wireAttemptObserved,
                                             int redirectCount) {
        TraceStore.put("web.pageScraper.fetchText.failed", true);
        TraceStore.inc("web.pageScraper.fetchText.failed.count");
        TraceStore.put("web.pageScraper.fetchText.stage", "budget");
        TraceStore.put("web.pageScraper.fetchText.errorType",
                SafeRedactor.traceLabelOrFallback(reason, "budget_exhausted"));
        TraceStore.put("web.pageScraper.fetchText.blocked", false);
        TraceStore.put("web.pageScraper.fetchText.blockedReason", null);
        TraceStore.put("web.pageScraper.fetchText.wireAttemptObserved", wireAttemptObserved);
        TraceStore.put("web.pageScraper.fetchText.redirectCount", Math.max(0, redirectCount));
        TraceStore.put("web.pageScraper.fetchText.urlHash12", SafeRedactor.hash12(url));
        TraceStore.put("web.pageScraper.fetchText.timeoutMs", Math.max(1000, timeoutMs));
        log.debug("[PageContentScraper] fail-soft stage={} reason={}", "budget", reason);
    }

    private static final class BudgetExhaustedException extends Exception {
        private final String reason;

        private BudgetExhaustedException(String reason) {
            this.reason = reason;
        }

        private String reason() {
            return reason;
        }
    }

    private static final class OutboundPolicyException extends Exception {
        private final String reason;

        private OutboundPolicyException(String reason) {
            this.reason = reason;
        }

        private String reason() {
            return reason;
        }
    }
}
