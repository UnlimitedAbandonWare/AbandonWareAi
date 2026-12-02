package com.example.lms.agent.search;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import java.io.IOException;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.channels.FileChannel;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.time.Clock;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import java.util.function.Function;

/**
 * Reserves Gemini search spend before dispatch and settles observed token usage.
 * <p>Used by SearchFallbackChain; a file lock coordinates JVMs, and unsettled
 * reservations survive crashes. Unknown pricing or corrupt state denies paid work.
 */
@Component
public class GeminiSearchSpendGovernor {
    private final Environment env;
    private final Clock clock;
    private final Path directory;
    private final ObjectMapper mapper = new ObjectMapper();

    @org.springframework.beans.factory.annotation.Autowired
    public GeminiSearchSpendGovernor(Environment env) {
        this(env, Clock.systemUTC(), Path.of("var", "gemini-spend"));
    }

    GeminiSearchSpendGovernor(Environment env, Clock clock, Path directory) {
        this.env = env;
        this.clock = clock;
        this.directory = directory.toAbsolutePath().normalize();
    }

    /** Observed billable token categories; thinking is never silently free. */
    public record Usage(long inputTokens, long outputTokens, long thinkingTokens) {}
    record Pricing(BigDecimal input, BigDecimal output, BigDecimal thinking, BigDecimal fx, BigDecimal search) {
        BigDecimal cost(Usage usage) {
            return input.multiply(BigDecimal.valueOf(usage.inputTokens()))
                    .add(output.multiply(BigDecimal.valueOf(usage.outputTokens())))
                    .add(thinking.multiply(BigDecimal.valueOf(usage.thinkingTokens())))
                    .divide(BigDecimal.valueOf(1_000_000), 12, RoundingMode.CEILING)
                    .add(search).multiply(fx);
        }
    }
    record Ticket(String day, String id, BigDecimal amount, Pricing pricing) {}
    public record Reservation(boolean allowed, String reasonCode, String model, Ticket ticket) {}

    /** Reserve a conservative upper bound; maxOutputTokens includes reasoning tokens. */
    public Reservation reserve(String model, long inputUpper, int maxOutputTokens) {
        try {
            boolean free = env.getProperty("gemini.search.free-tier", Boolean.class, false);
            Pricing pricing = pricing(free);
            if (pricing == null) return denied("gemini_pricing_missing", model);
            return locked(day(), state -> admit(state, model, inputUpper, maxOutputTokens, pricing, free));
        } catch (Exception unavailable) {
            // fail-soft: no durable accounting proof -> no Gemini dispatch.
            return denied("gemini_spend_state_unavailable", model);
        }
    }

    private Reservation admit(State state, String model, long inputUpper, int outputUpper,
                              Pricing pricing, boolean free) {
        BigDecimal cap = number("gemini.search.daily-krw-cap", "2000");
        BigDecimal used = state.total();
        if (cap.signum() <= 0 || used.compareTo(cap) >= 0) return denied("gemini_daily_cap", model);
        if (!free && used.compareTo(cap.multiply(new BigDecimal("0.9"))) >= 0)
            return denied("gemini_free_only", model);
        String selected = used.compareTo(cap.multiply(new BigDecimal("0.7"))) >= 0
                ? env.getProperty("gemini.search.flash-model", "") : model;
        if (selected == null || selected.isBlank()) return denied("gemini_model_missing", selected);
        BigDecimal amount = pricing.cost(new Usage(Math.max(0, inputUpper), 0, Math.max(0, outputUpper)));
        // Reserve output at the more expensive of public-output and thinking prices.
        amount = amount.max(pricing.cost(new Usage(Math.max(0, inputUpper), Math.max(0, outputUpper), 0)));
        if (used.add(amount).compareTo(cap) > 0) return denied("gemini_daily_cap", selected);
        if (!free && used.add(amount).compareTo(cap.multiply(new BigDecimal("0.9"))) > 0)
            return denied("gemini_free_only", selected);
        String id = UUID.randomUUID().toString();
        state.reservations.put(id, amount);
        return new Reservation(true, free ? "gemini_free" : "gemini_reserved", selected,
                new Ticket(state.day, id, amount, pricing));
    }

    /** Settle once; unknown usage retains the upper-bound reservation across restarts. */
    public void settle(Reservation reservation, Usage usage) {
        if (reservation == null || !reservation.allowed() || usage == null
                || usage.inputTokens() < 0 || usage.outputTokens() < 0 || usage.thinkingTokens() < 0) return;
        update(reservation, reservation.ticket().pricing().cost(usage), usage);
    }

    /** Refund only a provider operation proven not to have been dispatched. */
    void cancel(Reservation reservation) {
        if (reservation != null && reservation.allowed()) update(reservation, BigDecimal.ZERO, new Usage(0, 0, 0));
    }

    private void update(Reservation reservation, BigDecimal actual, Usage usage) {
        try {
            locked(reservation.ticket().day(), state -> {
                if (state.reservations.remove(reservation.ticket().id()) != null) {
                    state.spentKrw = state.spentKrw.add(actual);
                    state.inputTokens = Math.addExact(state.inputTokens, usage.inputTokens());
                    state.outputTokens = Math.addExact(state.outputTokens, usage.outputTokens());
                    state.thinkingTokens = Math.addExact(state.thinkingTokens, usage.thinkingTokens());
                }
                return true;
            });
        } catch (Exception unavailable) {
            // fail-soft: failed settlement keeps the original durable reservation.
            System.getLogger(getClass().getName()).log(System.Logger.Level.WARNING,
                    "[AWX][api-spend] provider=gemini reasonCode=gemini_settlement_unavailable");
        }
    }

    /** Current KST-day spend including outstanding reservations; unknown state is infinite. */
    public double spentKrw() {
        try { return locked(day(), state -> state.total().doubleValue()); }
        catch (Exception unavailable) { return Double.POSITIVE_INFINITY; }
    }

    private Pricing pricing(boolean free) {
        if (free) return new Pricing(BigDecimal.ZERO, BigDecimal.ZERO, BigDecimal.ZERO, BigDecimal.ONE, BigDecimal.ZERO);
        BigDecimal input = number("gemini.search.pricing.input-usd-per-million", "-1");
        BigDecimal output = number("gemini.search.pricing.output-usd-per-million", "-1");
        BigDecimal thinking = number("gemini.search.pricing.thinking-usd-per-million", "-1");
        BigDecimal fx = number("gemini.search.pricing.usd-krw", "-1");
        BigDecimal search = number("gemini.search.pricing.search-usd-per-call", "0");
        if (input.signum() < 0 || output.signum() < 0 || thinking.signum() < 0 || fx.signum() <= 0 || search.signum() < 0)
            return null;
        return new Pricing(input, output, thinking, fx, search);
    }

    private BigDecimal number(String key, String fallback) { return new BigDecimal(env.getProperty(key, fallback)); }
    private String day() {
        return LocalDate.now(clock.withZone(ZoneId.of("Asia/Seoul"))).format(DateTimeFormatter.BASIC_ISO_DATE);
    }
    private static Reservation denied(String reason, String model) { return new Reservation(false, reason, model, null); }

    private synchronized <T> T locked(String day, Function<State, T> operation) throws IOException {
        Files.createDirectories(directory);
        Path lockPath = directory.resolve(".spend.lock");
        if (Files.isSymbolicLink(directory) || Files.isSymbolicLink(lockPath)) throw new IOException("unsafe_spend_path");
        try (var channel = FileChannel.open(lockPath, StandardOpenOption.CREATE, StandardOpenOption.WRITE);
             var lock = channel.tryLock()) {
            if (lock == null) throw new IOException("spend_busy");
            Path path = directory.resolve(day + ".json");
            State state = read(path, day);
            T value = operation.apply(state);
            Path temporary = Files.createTempFile(directory, "spend-", ".tmp");
            try {
                mapper.writeValue(temporary.toFile(), Map.of("spentKrw", state.spentKrw,
                        "reservations", state.reservations, "inputTokens", state.inputTokens,
                        "outputTokens", state.outputTokens, "thinkingTokens", state.thinkingTokens));
                Files.move(temporary, path, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } finally { Files.deleteIfExists(temporary); }
            return value;
        }
    }

    private State read(Path path, String day) throws IOException {
        State state = new State(day);
        if (!Files.exists(path, LinkOption.NOFOLLOW_LINKS)) return state;
        if (!Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS) || Files.size(path) > 1_048_576)
            throw new IOException("invalid_spend_state");
        var root = mapper.readTree(path.toFile());
        if (!root.isObject() || !root.path("spentKrw").isNumber() || !root.path("reservations").isObject())
            throw new IOException("invalid_spend_state");
        state.spentKrw = root.path("spentKrw").decimalValue();
        if (state.spentKrw.signum() < 0) throw new IOException("invalid_spend_state");
        var entries = root.path("reservations").fields();
        while (entries.hasNext()) {
            var entry = entries.next();
            if (!entry.getValue().isNumber() || entry.getValue().decimalValue().signum() < 0)
                throw new IOException("invalid_spend_state");
            state.reservations.put(entry.getKey(), entry.getValue().decimalValue());
        }
        state.inputTokens = root.path("inputTokens").asLong(0);
        state.outputTokens = root.path("outputTokens").asLong(0);
        state.thinkingTokens = root.path("thinkingTokens").asLong(0);
        return state;
    }

    private static final class State {
        final String day;
        BigDecimal spentKrw = BigDecimal.ZERO;
        final Map<String, BigDecimal> reservations = new LinkedHashMap<>();
        long inputTokens, outputTokens, thinkingTokens;
        State(String day) { this.day = day; }
        BigDecimal total() { return reservations.values().stream().reduce(spentKrw, BigDecimal::add); }
    }
}
