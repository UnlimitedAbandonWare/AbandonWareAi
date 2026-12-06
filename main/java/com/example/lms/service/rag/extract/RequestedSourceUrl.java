package com.example.lms.service.rag.extract;

import com.example.lms.service.rag.RagEvidenceAttributionService;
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
        if (before.isEmpty() && ORIGINAL_QUESTION.matcher(after).matches()) {
            return URL.matcher(candidate).find(candidate.indexOf("://") + 3) ? null : publicLocator(candidate);
        }
        if (!(before.isEmpty() || FOLLOW_UP_PREFIX.matcher(before).matches())
                || !REPOSITORY_FOLLOW_UP.matcher(after).matches()) return null;
        URI locator = publicLocator(candidate);
        return locator != null && "github.com".equalsIgnoreCase(locator.getHost()) ? locator : null;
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
