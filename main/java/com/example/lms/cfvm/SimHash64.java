package com.example.lms.cfvm;

import java.nio.charset.StandardCharsets;
import java.util.Locale;

public class SimHash64 {
    public static long hash(String s) {
        byte[] b = s==null? new byte[0] : s.getBytes(StandardCharsets.UTF_8);
        long x=0;
        for (byte v: b) {
            x ^= (x<<5) + (x>>2) + (v & 0xff) + 0x9e3779b97f4a7c15L;
        }
        return x;
    }

    /** True 64-bit Charikar locality-sensitive SimHash over normalized word + 3-gram features. */
    public static long localitySensitive64(String text) {
        if (text == null || text.isBlank()) return 0L;
        String norm = text.toLowerCase(Locale.ROOT)
                .replaceAll("[^\\p{L}\\p{N}\\s]+", " ")
                .replaceAll("\\s+", " ")
                .strip();
        if (norm.isEmpty()) return 0L;
        int[] weights = new int[64];
        String[] tokens = norm.split("[^\\p{L}\\p{N}]+");
        for (String token : tokens) {
            if (token.length() < 2) continue;
            accumulateFeature(weights, mix64(hash("tok:" + token)), 2);
        }
        String compact = norm.replace(" ", "");
        for (int i = 0; i + 3 <= compact.length(); i++) {
            accumulateFeature(weights, mix64(hash("g3:" + compact.substring(i, i + 3))), 1);
        }
        long fingerprint = 0L;
        for (int bit = 0; bit < 64; bit++) {
            if (weights[bit] > 0) {
                fingerprint |= (1L << bit);
            }
        }
        return fingerprint;
    }

    public static int hammingDistance(long a, long b) {
        return Long.bitCount(a ^ b);
    }

    public static boolean nearDuplicate(String a, String b, int maxHammingBits) {
        if (a == null || b == null || a.isBlank() || b.isBlank()) return false;
        return hammingDistance(localitySensitive64(a), localitySensitive64(b)) <= Math.max(0, maxHammingBits);
    }

    private static void accumulateFeature(int[] weights, long h, int weight) {
        for (int bit = 0; bit < 64; bit++) {
            if (((h >>> bit) & 1L) != 0L) {
                weights[bit] += weight;
            } else {
                weights[bit] -= weight;
            }
        }
    }

    private static long mix64(long z) {
        z = (z ^ (z >>> 30)) * 0xbf58476d1ce4e5b9L;
        z = (z ^ (z >>> 27)) * 0x94d049bb133111ebL;
        return z ^ (z >>> 31);
    }
}