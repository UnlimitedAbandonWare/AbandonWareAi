package com.example.lms.service;

import com.example.lms.rag.model.QueryDomain;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.stream.Collectors;

/** 추가 검색에 사용할 사이트와 순서만 정한다. 실행 허용 여부와 시간 예산은 호출부에서 관리한다. */
record DetourRetrySites(String officialDomainsCsv, String detourCheapRetrySiteHintsCsv, int detourCheapRetryMaxSites) {
    List<String> choose(String query, QueryDomain queryDomain) {
        final int maxSites = Math.max(1, this.detourCheapRetryMaxSites);

        LinkedHashSet<String> out = new LinkedHashSet<>();
        String primary = chooseDetourRetrySite(query, queryDomain);
        if (primary != null && !primary.isBlank()) {
            out.add(normalizeSiteHint(primary));
        }

        String q = (query == null) ? "" : query;
        boolean hasKorean = q.codePoints().anyMatch(cp -> cp >= 0xAC00 && cp <= 0xD7A3);

        // Intent-specific high-signal sites
        if (mentionsGenshin(q)) {
            out.add("hoyolab.com");
            out.add("hoyoverse.com");
        }

        if (queryDomain == QueryDomain.GAME || queryDomain == QueryDomain.SUBCULTURE) {
            out.add("namu.wiki");
            out.add("wikipedia.org");
        } else if (queryDomain == QueryDomain.STUDY) {
            out.add("docs.oracle.com");
            out.add("developer.mozilla.org");
            out.add("docs.spring.io");
            out.add("github.com");
        } else if (queryDomain == QueryDomain.GENERAL) {
            out.add("wikipedia.org");
            out.add("terms.naver.com");
        }

        if (hasKorean) {
            out.add("terms.naver.com");
            out.add("namu.wiki");
        }
        out.add("wikipedia.org");

        // Configured site hints (lowest priority)
        for (String s : parseCsv(this.detourCheapRetrySiteHintsCsv)) {
            out.add(normalizeSiteHint(s));
        }

        return out.stream()
                .filter(s -> s != null && !s.isBlank())
                .limit(maxSites)
                .collect(Collectors.toList());
    }

    private String chooseDetourRetrySite(String query, QueryDomain queryDomain) {
        List<String> sites = candidates(queryDomain);
        String q = (query == null ? "" : query);
        boolean hasHangul = q.matches(".*[\uAC00-\uD7A3].*");
        if (mentionsGenshin(q)) {
            for (String s : sites) {
                if (s.contains("hoyolab") || s.contains("hoyoverse")) {
                    return s;
                }
            }
        }

        if (hasHangul) {
            for (String s : sites) {
                if (s.contains("namu.wiki")) {
                    return s;
                }
            }
        }

        for (String s : sites) {
            if (s.contains("wikipedia.org")) {
                return s;
            }
        }

        // 선호 사이트가 없으면 첫 후보 사용
        return sites.get(0);
    }

    private List<String> candidates(QueryDomain queryDomain) {
        List<String> sites = new ArrayList<>();

        // 게임 분야에서는 설정된 공식 도메인을 먼저 후보로 추가한다.
        if (queryDomain == QueryDomain.GAME && officialDomainsCsv != null && !officialDomainsCsv.isBlank()) {
            for (String s : officialDomainsCsv.split(",")) {
                if (s == null) {
                    continue;
                }
                String t = s.trim();
                if (t.isBlank()) {
                    continue;
                }
                // 슬래시 뒤의 경로를 제거하고 도메인 후보만 남긴다.
                int slash = t.indexOf('/');
                if (slash > 0) {
                    t = t.substring(0, slash);
                }
                // 여러 주제를 다루는 동영상·소셜 사이트는 공식 후보에서 제외한다.
                if (t.startsWith("youtube.") || t.equals("youtube.com") || t.equals("x.com")
                        || t.equals("twitter.com")) {
                    continue;
                }
                if (t.contains(".")) {
                    sites.add(t);
                }
            }
        }

        // 추가 검색 사이트 설정을 후보에 이어 붙인다.
        for (String s : detourCheapRetrySiteHintsCsv.split(",")) {
            if (s == null) {
                continue;
            }
            String t = s.trim();
            if (!t.isBlank()) {
                // 검색 연산자가 겹치지 않도록 앞의 site: 표기를 제거한다.
                if (t.startsWith("site:")) {
                    t = t.substring("site:".length());
                }
                sites.add(t);
            }
        }

        // 설정에서 후보를 얻지 못했을 때만 기본 사이트 목록을 사용한다.
        if (sites.isEmpty()) {
            sites.add("wikipedia.org");
            sites.add("namu.wiki");
            sites.add("hoyolab.com");
        }
        return sites;
    }

    private static String normalizeSiteHint(String site) {
        if (site == null) {
            return "";
        }
        String s = site.trim();
        if (s.startsWith("site:")) {
            s = s.substring("site:".length());
        }
        s = s.replace("https://", "").replace("http://", "");
        while (s.endsWith("/")) {
            s = s.substring(0, s.length() - 1);
        }
        return s;
    }

    private static List<String> parseCsv(String csv) {
        if (csv == null || csv.isBlank()) {
            return List.of();
        }
        String[] parts = csv.split(",");
        List<String> out = new ArrayList<>();
        for (String p : parts) {
            if (p == null) {
                continue;
            }
            String s = p.trim();
            if (!s.isBlank()) {
                out.add(s);
            }
        }
        return out;
    }

    private static boolean mentionsGenshin(String query) {
        return query.contains("원신") || query.toLowerCase(Locale.ROOT).contains("genshin");
    }
}
