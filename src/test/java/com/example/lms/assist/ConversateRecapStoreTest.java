package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import java.util.concurrent.atomic.AtomicLong;
import static org.junit.jupiter.api.Assertions.*;

/** S2b 종료 Recap RAM 저장소 — put/get, TTL 10분, 세션당 1회 호출 상한, 최대 세션 제거, 마스킹. */
final class ConversateRecapStoreTest {

    private static ConversateRecapStore.Recap recap(String tag) {
        return new ConversateRecapStore.Recap("개요 " + tag, "결론 " + tag, "다음 단계 " + tag);
    }

    @Test void putThenGetReturnsSameRecap() {
        var store = new ConversateRecapStore();
        store.put("s1", recap("a"));
        var got = store.get("s1");
        assertTrue(got.isPresent());
        assertEquals("개요 a", got.get().overview());
        assertEquals("결론 a", got.get().conclusion());
        assertEquals("다음 단계 a", got.get().nextSteps());
        assertTrue(store.get("absent").isEmpty());
    }

    @Test void entryExpiresAfterTenMinuteTtl() {
        var now = new AtomicLong(1_000L);
        var store = new ConversateRecapStore(now::get);
        store.put("s1", recap("a"));
        now.addAndGet(ConversateRecapStore.TTL_MS - 1);
        assertTrue(store.get("s1").isPresent());
        now.addAndGet(1);
        assertTrue(store.get("s1").isEmpty());
        assertEquals(600_000L, ConversateRecapStore.TTL_MS);
    }

    @Test void tryReserveCallAllowsExactlyOneCallPerSession() {
        var store = new ConversateRecapStore();
        assertTrue(store.tryReserveCall("s1"));
        assertFalse(store.tryReserveCall("s1"));
        assertTrue(store.tryReserveCall("s2"));
        assertFalse(store.tryReserveCall("s2"));
    }

    @Test void oldestSessionEvictedWhenOverMaxSessions() {
        var now = new AtomicLong(0L);
        var store = new ConversateRecapStore(now::get);
        for (int i = 0; i < ConversateRecapStore.MAX_SESSIONS; i++) {
            store.put("s" + i, recap("v" + i));
            now.incrementAndGet();
        }
        assertEquals(64, ConversateRecapStore.MAX_SESSIONS);
        store.put("newest", recap("n"));
        assertTrue(store.get("s0").isEmpty());
        assertTrue(store.get("newest").isPresent());
        assertEquals(ConversateRecapStore.MAX_SESSIONS, store.size());
    }

    @Test void nullAndBlankSessionIdsRejected() {
        var store = new ConversateRecapStore();
        assertThrows(IllegalArgumentException.class, () -> store.put(null, recap("x")));
        assertThrows(IllegalArgumentException.class, () -> store.put("  ", recap("x")));
        assertThrows(IllegalArgumentException.class, () -> store.get(null));
        assertThrows(IllegalArgumentException.class, () -> store.get(""));
        assertThrows(IllegalArgumentException.class, () -> store.tryReserveCall(null));
        assertThrows(IllegalArgumentException.class, () -> store.clear(null));
        assertThrows(IllegalArgumentException.class, () -> store.put("s", null));
    }

    @Test void toStringRedactsRecapBody() {
        var store = new ConversateRecapStore();
        store.put("s1", new ConversateRecapStore.Recap("비밀-개요-본문", "비밀-결론", "비밀-다음"));
        String text = store.toString();
        assertTrue(text.contains("redacted"));
        assertFalse(text.contains("비밀-개요-본문"));
        assertFalse(text.contains("비밀-결론"));
        assertFalse(text.contains("비밀-다음"));
    }

    @Test void concurrentPutsFromTwoThreadsAreSafe() throws InterruptedException {
        var store = new ConversateRecapStore();
        var t1 = new Thread(() -> { for (int i = 0; i < 32; i++) store.put("a" + i, recap("a")); });
        var t2 = new Thread(() -> { for (int i = 0; i < 32; i++) store.put("b" + i, recap("b")); });
        t1.start(); t2.start(); t1.join(); t2.join();
        assertEquals(64, store.size());
        for (int i = 0; i < 32; i++) {
            assertTrue(store.get("a" + i).isPresent());
            assertTrue(store.get("b" + i).isPresent());
        }
    }

    @Test void clearRemovesRecapAndReservation() {
        var store = new ConversateRecapStore();
        store.tryReserveCall("s1");
        store.put("s1", recap("a"));
        store.clear("s1");
        assertTrue(store.get("s1").isEmpty());
        assertTrue(store.tryReserveCall("s1"));
        assertEquals(1, store.size());
    }

    @Test void getDoesNotExposeBodyForReservationOnlyEntry() {
        var store = new ConversateRecapStore();
        store.tryReserveCall("s1");
        assertTrue(store.get("s1").isEmpty());
        store.put("s1", recap("a"));
        assertTrue(store.get("s1").isPresent());
        assertFalse(store.tryReserveCall("s1"));
    }
}
