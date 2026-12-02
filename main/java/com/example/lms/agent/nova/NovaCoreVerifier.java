package com.example.lms.agent.nova;

import com.example.lms.ensemble.EnsembleJudgeService;
import com.example.lms.prompt.PromptContext;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

/** Checks citation identity and numerical support before any optional ensemble judgment. */
@Component
final class NovaCoreVerifier {
    private static final Logger LOG = LoggerFactory.getLogger(NovaCoreVerifier.class);
    private static final Pattern CITATION = Pattern.compile("\\[(\\d+)\\]");
    private static final Pattern NUMBER = Pattern.compile("\\d+(?:[.,]\\d+)*");
    private final String mode;
    private final ObjectProvider<EnsembleJudgeService> judges;

    NovaCoreVerifier(Environment environment, ObjectProvider<EnsembleJudgeService> judges) {
        String configured = environment.getProperty("nova.core.verify.mode", "shadow").toLowerCase(Locale.ROOT);
        mode = Set.of("off", "shadow", "on").contains(configured) ? configured : "shadow";
        this.judges = judges;
    }

    String mode() { return mode; }

    Verification verify(String text, List<NovaCorePlanner.Evidence> evidence, PromptContext context) {
        if ("off".equals(mode)) return new Verification(text, 0, 0, 0);
        int unsupported = 0;
        int invalid = 0;
        var annotated = new ArrayList<String>();
        for (String sentence : text.split("(?<=[.!?。])\\s+(?!\\[\\d+\\])|\\n", -1)) {
            var matcher = CITATION.matcher(sentence);
            var support = new HashSet<String>();
            int bad = 0;
            while (matcher.find()) {
                int index = citationIndex(matcher.group(1), evidence.size());
                if (index < 0) bad++;
                else support.addAll(numbers(evidence.get(index).text()));
            }
            boolean ungrounded = !support.containsAll(numbers(CITATION.matcher(sentence).replaceAll("")));
            if (ungrounded) unsupported++;
            invalid += bad;
            annotated.add((ungrounded || bad > 0) && !sentence.contains("확인 필요") ? sentence + " (확인 필요)" : sentence);
        }
        // An existing, independently prepared dual-hypothesis packet is required by EnsembleJudgeService.
        // Numeric/citation failures already have a deterministic outcome and never need another model call.
        int judgeCalls = 0;
        if (unsupported == 0 && invalid == 0 && context.unsupportedClaims() != null && !context.unsupportedClaims().isEmpty()
                && context.ensembleCandidates().size() >= 2) {
            var judge = judges.getIfAvailable();
            if (judge != null) {
                judgeCalls = 1;
                judge.judge(context.ensembleCandidates(), context, "nova-core-" + UUID.randomUUID());
            }
        }
        LOG.info("[AWX][nova-core] verifyMode={} unsupported={} invalidCitations={} judgeCalls={}", mode, unsupported, invalid, judgeCalls);
        String output = "on".equals(mode) && (unsupported > 0 || invalid > 0) ? String.join("\n", annotated) : text;
        return new Verification(output, unsupported, invalid, judgeCalls);
    }

    private static int citationIndex(String value, int size) {
        try {
            int index = Integer.parseInt(value) - 1;
            return index >= 0 && index < size ? index : -1;
        } catch (NumberFormatException malformed) {
            return -1;
        }
    }

    private static Set<String> numbers(String text) {
        var values = new HashSet<String>();
        var matcher = NUMBER.matcher(text);
        while (matcher.find()) values.add(matcher.group().replace(",", ""));
        return values;
    }

    record Verification(String text, int unsupported, int invalidCitations, int judgeCalls) { }
}
