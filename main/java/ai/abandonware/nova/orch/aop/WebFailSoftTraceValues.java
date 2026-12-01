package ai.abandonware.nova.orch.aop;

import java.util.List;

final class WebFailSoftTraceValues {
    private WebFailSoftTraceValues() {}

    @SuppressWarnings("unchecked")
    static <T> List<T> castList(Object o) {
        return (List<T>) o;
    }

    static Object firstNonNull(Object... values) {
        if (values == null)
            return null;
        for (Object v : values) {
            if (v != null)
                return v;
        }
        return null;
    }

    static long toLong(Object o) {
        if (o == null)
            return 0L;
        if (o instanceof Number)
            return ((Number) o).longValue();
        try {
            return Long.parseLong(String.valueOf(o).trim());
        } catch (NumberFormatException ignore) {
            WebFailSoftTraceSuppressions.trace("soakKpiJson.toLong", ignore);
            return 0L;
        }
    }

    static String stringOrNull(Object o) {
        if (o == null)
            return null;
        String s = String.valueOf(o).trim();
        return s.isBlank() ? null : s;
    }
}
