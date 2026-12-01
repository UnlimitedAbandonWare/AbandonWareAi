package com.example.lms.assist;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.function.LongSupplier;

/**
 * S2b 종료 Recap RAM 전용 저장소. 세션별 3블록 요약을 TTL 10분으로만 보관하고,
 * 세션당 LLM 호출 1회 상한 예약(tryReserveCall)을 강제한다.
 * Spring 빈 아님 — ConversateSessionService 배선은 Codex(S1b 이후)가 붙인다.
 * 디스크·DB·로그에 본문을 쓰지 않는다.
 */
final class ConversateRecapStore {
    public static final long TTL_MS = 600_000L;
    public static final int MAX_SESSIONS = 64;

    /** 저장되는 요약 본문(개요·결론·다음 단계). */
    record Recap(String overview, String conclusion, String nextSteps) {
    }

    private static final class Entry {
        Recap recap;
        long createdAt;
        boolean callReserved;

        Entry(long createdAt) {
            this.createdAt = createdAt;
        }
    }

    private final LongSupplier clock;
    private final LinkedHashMap<String, Entry> entries = new LinkedHashMap<>();

    ConversateRecapStore() {
        this(System::currentTimeMillis);
    }

    ConversateRecapStore(LongSupplier clock) {
        this.clock = Objects.requireNonNull(clock, "clock");
    }

    private static String requireId(String sessionId) {
        if (sessionId == null || sessionId.isBlank()) throw new IllegalArgumentException("session_id_required");
        return sessionId;
    }

    private void purgeExpired(long now) {
        entries.values().removeIf(e -> now - e.createdAt >= TTL_MS);
    }

    /** 요약 본문을 저장한다. 동일 세션 재저장은 최신으로 갱신되고 제거 순서도 맨 뒤로 이동한다. */
    public synchronized void put(String sessionId, Recap recap) {
        String id = requireId(sessionId);
        if (recap == null) throw new IllegalArgumentException("recap_required");
        long now = clock.getAsLong();
        purgeExpired(now);
        Entry entry = entries.remove(id);
        if (entry == null) {
            while (entries.size() >= MAX_SESSIONS) {
                entries.remove(entries.keySet().iterator().next());
            }
            entry = new Entry(now);
        }
        entry.recap = recap;
        entry.createdAt = now;
        entries.put(id, entry);
    }

    /** TTL 내 저장분이면 반환, 없거나 만료면 empty. 만료분은 읽기 시점에 제거한다. */
    public synchronized Optional<Recap> get(String sessionId) {
        String id = requireId(sessionId);
        Entry entry = entries.get(id);
        if (entry == null || entry.recap == null) return Optional.empty();
        if (clock.getAsLong() - entry.createdAt >= TTL_MS) {
            entries.remove(id);
            return Optional.empty();
        }
        return Optional.of(entry.recap);
    }

    /** 세션당 LLM 호출 1회 상한. 첫 호출만 true. 예약은 엔트리 수명(TTL·제거·clear)과 함께 간다. */
    public synchronized boolean tryReserveCall(String sessionId) {
        String id = requireId(sessionId);
        long now = clock.getAsLong();
        purgeExpired(now);
        Entry entry = entries.get(id);
        if (entry == null) {
            if (entries.size() >= MAX_SESSIONS) {
                entries.remove(entries.keySet().iterator().next());
            }
            entry = new Entry(now);
            entries.put(id, entry);
        }
        if (entry.callReserved) return false;
        entry.callReserved = true;
        return true;
    }

    /** 세션 엔트리(요약 + 호출 예약)를 통째로 제거한다. */
    public synchronized void clear(String sessionId) {
        entries.remove(requireId(sessionId));
    }

    /** 만료분을 제거한 뒤의 생존 엔트리 수. */
    public synchronized int size() {
        purgeExpired(clock.getAsLong());
        return entries.size();
    }

    @Override public synchronized String toString() {
        return "ConversateRecapStore{sessions=" + entries.size() + ",body=redacted}";
    }
}
