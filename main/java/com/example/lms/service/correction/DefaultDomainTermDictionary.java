package com.example.lms.service.correction;

import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Service;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;



@Service("defaultDomainTermDictionary")
@Primary
public class DefaultDomainTermDictionary implements DomainTermDictionary {

    private static final Pattern TECHNICAL_TOKEN = Pattern.compile("[\\p{L}\\p{N}]+(?:[._+/@:-][\\p{L}\\p{N}]+)*");

	    private static final Map<String, Set<String>> DICTIONARY = Map.of(
	            // 원신 관련 보호어(교정 단계에서 보존)
	            "원신", Set.of(
	                    "원신", "젠신", "genshin",
	                    "스커크", "Skirk", "skirk",
	                    "마비카", "Mavuika", "mavuika", "마키바",
	                    "푸리나", "폰타인", "다이루크", "클로린드", "향릉"
	            ),
	            // 기관/회사/위탁/지원금 키워드 (게임 도메인 오염 방지)
	            "기관/회사", Set.of("메이크인", "Make In", "make in", "MakeIn", "makein"),
	            // 실존 인물/요리사(게임 비도메인 힌트)
	            "요리/인물", Set.of("에스코피에", "에스코피", "Auguste Escoffier", "escoffier"),
	            "붕괴 스타레일", Set.of("페나코니", "아케론", "반디")
	    );

    @Override
    public Set<String> findKnownTerms(String text) {
        if (text == null || text.isBlank()) return Collections.emptySet();
        String lower = text.toLowerCase(Locale.ROOT);
        Set<String> found = new LinkedHashSet<>();
        for (Set<String> terms : DICTIONARY.values()) {
            for (String t : terms) {
                if (lower.contains(t.toLowerCase(Locale.ROOT))) found.add(t);
            }
        }
        Matcher tokens = TECHNICAL_TOKEN.matcher(text);
        while (tokens.find()) {
            String token = tokens.group();
            if (isHighIntegrityIdentifier(token)) found.add(token);
        }
        return found;
    }

    static boolean isHighIntegrityIdentifier(String token) {
        if (token == null || token.isBlank()) return false;
        boolean letter = false, digit = false, hangul = false, nonHangulLetter = false, separator = false;
        boolean lowerToUpper = false;
        int upper = 0, lower = 0;
        char previous = 0;
        for (int i = 0; i < token.length(); i++) {
            char c = token.charAt(i);
            boolean hg = isHangul(c);
            if (Character.isLetter(c)) {
                letter = true;
                if (hg) hangul = true; else nonHangulLetter = true;
                if (!hg && Character.isUpperCase(c)) {
                    upper++;
                    if (i > 0 && Character.isLowerCase(previous)) lowerToUpper = true;
                }
                if (!hg && Character.isLowerCase(c)) lower++;
            } else if (Character.isDigit(c)) {
                digit = true;
            } else if (isJoiner(c)) {
                separator = true;
            }
            previous = c;
        }
        boolean mixedScript = hangul && nonHangulLetter;
        boolean camelCase = lowerToUpper;
        boolean acronym = upper >= 2 && lower == 0;
        boolean structured = separator && (digit || nonHangulLetter);
        return (letter && digit) || mixedScript || camelCase || acronym || structured;
    }

    private static boolean isHangul(char c) {
        return (c >= 0xAC00 && c <= 0xD7A3) || (c >= 0x1100 && c <= 0x11FF) || (c >= 0x3130 && c <= 0x318F);
    }

    private static boolean isJoiner(char c) {
        return c == '-' || c == '_' || c == '.' || c == '+' || c == '/' || c == '@' || c == ':';
    }

    @Override
    public Set<String> allTerms() {
        Set<String> all = new LinkedHashSet<>();
        for (Set<String> terms : DICTIONARY.values()) all.addAll(terms);
        return Collections.unmodifiableSet(all);
    }
}
