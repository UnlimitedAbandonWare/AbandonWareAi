package com.example.lms.service.rag.extract;

import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.util.QueryTypeHeuristics;
import java.net.URI;
import java.util.regex.Pattern;

/** Recognizes a single document selected by the user for analysis. */
public final class RequestedSourceUrl {
    private static final Pattern URL = Pattern.compile("(?i)https?://[^\\s<>\"'`]+");
    private static final Pattern COMMAND = Pattern.compile("(?iu)(?:(?:please\\s+)?"
            + "(?:analy[sz]e|summarize|review|explain|describe|read|open)(?:\\s+(?:this|it|please))?"
            + "|(?:분석|요약|설명|읽어)(?:\\s*(?:해|해줘|해주세요|해\\s*줘|해\\s*주세요|줘|주세요))?)[.?!:]*");
    private static final Pattern FOLLOW_UP_PREFIX = Pattern.compile("그리고|이어서|그럼");
    private static final Pattern ORIGINAL_QUESTION = Pattern.compile(
            "(?s)원문을\\h+참고(?:해서|하여)\\h+다음\\h+질문에\\h+답해\\h*(?:줘|주세요)[.?!。]\\s+.*[\\p{L}\\p{N}].*");
    private static final Pattern REPOSITORY_FOLLOW_UP = Pattern.compile(
            "저장소\\h+링크를\\h+참고(?:해서|하여)\\h+.+(?:설명|정리|요약)해\\h*(?:줘|주세요)[.?!。]*");
    private static final Pattern TRAILING_ORIGINAL_CITATION = Pattern.compile(
            "(?:^|[\\s.!?。！？])(?:이|해당)\\h+원문(?:을|를)\\h+"
                    + "(?:본문(?:에|에서)\\h+)?인용(?:해\\h*(?:줘|주세요)|하세요)[.?!。！？]*$");
    private static final Pattern NEGATED_SOURCE_USE = Pattern.compile(
            "(?:인용하|열|읽|사용하|방문하|참고하|접속하|접근하|가져오)지\\h*(?:마|말)");
    private static final Pattern DOCUMENT_CHECK = Pattern.compile(
            "(?s)(?:이|해당)\\h+(?:공식\\h+)?(?:문서|원문)에서\\h+.*?(?:확인해|확인하고|확인하여|읽어|검증해).*");
    private static final Pattern DOCUMENT_SECTION_READ = Pattern.compile(
            "(?s)(?:이|해당)\\h+(?:공식\\h+)?(?:문서|원문)의\\h+([^!?\\r\\n]{1,90})\\h+"
                    + "(?:설명|항목|절|부분)(?:을|를)\\h+(?:직접\\h+)?읽어\\h*(?:줘|주세요)(?:[.!?。]\\s+.*|[.!?。]*)");
    private static final Pattern QUALIFIED_METHOD = Pattern.compile(
            "(?:java\\.util\\.(?:stream\\.)?)?([A-Za-z_$][\\w$]*)\\.([A-Za-z_$][\\w$]*)");
    private static final Pattern DOCUMENT_CHECK_DENIAL = Pattern.compile(
            "지\\s*(?:마|말)|(?:검색|접속|확인|열람)\\s*없이|(?:안|못)\\s*(?:읽|열|확인|검증)");

    private RequestedSourceUrl() {}

    public static URI fromQuery(String query) {
        if (query == null || query.length() > 2_000) return null;
        var urls = URL.matcher(query);
        if (!urls.find()) return null;
        String before = query.substring(0, urls.start()).strip();
        String after = query.substring(urls.end()).strip();
        String candidate = urls.group();
        if (urls.find()) return null;
        boolean command = before.isEmpty() && after.isEmpty()
                || before.isEmpty() && COMMAND.matcher(after).matches()
                || after.isEmpty() && COMMAND.matcher(before).matches();
        if (command) return publicLocator(candidate);
        boolean trailingCitation = after.isEmpty() && TRAILING_ORIGINAL_CITATION.matcher(before).find()
                && !NEGATED_SOURCE_USE.matcher(before).find();
        boolean documentCheck = before.isEmpty() && (DOCUMENT_CHECK.matcher(after).matches()
                || DOCUMENT_SECTION_READ.matcher(after).matches())
                && !DOCUMENT_CHECK_DENIAL.matcher(after).find();
        if (documentCheck && conflictingApiMember(candidate, after)) return null;
        if (trailingCitation || documentCheck || (before.isEmpty() && ORIGINAL_QUESTION.matcher(after).matches())) {
            return URL.matcher(candidate).find(candidate.indexOf("://") + 3) ? null : publicLocator(candidate);
        }
        if (!(before.isEmpty() || FOLLOW_UP_PREFIX.matcher(before).matches())
                || !REPOSITORY_FOLLOW_UP.matcher(after).matches()) return null;
        URI locator = publicLocator(candidate);
        return locator != null && "github.com".equalsIgnoreCase(locator.getHost()) ? locator : null;
    }

    private static final Pattern COLLECTION_PAGE = Pattern.compile(
            "/en/java/javase/([1-9]\\d?)/docs/api/java\\.base/java/util/(?:stream/)?[A-Za-z_$][\\w$]*\\.html");
    private static final Pattern EDITION = Pattern.compile("(?i)\\b(?:java(?:\\h+se)?|jdk)\\h*(\\d{1,3})(?!\\d)");

    private static final Pattern MEMBER_ANCHOR = Pattern.compile("([A-Za-z_$][\\w$]*)\\([^()]*\\)");

    // The public locator intentionally drops fragments. Check a selected API member before that happens.
    private static boolean conflictingApiMember(String candidate, String instruction) {
        if (candidate.indexOf('#') < 0) return false;
        try {
            URI page = URI.create(candidate);
            if (!"docs.oracle.com".equalsIgnoreCase(page.getHost())
                    || !COLLECTION_PAGE.matcher(page.getRawPath()).matches()) return false;
            var anchor = MEMBER_ANCHOR.matcher(page.getFragment());
            if (!anchor.matches()) return false;
            var method = QUALIFIED_METHOD.matcher(instruction);
            return method.find() && (!anchor.group(1).equals(method.group(2)) || method.find());
        } catch (IllegalArgumentException invalidLocator) {
            return true;
        }
    }

    /** Keep the selected document's identity when claim verification receives the original user wording. */
    public static QueryTypeHeuristics.JavaOfficialSource verificationSource(String question) {
        var page = fromQuery(question);
        if (page == null) {
            var inferred = QueryTypeHeuristics.javaOfficialSource(question);
            if (inferred != null && COLLECTION_PAGE.matcher(inferred.path()).matches()
                    && question.contains("://")) return null;
            return inferred;
        }
        var path = COLLECTION_PAGE.matcher(page.getRawPath());
        if (!path.matches() || !"docs.oracle.com".equalsIgnoreCase(page.getHost())
                || !"https".equalsIgnoreCase(page.getScheme()) || page.getRawQuery() != null
                || requestedMember(page, question) == null) return null;
        var editions = EDITION.matcher(URL.matcher(question).replaceFirst(""));
        while (editions.find()) {
            if (!path.group(1).equals(editions.group(1))) return null;
        }
        return new QueryTypeHeuristics.JavaOfficialSource(page.getHost(), page.getRawPath(), false);
    }

    private static final Pattern ELEMENT_ADMISSION = Pattern.compile(
            "(?iu)(?:중복|같은|동일한)\\h*(?:원소|값|요소|항목)?(?:을|를|도)?\\h*(?:허용|추가|넣|삽입)"
                    + "|(?:accept|allow|insert|add)s?\\h+duplicate(?:s|\\h+elements?)\\b");

    /** Narrow only an unambiguous class page. The reader must still find a unique detail section. */
    public static String requestedMember(URI source, String query) {
        if (source == null || query == null || query.length() > 2_000) return null;
        boolean inferred = !query.contains("://");
        if (inferred) {
            var api = QueryTypeHeuristics.javaOfficialSource(query);
            if (api == null || !api.path().contains("/docs/api/") || !api.matches(source.toString())) return null;
        } else if (!source.equals(fromQuery(query))) {
            return null;
        }
        String instruction = URL.matcher(query).replaceFirst("").strip();
        var section = DOCUMENT_SECTION_READ.matcher(instruction);
        if (section.matches()) {
            var named = QUALIFIED_METHOD.matcher(section.group(1));
            return named.matches() && source.getPath().endsWith("/" + named.group(1) + ".html")
                    ? named.group(2) : null;
        }
        if (!inferred && !DOCUMENT_CHECK.matcher(instruction).matches()) return null;
        var method = QUALIFIED_METHOD.matcher(instruction);
        if (method.find()) {
            if (!source.getPath().endsWith("/" + method.group(1) + ".html")) return null;
            String name = method.group(2);
            return method.find() ? null : name;
        }
        // Collection.add specifies element admission. Maps have a different contract.
        return inferred && !source.getPath().contains("/stream/") && !source.getPath().endsWith("Map.html")
                && ELEMENT_ADMISSION.matcher(instruction).find() ? "add" : null;
    }

    /** Preserve a selected declaration for DOM lookup without exposing its fragment to the HTTP client. */
    public static String requestedDetail(URI source, String query) {
        String member = requestedMember(source, query);
        if (member == null || !"docs.oracle.com".equalsIgnoreCase(source.getHost())
                || !COLLECTION_PAGE.matcher(source.getRawPath()).matches()) return member;
        if (!query.contains("://")) {
            var call = QUALIFIED_METHOD.matcher(query);
            if (call.find() && member.equals(call.group(2)) && query.substring(call.end()).stripLeading().startsWith("()")) {
                return member + "()";
            }
        }
        var urls = URL.matcher(query);
        if (!urls.find() || urls.group().indexOf('#') < 0) return member;
        String fragment = URI.create(urls.group()).getFragment();
        var declaration = MEMBER_ANCHOR.matcher(fragment);
        return declaration.matches() && member.equals(declaration.group(1)) ? fragment : member;
    }

    static URI publicLocator(String url) {
        String clean = RagEvidenceAttributionService.sanitizePublicUrl(url);
        if (clean == null) return null;
        URI target = URI.create(clean);
        String host = target.getHost();
        if (host.endsWith(".") || !host.matches("(?i)[a-z0-9.-]+\\.[a-z][a-z0-9-]*")) return null;
        int port = target.getPort();
        return port < 0 || port == ("https".equals(target.getScheme()) ? 443 : 80) ? target : null;
    }
}
