package com.abandonware.ai.gates;

import java.util.*;
import java.util.Objects;

/**
 * @deprecated Legacy unused citation gate from early multi-package prototype; use
 * {@link com.example.lms.service.guard.CitationGate} as canonical CitationGate.
 */
@Deprecated(since = "2026-12", forRemoval = true)
public class CitationGate {
    public boolean allow(List<String> citations, int min) {
        return citations != null && citations.stream().filter(Objects::nonNull).filter(s->!s.isBlank()).distinct().count() >= min;
    }
}