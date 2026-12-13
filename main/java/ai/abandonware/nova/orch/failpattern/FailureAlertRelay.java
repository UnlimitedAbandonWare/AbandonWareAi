package ai.abandonware.nova.orch.failpattern;

import com.example.lms.trace.SafeRedactor;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Deduplicated critical failure alert coordinator for Telegram and DOT outbox staging.
 *
 * <p>Guarantees:
 * <ul>
 *   <li>Deduplicates by {@code (function, provider, category)} into a stable {@code incidentId}
 *       without hashing variable message text, preventing repeated alerts during active incidents.</li>
 *   <li>Suppresses normal cancellations, SSE closes, and single transient timeouts; alerts on
 *       first critical auth/permission/billing failure, {@code >= threshold} operational strikes,
 *       escalation, or recovery.</li>
 *   <li>Respects Telegram {@code 429} / {@code HOLD_FATAL} state with zero automatic retries.</li>
 *   <li>Distinguishes local DOT outbox staging ({@code STAGED_LOCAL_OUTBOX} / {@code UNCONFIRMED})
 *       from verified ChatGPT DOT receipt ({@code CONFIRMED}).</li>
 * </ul>
 */
public final class FailureAlertRelay {

    public static final long DEFAULT_WINDOW_MS = 300_000L;
    public static final int DEFAULT_REPEAT_THRESHOLD = 3;
    public static final long DEFAULT_TELEGRAM_429_HOLD_MS = 900_000L;

    private static final Path DEFAULT_RESTART_GUARD_PATH =
            Path.of("var", "post-boot-recovery", "restart-guard-state.json");

    public enum AlertState {
        NONE,
        NOTIFIED_ACTIVE,
        NOTIFIED_ESCALATED,
        RECOVERED
    }

    public record TelegramSendOutcome(int httpStatus, long retryAfterMs, String detail) {
        public static TelegramSendOutcome ok() {
            return new TelegramSendOutcome(200, 0L, "sent");
        }
        public static TelegramSendOutcome rateLimited(long retryAfterMs) {
            return new TelegramSendOutcome(429, retryAfterMs, "rate_limit_429");
        }
    }

    @FunctionalInterface
    public interface TelegramSender {
        TelegramSendOutcome send(String formattedKoreanAlert);
    }

    public record IncidentSignal(
            long tsEpochMillis,
            String functionName,
            String provider,
            FailureCategory category,
            String statusCode,
            String userImpact,
            String fallbackRoute,
            String actionRequired,
            boolean escalated) {
    }

    public record RelayOutcome(
            String incidentId,
            FailureCategory category,
            int recentFailureCount,
            boolean alertTriggered,
            AlertState alertState,
            String telegramStatus,
            String dotDeliveryState,
            String dotReceiptStatus,
            String formattedMessage) {
    }

    private static final class IncidentTracker {
        long windowStartMs;
        long lastObservedMs;
        long lastSuccessMs;
        int windowCount;
        AlertState alertState = AlertState.NONE;
        String dotReceiptStatus = "NONE";
        String ackReceiptId;
    }

    private final FailurePatternJsonlWriter jsonlWriter;
    private final ObjectMapper objectMapper;
    private final TelegramSender telegramSender;
    private final Path restartGuardPath;
    private final long windowMs;
    private final int repeatThreshold;
    private final ConcurrentHashMap<String, IncidentTracker> trackers = new ConcurrentHashMap<>();
    private volatile long telegramHoldUntilMs = 0L;

    public FailureAlertRelay(FailurePatternJsonlWriter jsonlWriter, ObjectMapper objectMapper) {
        this(jsonlWriter, objectMapper, null, DEFAULT_RESTART_GUARD_PATH, DEFAULT_WINDOW_MS, DEFAULT_REPEAT_THRESHOLD);
    }

    public FailureAlertRelay(FailurePatternJsonlWriter jsonlWriter,
                             ObjectMapper objectMapper,
                             TelegramSender telegramSender,
                             Path restartGuardPath,
                             long windowMs,
                             int repeatThreshold) {
        this.jsonlWriter = jsonlWriter;
        this.objectMapper = objectMapper == null ? new ObjectMapper() : objectMapper;
        this.telegramSender = telegramSender;
        this.restartGuardPath = restartGuardPath == null ? DEFAULT_RESTART_GUARD_PATH : restartGuardPath;
        this.windowMs = Math.max(1_000L, windowMs);
        this.repeatThreshold = Math.max(2, repeatThreshold);
    }

    public static String computeIncidentId(String functionName, String provider, FailureCategory category) {
        String key = canonicalToken(functionName, "chat")
                + "|" + canonicalToken(provider, "unknown")
                + "|" + (category == null ? "UNKNOWN" : category.name());
        String hash = SafeRedactor.hash12(key);
        return "inc-" + (hash == null || hash.isBlank() ? Integer.toHexString(key.hashCode()) : hash);
    }

    public RelayOutcome recordFailure(IncidentSignal signal) {
        Objects.requireNonNull(signal, "signal");
        FailureCategory category = signal.category() == null
                ? FailureCategory.CONTENT_OR_EVIDENCE_QUALITY_FAILURE
                : signal.category();
        String fn = canonicalToken(signal.functionName(), "chat");
        String provider = canonicalToken(signal.provider(), "unknown");
        String incidentId = computeIncidentId(fn, provider, category);
        long now = signal.tsEpochMillis() > 0 ? signal.tsEpochMillis() : System.currentTimeMillis();

        if (category.benignClientLifecycle()) {
            return new RelayOutcome(incidentId, category, 1, false, AlertState.NONE,
                    "SUPPRESSED_BENIGN", "NOT_STAGED", "NONE", null);
        }

        IncidentTracker tracker = trackers.computeIfAbsent(incidentId, k -> new IncidentTracker());
        boolean shouldNotify = false;
        AlertState nextState;
        int strikes;
        long lastSuccessMs;

        synchronized (tracker) {
            if (tracker.windowStartMs <= 0L || (now - tracker.windowStartMs) > windowMs) {
                tracker.windowStartMs = now;
                tracker.windowCount = 1;
            } else {
                tracker.windowCount++;
            }
            tracker.lastObservedMs = now;
            strikes = tracker.windowCount;
            lastSuccessMs = tracker.lastSuccessMs;

            boolean meetsTrigger = category.immediateCriticalAlert()
                    || signal.escalated()
                    || strikes >= repeatThreshold;
            if (meetsTrigger) {
                if (tracker.alertState == AlertState.NONE || tracker.alertState == AlertState.RECOVERED) {
                    tracker.alertState = signal.escalated() ? AlertState.NOTIFIED_ESCALATED : AlertState.NOTIFIED_ACTIVE;
                    shouldNotify = true;
                } else if (signal.escalated() && tracker.alertState == AlertState.NOTIFIED_ACTIVE) {
                    tracker.alertState = AlertState.NOTIFIED_ESCALATED;
                    shouldNotify = true;
                }
            }
            nextState = tracker.alertState;
            if (shouldNotify) {
                tracker.dotReceiptStatus = "UNCONFIRMED";
            }
        }

        if (!shouldNotify) {
            return new RelayOutcome(incidentId, category, strikes, false, nextState,
                    "DEDUPED_OR_BELOW_THRESHOLD",
                    nextState == AlertState.NONE ? "NOT_STAGED" : "STAGED_LOCAL_OUTBOX",
                    tracker.dotReceiptStatus, null);
        }

        String telegramStatus = shouldHoldTelegram(now) ? "SKIPPED_HOLD_429" : "READY";
        String formatted = formatKoreanAlert(signal, incidentId, category, strikes, lastSuccessMs, telegramStatus);
        if ("READY".equals(telegramStatus)) {
            telegramStatus = dispatchTelegramOnce(formatted, now);
        }

        String dotDeliveryState = stageDotFeed(now, incidentId, fn, provider, category,
                signal.statusCode(), strikes, telegramStatus);
        return new RelayOutcome(incidentId, category, strikes, true, nextState,
                telegramStatus, dotDeliveryState, "UNCONFIRMED", formatted);
    }

    public RelayOutcome recordRecovery(String functionName,
                                       String provider,
                                       FailureCategory category,
                                       long nowEpochMillis) {
        String fn = canonicalToken(functionName, "chat");
        String prov = canonicalToken(provider, "unknown");
        FailureCategory cat = category == null ? FailureCategory.DNS_OR_CONNECTION_FAILURE : category;
        String incidentId = computeIncidentId(fn, prov, cat);
        long now = nowEpochMillis > 0 ? nowEpochMillis : System.currentTimeMillis();

        IncidentTracker tracker = trackers.computeIfAbsent(incidentId, k -> new IncidentTracker());
        boolean wasActive;
        int priorCount;
        synchronized (tracker) {
            wasActive = tracker.alertState == AlertState.NOTIFIED_ACTIVE
                    || tracker.alertState == AlertState.NOTIFIED_ESCALATED;
            priorCount = tracker.windowCount;
            tracker.lastSuccessMs = now;
            tracker.windowCount = 0;
            tracker.windowStartMs = now;
            if (wasActive) {
                tracker.alertState = AlertState.RECOVERED;
            }
        }
        if (!wasActive) {
            return new RelayOutcome(incidentId, cat, 0, false, AlertState.NONE,
                    "NO_ACTIVE_INCIDENT", "NOT_STAGED", tracker.dotReceiptStatus, null);
        }

        IncidentSignal recoverySignal = new IncidentSignal(now, fn, prov, cat, "RECOVERED_200",
                "정상 응답 복구", "기본 경로 복귀", "추가 조치 불필요(복구 확인)", false);
        String tgStatus = shouldHoldTelegram(now) ? "SKIPPED_HOLD_429" : "READY";
        String msg = formatRecoveryAlert(recoverySignal, incidentId, priorCount, now, tgStatus);
        if ("READY".equals(tgStatus)) {
            tgStatus = dispatchTelegramOnce(msg, now);
        }
        String dotState = stageDotFeed(now, incidentId, fn, prov, cat, "RECOVERED", 0, tgStatus);
        return new RelayOutcome(incidentId, cat, 0, true, AlertState.RECOVERED,
                tgStatus, dotState, "UNCONFIRMED", msg);
    }

    public boolean confirmDotReceipt(String incidentId, String ackReceiptId, long confirmedAtMs) {
        if (incidentId == null || incidentId.isBlank() || ackReceiptId == null || ackReceiptId.isBlank()) {
            return false;
        }
        IncidentTracker tracker = trackers.get(incidentId.trim());
        if (tracker == null) {
            return false;
        }
        String safeAck = canonicalToken(ackReceiptId, "ack");
        synchronized (tracker) {
            tracker.dotReceiptStatus = "CONFIRMED";
            tracker.ackReceiptId = safeAck;
        }
        if (jsonlWriter != null) {
            Map<String, Object> ackRow = new LinkedHashMap<>();
            ackRow.put("tsEpochMillis", confirmedAtMs > 0 ? confirmedAtMs : System.currentTimeMillis());
            ackRow.put("kind", "API_FAIL_DOT_ACK");
            ackRow.put("incidentId", canonicalToken(incidentId, "inc"));
            ackRow.put("deliveryState", "DELIVERED_TO_DOT");
            ackRow.put("dotReceiptStatus", "CONFIRMED");
            ackRow.put("ackReceiptId", safeAck);
            jsonlWriter.appendApiFailDotFeed(ackRow);
        }
        return true;
    }

    public boolean isTelegramHeld(long nowEpochMillis) {
        return shouldHoldTelegram(nowEpochMillis > 0 ? nowEpochMillis : System.currentTimeMillis());
    }

    private boolean shouldHoldTelegram(long nowMs) {
        if (nowMs < telegramHoldUntilMs) {
            return true;
        }
        try {
            if (restartGuardPath != null && Files.exists(restartGuardPath)) {
                JsonNode root = objectMapper.readTree(Files.readString(restartGuardPath));
                JsonNode bridge = root.path("targets").path("grok-telegram-bridge");
                if (bridge.isMissingNode()) {
                    bridge = root.path("grok-telegram-bridge");
                }
                String state = bridge.path("state").asText("");
                String reason = bridge.path("lastFailureReason").asText(bridge.path("reason").asText(""));
                if ("HOLD_FATAL".equalsIgnoreCase(state)
                        || state.toUpperCase(Locale.ROOT).contains("HOLD")
                        || reason.toLowerCase(Locale.ROOT).contains("429")
                        || reason.toLowerCase(Locale.ROOT).contains("rate_limit")) {
                    return true;
                }
            }
        } catch (Exception ignored) {
            FailurePatternTrace.traceSkipped("failureAlertRelay.readGuardState", ignored);
        }
        return false;
    }

    private String dispatchTelegramOnce(String formattedMessage, long nowMs) {
        if (telegramSender == null) {
            return "SENDER_NOT_CONFIGURED_LOCAL_ONLY";
        }
        try {
            TelegramSendOutcome out = telegramSender.send(formattedMessage);
            if (out == null) {
                return "SEND_UNKNOWN_NO_RETRY";
            }
            if (out.httpStatus() == 429) {
                long cooldown = Math.max(DEFAULT_TELEGRAM_429_HOLD_MS, out.retryAfterMs());
                telegramHoldUntilMs = nowMs + cooldown;
                return "HELD_ON_429_NO_RETRY";
            }
            if (out.httpStatus() >= 200 && out.httpStatus() < 300) {
                return "SENT_200";
            }
            if (out.httpStatus() == 401 || out.httpStatus() == 403) {
                telegramHoldUntilMs = nowMs + DEFAULT_TELEGRAM_429_HOLD_MS;
                return "HELD_AUTH_" + out.httpStatus() + "_NO_RETRY";
            }
            return "FAILED_" + out.httpStatus() + "_NO_RETRY";
        } catch (RuntimeException ex) {
            FailurePatternTrace.traceSkipped("failureAlertRelay.telegramSend", ex);
            return "EXCEPTION_NO_RETRY";
        }
    }

    private String stageDotFeed(long tsEpochMillis,
                                String incidentId,
                                String functionName,
                                String provider,
                                FailureCategory category,
                                String statusCode,
                                int failureCount,
                                String telegramStatus) {
        if (jsonlWriter == null) {
            return "NOT_CONFIGURED";
        }
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("tsEpochMillis", tsEpochMillis);
        row.put("kind", "API_FAIL");
        row.put("incidentId", incidentId);
        row.put("provider", provider);
        row.put("name", functionName);
        row.put("category", category.name());
        row.put("reason", category.name().toLowerCase(Locale.ROOT));
        row.put("status", canonicalToken(statusCode, "unknown_status"));
        row.put("recentFailureCount", failureCount);
        row.put("telegramStatus", telegramStatus);
        row.put("deliveryState", "STAGED_LOCAL_OUTBOX");
        row.put("dotReceiptStatus", "UNCONFIRMED");
        row.put("dotConfirmed", false);
        row.put("src", "FailureAlertRelay");
        return jsonlWriter.appendApiFailDotFeed(row) ? "STAGED_LOCAL_OUTBOX" : "STAGE_WRITE_FAILED";
    }

    private String formatKoreanAlert(IncidentSignal sig,
                                     String incidentId,
                                     FailureCategory category,
                                     int strikes,
                                     long lastSuccessMs,
                                     String retryOrHoldState) {
        String severity = category.immediateCriticalAlert() ? "CRITICAL" : (sig.escalated() ? "HIGH" : "WARN");
        long windowMinutes = Math.max(1L, windowMs / 60_000L);
        return String.join("\n",
                "[AbandonWareAi 중요 장애]",
                "심각도: " + severity,
                "발생 시각: " + formatUtcIso(sig.tsEpochMillis()),
                "장애 ID: " + incidentId,
                "기능: " + canonicalToken(sig.functionName(), "chat"),
                "공급자/플러그인: " + canonicalToken(sig.provider(), "unknown"),
                "오류 유형: " + category.name() + " (" + category.koreanLabel() + ")",
                "HTTP/상태코드: " + canonicalToken(sig.statusCode(), "unobserved"),
                "최근 " + windowMinutes + "분 실패 횟수: " + strikes + "회",
                "마지막 성공 시각: " + (lastSuccessMs > 0 ? formatUtcIso(lastSuccessMs) : "미관측"),
                "사용자 영향: " + safeSummaryText(sig.userImpact(), "보조 경로 전환으로 응답 계속"),
                "자동 전환 경로: " + safeSummaryText(sig.fallbackRoute(), "결정론적 대체 경로"),
                "조치 필요 사항: " + safeSummaryText(sig.actionRequired(), defaultActionFor(category)),
                "재시도/보류 상태: " + canonicalToken(retryOrHoldState, "HOLD_NO_AUTO_RETRY"));
    }

    private String formatRecoveryAlert(IncidentSignal sig,
                                       String incidentId,
                                       int priorStrikes,
                                       long recoveredAtMs,
                                       String holdState) {
        long windowMinutes = Math.max(1L, windowMs / 60_000L);
        return String.join("\n",
                "[AbandonWareAi 중요 장애]",
                "심각도: RECOVERED",
                "발생 시각: " + formatUtcIso(recoveredAtMs),
                "장애 ID: " + incidentId,
                "기능: " + canonicalToken(sig.functionName(), "chat"),
                "공급자/플러그인: " + canonicalToken(sig.provider(), "unknown"),
                "오류 유형: RECOVERED (" + sig.category().koreanLabel() + " 해제)",
                "HTTP/상태코드: 200",
                "최근 " + windowMinutes + "분 실패 횟수: 0회 (직전 누적 " + priorStrikes + "회)",
                "마지막 성공 시각: " + formatUtcIso(recoveredAtMs),
                "사용자 영향: 정상 복구 완료",
                "자동 전환 경로: 기본 경로 복귀",
                "조치 필요 사항: 추가 조치 불필요",
                "재시도/보류 상태: " + canonicalToken(holdState, "NORMAL"));
    }

    private static String defaultActionFor(FailureCategory category) {
        return switch (category) {
            case AUTH_FAILURE, PERMISSION_DENIED -> "자격 증명 이름 및 권한 설정 확인(자동 재시도 금지)";
            case BILLING_QUOTA_EXHAUSTED -> "계정 잔액 및 크레딧 한도 확인(자동 과금 전환 금지)";
            case PROVIDER_RATE_LIMIT, PROVIDER_TOKEN_LIMIT -> "쿨다운 종료 대기 및 요청 빈도 점검";
            case LOCAL_BUDGET_BLOCKED -> "로컬 예산 원장 상한 및 예약 상태 확인";
            case PLUGIN_OR_MCP_INIT_FAILURE -> "플러그인·MCP 프로세스 상태 및 단일 등록 확인";
            default -> "대체 경로 유지 및 누적 추이 관찰";
        };
    }

    private static String formatUtcIso(long epochMs) {
        long safe = epochMs > 0 ? epochMs : System.currentTimeMillis();
        return DateTimeFormatter.ISO_OFFSET_DATE_TIME.withZone(ZoneOffset.UTC).format(Instant.ofEpochMilli(safe));
    }

    private static String canonicalToken(String raw, String fallback) {
        if (raw == null || raw.isBlank()) {
            return fallback;
        }
        String cleaned = raw.trim().replaceAll("[^A-Za-z0-9_./:-]", "_");
        if (cleaned.length() > 64) {
            cleaned = cleaned.substring(0, 64);
        }
        if (cleaned.toLowerCase(Locale.ROOT).startsWith("sk-")
                || cleaned.startsWith("AIza")
                || cleaned.startsWith("eyJ")) {
            return "redacted_token";
        }
        return cleaned.isEmpty() ? fallback : cleaned;
    }

    private static String safeSummaryText(String raw, String fallback) {
        if (raw == null || raw.isBlank()) {
            return fallback;
        }
        String cleaned = SafeRedactor.safeMessage(raw, 80);
        if (cleaned == null || cleaned.isBlank()) {
            return fallback;
        }
        return cleaned.replace('\n', ' ').replace('\r', ' ').trim();
    }
}
