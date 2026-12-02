package com.example.lms.service.answer;

import org.springframework.stereotype.Service;

@Service
public class LengthVerifierService {

    /**
     * Korean/CJK characters carry roughly 1.6-2x the semantic density of space-delimited
     * Latin words, so each Hangul/CJK character counts as 0.6 word-equivalents alongside
     * contiguous Latin/digit tokens.
     */
    private static final double CJK_WORD_EQUIVALENT = 0.6d;

    public boolean isShort(String text, int minWords) {
        if (text == null || text.isBlank() || minWords <= 0) return false;
        int nonSpaceChars = 0;
        int cjkChars = 0;
        int latinDigitWords = 0;
        boolean inLatinWord = false;
        for (int i = 0; i < text.length(); ) {
            int cp = text.codePointAt(i);
            i += Character.charCount(cp);
            if (Character.isWhitespace(cp)) {
                inLatinWord = false;
                continue;
            }
            nonSpaceChars++;
            if (isCjkOrHangul(cp)) {
                cjkChars++;
                inLatinWord = false;
            } else if (Character.isLetterOrDigit(cp)) {
                if (!inLatinWord) {
                    latinDigitWords++;
                    inLatinWord = true;
                }
            } else {
                inLatinWord = false;
            }
        }
        if (nonSpaceChars == 0) {
            return true;
        }
        long effectiveWords = latinDigitWords + Math.round(cjkChars * CJK_WORD_EQUIVALENT);
        return effectiveWords < minWords;
    }

    private static boolean isCjkOrHangul(int cp) {
        Character.UnicodeScript script = Character.UnicodeScript.of(cp);
        return script == Character.UnicodeScript.HANGUL
                || script == Character.UnicodeScript.HAN
                || script == Character.UnicodeScript.HIRAGANA
                || script == Character.UnicodeScript.KATAKANA;
    }
}