package com.example.lms.cfvm;

import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.data.domain.Pageable;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class CfvmSnapshotRetentionFocusedTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void prunesOldestExcessSnapshotsBeyondConfiguredMaxRetained() {
        RawMatrixBuffer buffer = new RawMatrixBuffer(4, 0.1d);
        List<CfvmSnapshot> store = new ArrayList<>();
        AtomicInteger nextId = new AtomicInteger(1);

        CfvmSnapshotRepository repo = mock(CfvmSnapshotRepository.class);
        when(repo.save(any(CfvmSnapshot.class))).thenAnswer(inv -> {
            CfvmSnapshot snap = inv.getArgument(0);
            snap.setId((long) nextId.getAndIncrement());
            store.add(0, snap); // newest first
            return snap;
        });
        when(repo.findAllByOrderByCreatedAtDescIdDesc(any(Pageable.class))).thenAnswer(inv -> {
            Pageable p = inv.getArgument(0);
            int offset = (int) p.getOffset();
            int size = p.getPageSize();
            if (offset >= store.size()) {
                return List.of();
            }
            return List.copyOf(store.subList(offset, Math.min(store.size(), offset + size)));
        });
        doAnswer(inv -> {
            Iterable<CfvmSnapshot> batch = inv.getArgument(0);
            List<Long> deleteIds = new ArrayList<>();
            batch.forEach(s -> deleteIds.add(s.getId()));
            store.removeIf(s -> deleteIds.contains(s.getId()));
            return null;
        }).when(repo).deleteAllInBatch(anyList());

        CfvmSnapshotService svc = new CfvmSnapshotService(provider(buffer), provider(repo));
        svc.setMaxRetained(3);

        for (int i = 0; i < 5; i++) {
            svc.persistSnapshot("session-" + i);
        }

        assertEquals(3, store.size());
        assertEquals(List.of(5L, 4L, 3L), store.stream().map(CfvmSnapshot::getId).toList());
        assertEquals(Boolean.TRUE, TraceStore.get("cfvm.snapshot.saved"));
        assertEquals(1, TraceStore.get("cfvm.snapshot.prunedCount"));
    }

    @Test
    void pruneFailureStaysFailSoftAndPreservesSavedSnapshot() {
        RawMatrixBuffer buffer = new RawMatrixBuffer(4, 0.1d);
        CfvmSnapshotRepository repo = mock(CfvmSnapshotRepository.class);
        when(repo.save(any(CfvmSnapshot.class))).thenAnswer(inv -> {
            CfvmSnapshot snap = inv.getArgument(0);
            snap.setId(99L);
            return snap;
        });
        doThrow(new IllegalStateException("h2 read failure"))
                .when(repo).findAllByOrderByCreatedAtDescIdDesc(any(Pageable.class));

        CfvmSnapshotService svc = new CfvmSnapshotService(provider(buffer), provider(repo));
        svc.setMaxRetained(2);
        svc.persistSnapshot("s");

        assertEquals(Boolean.TRUE, TraceStore.get("cfvm.snapshot.saved"));
        assertEquals(0, TraceStore.get("cfvm.snapshot.prunedCount"));
        assertEquals("IllegalStateException", TraceStore.get("cfvm.snapshot.prune.error"));
    }

    private static <T> ObjectProvider<T> provider(T instance) {
        return new ObjectProvider<>() {
            @Override
            public T getObject(Object... args) { return instance; }
            @Override
            public T getIfAvailable() { return instance; }
            @Override
            public T getIfUnique() { return instance; }
            @Override
            public T getObject() { return instance; }
            @Override
            public Iterator<T> iterator() { return List.of(instance).iterator(); }
            @Override
            public Stream<T> stream() { return Stream.of(instance); }
        };
    }
}
