package com.example.lms.search.provider;

import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.fusion.UrlCanonicalKey;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.text.Normalizer;
import java.time.DateTimeException;
import java.time.LocalDate;
import java.time.MonthDay;
import java.util.ArrayList;
import java.util.Collections;
import java.util.EnumMap;
import java.util.HashMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import java.util.function.BiConsumer;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Compares scoped claims from the same accepted public document. */
public final class SameUrlEvidenceReconciler {
    public enum SameUrlRelation {
        EXACT_DUPLICATE, PARAPHRASE_DUPLICATE, VERIFIED_UPDATE, COMPLEMENTARY, CONFLICT_UNRESOLVED, OLDER_REJECTED
    }

    public record EvidenceProof(LocalDate effectiveDate, boolean explicitSupersedes,
            boolean liveCorroborated, boolean authoritativeSource) {
        public static EvidenceProof none() {
            return new EvidenceProof(null, false, false, false);
        }
    }

    public record EvidenceEntry(String snippet, String canonicalUrl, EvidenceProof proof) {
        public EvidenceEntry {
            snippet = Objects.requireNonNullElse(snippet, "");
            canonicalUrl = canonicalUrl == null || canonicalUrl.isBlank()
                    ? extractCanonicalUrl(snippet) : canonicalize(canonicalUrl);
            proof = Objects.requireNonNullElseGet(proof, EvidenceProof::none);
        }

        public static EvidenceEntry of(String snippet) {
            return new EvidenceEntry(snippet, null, EvidenceProof.none());
        }
    }

    public record PairDecision(SameUrlRelation relation, String winnerSnippet, String challengerSnippet,
            boolean conflictDetected, boolean slotReplaced, boolean liveCorroborated, String reason) {}

    public record ReconciliationResult(List<String> mergedSnippets, Set<String> retainedLegacyUrls,
            Set<String> retainedLegacyContentKeys, Set<String> adoptedCodexUrls, Set<String> adoptedCodexContentKeys,
            Set<String> corroboratedCodexContentKeys, Set<String> conflictContentKeys, int sameUrlGroups,
            int exactDeduped, int paraphraseDeduped, int updatedSlots, int addedNewUrls, int complementaryAdded,
            int unresolvedConflicts, int olderRejected, int corroboratedLive, long elapsedMs,
            int freshnessQualifiedContributions) {
        public ReconciliationResult(List<String> mergedSnippets, Set<String> retainedLegacyUrls,
                Set<String> retainedLegacyContentKeys, Set<String> adoptedCodexUrls, Set<String> adoptedCodexContentKeys,
                Set<String> corroboratedCodexContentKeys, Set<String> conflictContentKeys, int sameUrlGroups,
                int exactDeduped, int paraphraseDeduped, int updatedSlots, int addedNewUrls, int complementaryAdded,
                int unresolvedConflicts, int olderRejected, int corroboratedLive, long elapsedMs) {
            this(mergedSnippets, retainedLegacyUrls, retainedLegacyContentKeys, adoptedCodexUrls,
                    adoptedCodexContentKeys, corroboratedCodexContentKeys, conflictContentKeys, sameUrlGroups,
                    exactDeduped, paraphraseDeduped, updatedSlots, addedNewUrls, complementaryAdded,
                    unresolvedConflicts, olderRejected, corroboratedLive, elapsedMs,
                    addedNewUrls + updatedSlots + complementaryAdded);
        }

        public ReconciliationResult {
            mergedSnippets = List.copyOf(mergedSnippets);
            retainedLegacyUrls = Set.copyOf(retainedLegacyUrls);
            retainedLegacyContentKeys = Set.copyOf(retainedLegacyContentKeys);
            adoptedCodexUrls = Set.copyOf(adoptedCodexUrls);
            adoptedCodexContentKeys = Set.copyOf(adoptedCodexContentKeys);
            corroboratedCodexContentKeys = Set.copyOf(corroboratedCodexContentKeys);
            conflictContentKeys = Set.copyOf(conflictContentKeys);
        }

        public boolean hasAdoptedEvidence() {
            return contributionCount() > 0;
        }

        public boolean hasUnresolvedConflict() {
            return unresolvedConflicts > 0;
        }

        public boolean eligibleForLiveFreshness() {
            return !hasUnresolvedConflict() && (freshnessQualifiedContributions > 0 || corroboratedLive > 0);
        }

        public int contributionCount() {
            return addedNewUrls + updatedSlots + complementaryAdded;
        }
    }

    private static final Pattern TITLE = Pattern.compile("(?i)\\ATitle:\\h*[^\\r\\n]*(?:\\R|\\z)");
    private static final Pattern URL_FOOTER = Pattern.compile("(?im)(?:\\A|\\R)\\h*URL:\\h*[^\\r\\n]*\\z");
    private static final String URL_VALUE = "https?://[^\\s<>\\[\\]\"']+";
    private static final Pattern URL_LINE = Pattern.compile("(?im)^\\h*URL:\\h*(\\S+)");
    private static final Pattern HREF = Pattern.compile("(?i)<a\\b[^>]*?\\bhref\\s*=\\s*[\"']?(" + URL_VALUE + ")");
    private static final Pattern BARE_URL = Pattern.compile("(?i)" + URL_VALUE);
    private static final Pattern WHITESPACE = Pattern.compile("(?U)\\s+");
    private static final Pattern HTML = Pattern.compile("<[^>]+>");
    private static final Pattern LOCATOR_END = Pattern.compile("[.,;!?)]+$");
    private static final String NUMBER = "[+−-]?\\d+(?:,\\d{3})*(?:\\.\\d+)?";
    private static final String CURRENCY = "usd|us dollars?|dollars?|\\$|eur|euros?|€|krw|won|₩|원";
    private static final Pattern MONEY = Pattern.compile("(?iu)(?:\\b(?:" + CURRENCY + ")|[$€₩])\\s*("
            + NUMBER + ")|(" + NUMBER + ")\\s*(" + CURRENCY + ")(?![a-z])");
    private static final Pattern QUOTA = Pattern.compile("(?iu)(" + NUMBER + ")\\s*(?:api\\s+)?"
            + "(?:requests?|calls?)\\s*(?:/\\s*|per\\s+|each\\s+)?"
            + "(day|daily|week|weekly|month|monthly|hour|hourly|minute|minutely)\\b");
    private static final String MONTH = "jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
            + "jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?";
    private static final Pattern DATE = Pattern.compile("(?i)\\b(?:(\\d{4})(?:\\s*년\\s*|[-./])(\\d{1,2})"
            + "(?:\\s*월\\s*|[-./])(\\d{1,2})(?:\\s*일)?|(" + MONTH
            + ")\\.?\\s+(\\d{1,2})(?:(?:,\\s*|\\s+)(\\d{4}))?)(?![\\d.]+\\d)");
    private static final Pattern VERSION = Pattern.compile("(?i)(?<![\\w.])v?(\\d+\\.\\d+(?:\\.\\d+)*)"
            + "([+-][a-z0-9]+(?:[.-][a-z0-9]+)*)?(?![\\w.]*\\d)");
    private static final Pattern MONEY_IN_VERSION = Pattern.compile(MONEY.pattern(), MONEY.flags());
    private static final Pattern POLICY = Pattern.compile("(?iu)\\b((?:no longer |does not |do not |not )?"
            + "(?:requires?|needs?))\\s+(?:an?\\s+)?((?:admin(?:istrator)?\\s+)?approval)\\b");
    private static final Pattern RETENTION = Pattern.compile("(?iu)\\b(?:retained|stored)\\s+for\\s+(\\d+)\\s+days?\\b");
    private static final Pattern REFUND = Pattern.compile("(?iu)\\brefunds?\\b.{0,55}?\\b(\\d+)\\s+days?\\b");
    private static final Pattern EOL = Pattern.compile("(?iu)\\b(?:end of (?:support|life)|eol|deprecat\\w*"
            + "|discontinu\\w*|retired|sunset)\\b|지원\\s*종료|서비스\\s*종료");
    private static final Pattern LAUNCH = Pattern.compile("(?iu)\\b(?:ga|general(?:ly)? availab\\w*|"
            + "launch\\w*|release(?:d)?|rollout)\\b|출시|발매");
    private static final Pattern STATUS = Pattern.compile("(?iu)\\b(no longer (?:supports?|supported|available|operating)"
            + "|not (?:supported|available|operating|open|enabled)|unsupported|unavailable|closed|inactive|disabled"
            + "|out of stock|supports?|supported|available|operating|open|enabled|in stock)\\b"
            + "|지원하지\\s*않\\p{L}*|사용할\\s*수\\s*없\\p{L}*|미지원|불가능|불가|중단|폐점|휴무"
            + "|(?:영업|운영)\\s*종료|지원합\\p{L}*|가능합\\p{L}*|(?:정상\\s*)?(?:영업|운영)\\s*중");
    private static final Pattern NEGATIVE_STATUS = Pattern.compile("(?iu)^(?:no longer|not |un|closed|inactive|"
            + "disabled|out of stock|지원하지|사용할|미지원|불가|중단|폐점|휴무)|종료");
    private static final Pattern CLAUSE_SPLIT = Pattern.compile(
            "(?i)[.;!?]+|\\b(?:and|but|however|whereas|while)\\b|,\\s+");
    private static final Pattern CLAUSE_FACT_LITERAL = Pattern.compile(
            DATE.pattern() + "|" + VERSION.pattern() + "|" + NUMBER, Pattern.CASE_INSENSITIVE);
    private static final Pattern CLAUSE_SUBJECT_FACT = Pattern.compile(MONEY.pattern() + "|" + QUOTA.pattern()
            + "|" + DATE.pattern() + "|" + VERSION.pattern() + "|" + NUMBER + "\\s+days?\\b", Pattern.CASE_INSENSITIVE);
    private static final Pattern CLAUSE_SUBJECT_WORD = Pattern.compile("[\\p{L}\\p{N}]+");
    private static final Set<String> CLAUSE_FILLER = Set.of(
            "costs", "cost", "price", "priced", "fee", "fees", "allows", "allow", "limit", "limits",
            "supported", "unsupported", "available", "unavailable", "enabled", "disabled", "support",
            "feature", "features", "currently", "now", "still", "not", "no", "is", "are", "was", "were",
            "longer", "requests", "calls", "plan", "tier", "reaches", "scheduled", "effective", "updated",
            "version", "latest", "stable", "days", "day", "month", "monthly", "year", "annual", "usd", "eur",
            "krw", "for", "respectively");
    private static final Pattern NEGATION = Pattern.compile("(?iu)\\b(?:no|not|never|without)\\b|않|없");
    private static final Pattern REGION = Pattern.compile("(?i:\\bU\\.S\\.?|\\bUnited States\\b|\\bEuropean Union\\b)"
            + "|\\b(?:US|EU)\\b|미국|유럽");
    private static final Pattern BILLING = Pattern.compile("(?iu)\\b(monthly|annual(?:ly)?|yearly)\\b"
            + "|(?:/|\\bper\\s+)(month|year)\\b");
    private static final Pattern PLATFORM = Pattern.compile("(?iu)linux|windows|macos|android|\\bios\\b");
    private static final Pattern PLAN = Pattern.compile("(?i)\\b(basic|pro|enterprise|premium|starter|free)\\b"
            + "(?=\\s+(?:plan|tier)\\b)|\\b(?:Basic|Pro|Enterprise|Premium|Starter)\\b");
    private static final Pattern METADATA = Pattern.compile("(?iu)(?:the page footer\\b|\\bfooter reads\\b|"
            + "\\bretrieved at\\b|\\b(?:only a )?current retrieval timestamp\\b).*$");
    private static final Pattern EFFECTIVE = Pattern.compile("(?iu)(?:updated on|effective(?: from| on)?|as of)\\s*$");
    private static final Pattern STARTING = Pattern.compile("(?iu)(?:starting|effective from)\\s*$");
    private static final Pattern THROUGH = Pattern.compile("(?iu)(?:through|until)\\s*$");
    private static final Pattern ARCHIVED = Pattern.compile("(?iu)\\barchived\\b.{0,100}\\b(?:was|were)\\b");
    private static final Pattern WORD = Pattern.compile("[\\p{L}\\p{N}]+");
    private static final Set<String> COMMON_WORDS = Set.of("the", "a", "is", "are", "was", "were", "on",
            "for", "per", "of", "has", "and", "as", "from", "to", "in", "up", "it", "can", "s",
            "usd", "eur", "krw", "us", "eu", "day", "days", "month", "monthly", "year", "annual");

    private SameUrlEvidenceReconciler() {}

    public static String contentVersionHash(String snippet) {
        return hashBody(normalizedBody(snippet));
    }

    private static String hashBody(String body) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(body.getBytes(StandardCharsets.UTF_8));
            return "ver:" + HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException("SHA-256 unavailable", impossible);
        }
    }

    public static String evidenceContentKey(String canonicalUrl, String snippet) {
        return canonicalUrl + "#" + contentVersionHash(snippet);
    }

    public static String extractCanonicalUrl(String snippet) {
        if (snippet == null || snippet.isBlank()) return "";
        Matcher footer = URL_LINE.matcher(snippet);
        String explicit = null;
        while (footer.find()) explicit = footer.group(1);
        if (explicit != null) return canonicalize(explicit);
        Matcher anchor = HREF.matcher(snippet);
        if (anchor.find()) return canonicalize(anchor.group(1).replace("&amp;", "&"));
        Matcher bare = BARE_URL.matcher(snippet);
        return bare.find() ? canonicalize(LOCATOR_END.matcher(bare.group()).replaceFirst("")) : "";
    }

    private static String canonicalize(String locator) {
        String raw = locator.startsWith("url:") ? "https://" + locator.substring(4) : locator;
        String key = UrlCanonicalKey.of(RagEvidenceAttributionService.sanitizePublicUrl(raw));
        return key.startsWith("url:") ? key : "";
    }

    private static String normalizedBody(String snippet) {
        String raw = Objects.requireNonNullElse(snippet, "").strip();
        String body = URL_FOOTER.matcher(TITLE.matcher(raw).replaceFirst("")).replaceFirst("");
        return WHITESPACE.matcher(Normalizer.normalize(body, Normalizer.Form.NFKC)).replaceAll(" ").strip();
    }

    public static PairDecision compareSameUrl(String baseline, String candidate,
            boolean liveVerified, boolean cachedMode, String query) {
        return compare(new Claim(EvidenceEntry.of(baseline)), new Claim(liveEntry(candidate, liveVerified)),
                liveVerified && !cachedMode);
    }

    public static PairDecision compareSameUrl(EvidenceEntry baseline, EvidenceEntry candidate,
            boolean liveVerified, boolean cachedMode, String query) {
        return compare(new Claim(baseline), new Claim(candidate), liveVerified && !cachedMode);
    }

    /** Allows a supplemental passage to replace a snippet only when it preserves that snippet's body. */
    public static boolean extendsSameUrlBody(EvidenceEntry baseline, EvidenceEntry candidate) {
        String original = normalizedBody(baseline.snippet());
        if (original.isEmpty() || !normalizedBody(candidate.snippet()).startsWith(original + " ")) {
            return false;
        }
        var relation = compare(new Claim(baseline), new Claim(candidate), false).relation();
        return relation == SameUrlRelation.COMPLEMENTARY || relation == SameUrlRelation.PARAPHRASE_DUPLICATE;
    }

    private static PairDecision compare(Claim baseline, Claim candidate, boolean live) {
        if (!baseline.sameDocument(candidate)) return decision(null, baseline, candidate, false, "different_locator");
        Facts before = baseline.facts();
        Facts after = candidate.facts();
        boolean disjoint = before.disjointScope(after);
        LocalDate earlier = before.effectiveDate;
        LocalDate later = after.effectiveDate;
        boolean ordered = earlier != null && later != null;
        boolean candidateOlderOrArchived = !disjoint
                && ((ordered && later.isBefore(earlier)) || (after.archived && !before.archived));
        boolean undatedAgainstDated = earlier != null && later == null;
        boolean corroborated = live && candidate.entry.proof().liveCorroborated()
                && !candidateOlderOrArchived && !undatedAgainstDated
                && !baseline.text.isBlank() && !candidate.text.isBlank();
        if (candidateOlderOrArchived) {
            return decision(SameUrlRelation.OLDER_REJECTED, baseline, candidate, false, "older_assertion");
        }
        if (baseline.body.equals(candidate.body)) {
            return decision(SameUrlRelation.EXACT_DUPLICATE, baseline, candidate, corroborated, "same_body");
        }
        if (disjoint) {
            return decision(SameUrlRelation.COMPLEMENTARY, baseline, candidate, false, "different_scope");
        }
        if (before.differs(after)) {
            if (live && (candidate.entry.proof().explicitSupersedes() || (ordered && later.isAfter(earlier)))) {
                return decision(SameUrlRelation.VERIFIED_UPDATE, candidate, baseline, false, "live_supersession");
            }
            return decision(SameUrlRelation.CONFLICT_UNRESOLVED, baseline, candidate, false, "different_scoped_fact");
        }
        if (before.values.equals(after.values) && before.boundValues.equals(after.boundValues)
                && similar(baseline.text, candidate.text, !before.values.isEmpty())) {
            boolean preferCandidate = candidate.entry.proof().authoritativeSource()
                    && !baseline.entry.proof().authoritativeSource();
            return preferCandidate
                    ? decision(SameUrlRelation.PARAPHRASE_DUPLICATE, candidate, baseline, corroborated, "same_claim")
                    : decision(SameUrlRelation.PARAPHRASE_DUPLICATE, baseline, candidate, corroborated, "same_claim");
        }
        return decision(SameUrlRelation.COMPLEMENTARY, baseline, candidate, false, "different_claim");
    }

    private static PairDecision decision(SameUrlRelation relation, Claim winner, Claim challenger,
            boolean corroborated, String reason) {
        return new PairDecision(relation, winner.entry.snippet(), challenger.entry.snippet(),
                relation == SameUrlRelation.CONFLICT_UNRESOLVED, relation == SameUrlRelation.VERIFIED_UPDATE,
                corroborated, reason);
    }

    public static ReconciliationResult reconcile(List<String> baseline, List<String> candidates, int mergeCap,
            boolean liveVerified, boolean cachedMode, String query) {
        boolean live = liveVerified && !cachedMode;
        return reconcileEntries(entries(baseline), candidates == null ? List.of() : candidates.stream()
                .filter(Objects::nonNull).map(snippet -> liveEntry(snippet, live)).toList(),
                mergeCap, liveVerified, cachedMode, query);
    }

    public static ReconciliationResult reconcileEntries(List<EvidenceEntry> baseline, List<EvidenceEntry> candidates,
            int mergeCap, boolean liveVerified, boolean cachedMode, String query) {
        long started = System.nanoTime();
        Merge merge = new Merge(Math.max(0, mergeCap), liveVerified && !cachedMode);
        if (baseline != null) {
            for (EvidenceEntry entry : baseline) {
                if (merge.slots.size() >= merge.cap) break;
                if (entry != null && !entry.snippet().isBlank()) merge.add(new Claim(entry), Origin.LEGACY);
            }
        }
        if (candidates != null) {
            for (EvidenceEntry entry : candidates) {
                if (entry != null) merge.accept(new Claim(entry));
            }
        }
        return merge.result(started);
    }

    public static List<String> reconcileWithinRun(List<String> existingSnippets, String incomingSnippet, int limit) {
        return reconcile(existingSnippets, Collections.singletonList(incomingSnippet), limit, true, false, "")
                .mergedSnippets();
    }

    public static boolean hasSameUrlConflict(List<String> snippets) {
        Map<String, List<Claim>> groups = new HashMap<>();
        for (EvidenceEntry entry : entries(snippets)) {
            if (entry.canonicalUrl().isEmpty()) continue;
            Claim candidate = new Claim(entry);
            List<Claim> group = groups.computeIfAbsent(entry.canonicalUrl(), ignored -> new ArrayList<>());
            for (Claim baseline : group) {
                if (compare(baseline, candidate, false).conflictDetected()) return true;
            }
            group.add(candidate);
        }
        return false;
    }

    private static List<EvidenceEntry> entries(List<String> snippets) {
        return snippets == null ? List.of() : snippets.stream().filter(Objects::nonNull).map(EvidenceEntry::of).toList();
    }

    private static EvidenceEntry liveEntry(String snippet, boolean live) {
        return new EvidenceEntry(snippet, null, new EvidenceProof(null, false, live, false));
    }

    private enum Origin { LEGACY, ADOPTED, PARAPHRASE, CONFLICT }

    private record Slot(Claim claim, Origin origin) {}

    private record Match(int index, PairDecision decision) {}

    private static final class Merge {
        final int cap;
        final boolean live;
        final List<Slot> slots = new ArrayList<>();
        final Map<String, List<Integer>> groups = new HashMap<>();
        final Set<String> sameUrls = new HashSet<>();
        final Set<String> conflictedUrls = new HashSet<>();
        final Set<String> conflictKeys = new LinkedHashSet<>();
        final Set<String> corroboratedKeys = new HashSet<>();
        int exactDeduped, paraphraseDeduped, updatedSlots, addedNewUrls, complementaryAdded, olderRejected;
        int freshnessQualified = 0;

        Merge(int cap, boolean live) {
            this.cap = cap;
            this.live = live;
        }

        void add(Claim claim, Origin origin) {
            groups.computeIfAbsent(claim.url(), ignored -> new ArrayList<>()).add(slots.size());
            slots.add(new Slot(claim, origin));
        }

        void accept(Claim candidate) {
            if (candidate.url().isEmpty() || candidate.text.isBlank()) return;
            List<Integer> indices = groups.get(candidate.url());
            if (indices == null) {
                if (slots.size() < cap) {
                    add(candidate, Origin.ADOPTED);
                    addedNewUrls++;
                    if (live) freshnessQualified++;
                }
                return;
            }
            sameUrls.add(candidate.url());
            Match match = null;
            boolean conflict = false;
            for (int index : indices) {
                Slot slot = slots.get(index);
                PairDecision pair = compare(slot.claim(), candidate, live);
                conflict |= pair.conflictDetected();
                if (match == null || priority(pair.relation()) < priority(match.decision().relation())) {
                    match = new Match(index, pair);
                }
            }
            if (match == null) return;
            if (conflict) {
                conflictedUrls.add(candidate.url());
                conflictKeys.add(candidate.key());
            }
            apply(match, indices, candidate);
        }

        private void apply(Match match, List<Integer> indices, Claim candidate) {
            LocalDate groupMaxDate = indices.stream()
                    .map(i -> slots.get(i).claim().facts().effectiveDate())
                    .filter(Objects::nonNull)
                    .max(LocalDate::compareTo)
                    .orElse(null);
            LocalDate candidateDate = candidate.facts().effectiveDate();
            boolean candidateFreshForGroup = groupMaxDate == null
                    || candidate.entry.proof().explicitSupersedes()
                    || (candidateDate != null && !candidateDate.isBefore(groupMaxDate));
            PairDecision pair = match.decision();
            Slot incumbent = slots.get(match.index());
            switch (pair.relation()) {
                case EXACT_DUPLICATE -> {
                    exactDeduped++;
                    corroborate(pair, incumbent, candidateFreshForGroup);
                }
                case PARAPHRASE_DUPLICATE -> {
                    paraphraseDeduped++;
                    if (pair.winnerSnippet().equals(candidate.entry.snippet()) && incumbent.origin() == Origin.LEGACY) {
                        incumbent = new Slot(candidate, Origin.PARAPHRASE);
                        slots.set(match.index(), incumbent);
                    }
                    corroborate(pair, incumbent, candidateFreshForGroup);
                }
                case VERIFIED_UPDATE -> {
                    updatedSlots++;
                    if (live && candidateFreshForGroup) freshnessQualified++;
                    slots.set(match.index(), new Slot(candidate, Origin.ADOPTED));
                }
                case COMPLEMENTARY -> {
                    if (slots.size() < cap) {
                        add(candidate, Origin.ADOPTED);
                        complementaryAdded++;
                        if (live && candidateFreshForGroup) freshnessQualified++;
                    }
                }
                case CONFLICT_UNRESOLVED -> {
                    if (slots.size() < cap) add(candidate, Origin.CONFLICT);
                }
                case OLDER_REJECTED -> olderRejected++;
            }
        }

        private void corroborate(PairDecision pair, Slot retained, boolean allowed) {
            if (allowed && pair.liveCorroborated()
                    && (retained.origin() == Origin.LEGACY || retained.origin() == Origin.PARAPHRASE)) {
                corroboratedKeys.add(retained.claim().key());
            }
        }

        ReconciliationResult result(long started) {
            Set<String> legacyUrls = new LinkedHashSet<>(), legacyKeys = new LinkedHashSet<>();
            Set<String> adoptedUrls = new LinkedHashSet<>(), adoptedKeys = new LinkedHashSet<>();
            Set<String> verifiedKeys = new LinkedHashSet<>();
            for (Slot slot : slots) {
                Claim claim = slot.claim();
                if (slot.origin() == Origin.LEGACY) {
                    if (!claim.url().isEmpty()) legacyUrls.add(claim.url());
                    legacyKeys.add(claim.key());
                } else if (slot.origin() == Origin.ADOPTED) {
                    adoptedUrls.add(claim.url());
                    adoptedKeys.add(claim.key());
                }
                if (!conflictedUrls.contains(claim.url()) && corroboratedKeys.contains(claim.key())) {
                    verifiedKeys.add(claim.key());
                }
            }
            return new ReconciliationResult(slots.stream().map(slot -> slot.claim().entry.snippet()).toList(),
                    legacyUrls, legacyKeys, adoptedUrls, adoptedKeys, verifiedKeys, conflictKeys, sameUrls.size(),
                    exactDeduped, paraphraseDeduped, updatedSlots, addedNewUrls, complementaryAdded, conflictKeys.size(),
                    olderRejected, verifiedKeys.size(), TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started),
                    freshnessQualified);
        }
    }

    private static int priority(SameUrlRelation relation) {
        return switch (relation) {
            case EXACT_DUPLICATE -> 0;
            case PARAPHRASE_DUPLICATE -> 1;
            case VERIFIED_UPDATE -> 2;
            case CONFLICT_UNRESOLVED -> 3;
            case OLDER_REJECTED -> 4;
            case COMPLEMENTARY -> 5;
        };
    }

    private static final class Claim {
        final EvidenceEntry entry;
        final String body;
        final String text;
        private Facts facts;
        private String key;

        Claim(EvidenceEntry entry) {
            this.entry = entry == null ? EvidenceEntry.of(null) : entry;
            body = normalizedBody(this.entry.snippet());
            String unwrapped = BARE_URL.matcher(HTML.matcher(body).replaceAll(" ")).replaceAll(" ");
            text = METADATA.matcher(unwrapped).replaceFirst("").strip();
        }

        String url() {
            return entry.canonicalUrl();
        }

        boolean sameDocument(Claim other) {
            return !url().isEmpty() && url().equals(other.url());
        }

        String key() {
            if (key == null) key = url() + "#" + hashBody(body);
            return key;
        }

        Facts facts() {
            if (facts == null) facts = Facts.of(text, entry.proof());
            return facts;
        }
    }

    private enum Dimension { MONEY, QUOTA, POLICY, DATE, VERSION, AVAILABILITY, LIFECYCLE, RETENTION, REFUND }

    private static final Set<Dimension> CLAUSE_DIMENSIONS = Set.of(Dimension.MONEY, Dimension.QUOTA,
            Dimension.VERSION, Dimension.DATE, Dimension.REFUND, Dimension.RETENTION, Dimension.AVAILABILITY,
            Dimension.POLICY);

    private record Facts(Map<Dimension, Set<String>> values, Map<Dimension, Set<String>> boundValues,
            Set<String> currencies, String region, String billing, String platform, String plan,
            LocalDate effectiveDate, LocalDate from, LocalDate through, boolean archived) {
        static Facts of(String text, EvidenceProof proof) {
            var values = new EnumMap<Dimension, Set<String>>(Dimension.class);
            Set<String> currencies = new HashSet<>();
            var matchCounts = new EnumMap<Dimension, Integer>(Dimension.class);
            Dates dates = collectFacts(text, currencies, (dimension, value) -> {
                add(values, dimension, value);
                matchCounts.merge(dimension, 1, Integer::sum);
            });
            var boundValues = collectBoundValues(text, matchCounts);
            String region = first(REGION, text).replace(".", "").toLowerCase(Locale.ROOT);
            region = switch (region) {
                case "united states", "미국" -> "us";
                case "european union", "유럽" -> "eu";
                default -> region;
            };
            String billing = currencies.isEmpty() ? "" : first(BILLING, text).toLowerCase(Locale.ROOT);
            if (!billing.isEmpty()) billing = billing.contains("month") ? "month" : "year";
            return new Facts(values, boundValues, currencies, region, billing,
                    first(PLATFORM, text).toLowerCase(Locale.ROOT),
                    first(PLAN, text).toLowerCase(Locale.ROOT),
                    proof.effectiveDate() == null ? dates.effective() : proof.effectiveDate(), dates.from(),
                    dates.through(), ARCHIVED.matcher(text).find());
        }

        boolean disjointScope(Facts other) {
            return different(region, other.region) || different(billing, other.billing)
                    || different(platform, other.platform) || different(plan, other.plan)
                    || (!currencies.isEmpty() && !other.currencies.isEmpty() && Collections.disjoint(currencies, other.currencies))
                    || (through != null && other.from != null && through.isBefore(other.from))
                    || (other.through != null && from != null && other.through.isBefore(from));
        }

        boolean differs(Facts other) {
            for (var fact : values.entrySet()) {
                Set<String> candidate = other.values.get(fact.getKey());
                Set<String> baseline = fact.getValue();
                if (candidate == null) continue;
                if (fact.getKey() == Dimension.MONEY) {
                    for (String currency : currencies) {
                        if (other.currencies.contains(currency) && differentAmounts(baseline, candidate, currency)) return true;
                    }
                } else if (!baseline.equals(candidate)) {
                    return true;
                }
            }
            for (var fact : boundValues.entrySet()) {
                Set<String> candidate = other.boundValues.get(fact.getKey());
                if (!fact.getValue().isEmpty() && candidate != null && !candidate.isEmpty()
                        && !fact.getValue().equals(candidate)) {
                    return true;
                }
            }
            return false;
        }
    }

    private static Dates collectFacts(String text, Set<String> currencies, BiConsumer<Dimension, String> values) {
        collectMoney(text, values, currencies);
        collectNumericFacts(text, values);
        collectStatusFacts(text, values);
        return collectDates(text, values);
    }

    private static Map<Dimension, Set<String>> collectBoundValues(String text, Map<Dimension, Integer> matchCounts) {
        if (CLAUSE_DIMENSIONS.stream().noneMatch(dimension -> matchCounts.getOrDefault(dimension, 0) >= 2)) {
            return Map.of();
        }
        var boundValues = new EnumMap<Dimension, Set<String>>(Dimension.class);
        for (String clause : splitFactClauses(text)) {
            String subjects = CLAUSE_SUBJECT_FACT.matcher(clause).replaceAll(" ");
            List<String> orderedSubjects = orderedClauseSubjects(subjects);
            Map<Dimension, List<String>> clauseValues = new EnumMap<>(Dimension.class);
            collectFacts(clause, new HashSet<>(), (dimension, value) ->
                    clauseValues.computeIfAbsent(dimension, ignored -> new ArrayList<>()).add(value));
            for (var fact : clauseValues.entrySet()) {
                Dimension dimension = fact.getKey();
                if (!CLAUSE_DIMENSIONS.contains(dimension) || matchCounts.getOrDefault(dimension, 0) < 2) continue;
                List<String> values = fact.getValue();
                if (values.size() == 1) {
                    for (String word : new LinkedHashSet<>(orderedSubjects)) {
                        add(boundValues, dimension, word + "=" + values.get(0));
                    }
                } else if (orderedSubjects.size() == values.size()) {
                    for (int i = 0; i < values.size(); i++) {
                        add(boundValues, dimension, orderedSubjects.get(i) + "=" + values.get(i));
                    }
                } else {
                    String valueOrder = String.join("|", values);
                    add(boundValues, dimension, "order:" + valueOrder);
                    if (!orderedSubjects.isEmpty()) {
                        add(boundValues, dimension, "seq:" + String.join("|", orderedSubjects) + "=>" + valueOrder);
                    }
                }
            }
        }
        return boundValues;
    }

    private static List<String> orderedClauseSubjects(String rawSubjects) {
        List<String> result = new ArrayList<>();
        Matcher matcher = CLAUSE_SUBJECT_WORD.matcher(rawSubjects);
        while (matcher.find()) {
            String raw = matcher.group();
            String stem = raw.length() > 1 ? raw.replaceFirst("(?:\uC5D0\uC11C\uB294|\uC5D0\uC11C|\uB97C|\uC744|\uAC00|\uC774)$", "") : raw;
            char first = stem.charAt(0);
            String lower = stem.toLowerCase(Locale.ROOT);
            boolean singleUppercase = stem.length() == 1 && Character.isUpperCase(first);
            boolean subject = stem.length() > 1 ? Character.isLetterOrDigit(first)
                    : Character.isDigit(first) || singleUppercase
                            || (Character.isLetter(first) && !"ais".contains(lower));
            if (subject && (singleUppercase || !COMMON_WORDS.contains(lower)) && !CLAUSE_FILLER.contains(lower)) {
                result.add(lower);
            }
        }
        return result;
    }

    private static List<String> splitFactClauses(String text) {
        List<String> clauses = new ArrayList<>();
        Matcher separator = CLAUSE_SPLIT.matcher(text);
        Matcher literal = CLAUSE_FACT_LITERAL.matcher(text);
        boolean hasLiteral = literal.find();
        int start = 0;
        while (separator.find()) {
            while (hasLiteral && literal.end() <= separator.start()) hasLiteral = literal.find();
            // Keep punctuation within decimals, versions and calendar dates.
            if (hasLiteral && literal.start() < separator.start() && separator.start() < literal.end()) continue;
            clauses.add(text.substring(start, separator.start()));
            start = separator.end();
        }
        clauses.add(text.substring(start));
        return clauses;
    }

    private static void collectMoney(String text, BiConsumer<Dimension, String> values, Set<String> currencies) {
        Matcher matcher = MONEY.matcher(text);
        while (matcher.find()) {
            String spelling = matcher.group(3);
            String amount = matcher.group(2);
            if (spelling == null) {
                amount = matcher.group(1);
                spelling = matcher.group().substring(0, matcher.start(1) - matcher.start()).strip();
            }
            String currency = switch (spelling.toLowerCase(Locale.ROOT)) {
                case "eur", "euro", "euros", "€" -> "EUR";
                case "krw", "won", "₩", "원" -> "KRW";
                default -> "USD";
            };
            currencies.add(currency);
            values.accept(Dimension.MONEY, currency + ":" + number(amount));
        }
    }

    private static void collectNumericFacts(String text, BiConsumer<Dimension, String> values) {
        Matcher quota = QUOTA.matcher(text);
        while (quota.find()) {
            String interval = quota.group(2).toLowerCase(Locale.ROOT);
            interval = interval.equals("daily") ? "day" : interval.replaceFirst("ly$", "");
            values.accept(Dimension.QUOTA, number(quota.group(1)) + "/" + interval);
        }
        String nonDates = DATE.matcher(MONEY_IN_VERSION.matcher(text).replaceAll(" ")).replaceAll(" ");
        Matcher version = VERSION.matcher(nonDates);
        while (version.find()) values.accept(Dimension.VERSION, version.group().toLowerCase(Locale.ROOT).replaceFirst("^v", ""));
        Matcher refund = REFUND.matcher(text);
        while (refund.find()) values.accept(Dimension.REFUND, number(refund.group(1)));
        Matcher retention = RETENTION.matcher(text);
        while (retention.find()) values.accept(Dimension.RETENTION, number(retention.group(1)));
    }

    private static void collectStatusFacts(String text, BiConsumer<Dimension, String> values) {
        Matcher policy = POLICY.matcher(text);
        while (policy.find()) {
            String requirement = policy.group(1).toLowerCase(Locale.ROOT);
            String approver = policy.group(2).equalsIgnoreCase("approval") ? "approval" : "admin approval";
            values.accept(Dimension.POLICY, approver + ":" + (NEGATION.matcher(requirement).find() ? "no" : "yes"));
        }
        if (EOL.matcher(text).find()) {
            values.accept(Dimension.LIFECYCLE, "end_of_life");
        } else if (LAUNCH.matcher(text).find()) {
            values.accept(Dimension.LIFECYCLE, NEGATION.matcher(text).find() ? "no_launch" : "launch");
        } else {
            Matcher status = STATUS.matcher(text);
            while (status.find()) {
                values.accept(Dimension.AVAILABILITY, NEGATIVE_STATUS.matcher(status.group()).find() ? "no" : "yes");
            }
        }
    }

    private record Dates(LocalDate effective, LocalDate from, LocalDate through) {}

    private static Dates collectDates(String text, BiConsumer<Dimension, String> values) {
        LocalDate effective = null, from = null, through = null;
        Matcher matcher = DATE.matcher(text);
        while (matcher.find()) {
            try {
                int month = matcher.group(4) == null ? Integer.parseInt(matcher.group(2))
                        : (List.of("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
                                .indexOf(matcher.group(4).substring(0, 3).toLowerCase(Locale.ROOT)) + 1);
                int day = Integer.parseInt(matcher.group(4) == null ? matcher.group(3) : matcher.group(5));
                String year = matcher.group(4) == null ? matcher.group(1) : matcher.group(6);
                LocalDate date = year == null ? null : LocalDate.of(Integer.parseInt(year), month, day);
                String prefix = text.substring(Math.max(0, matcher.start() - 30), matcher.start());
                if (date != null && EFFECTIVE.matcher(prefix).find()) {
                    effective = date;
                } else {
                    values.accept(Dimension.DATE, date == null ? MonthDay.of(month, day).toString() : date.toString());
                }
                if (date != null && STARTING.matcher(prefix).find()) from = date;
                if (date != null && THROUGH.matcher(prefix).find()) through = date;
            } catch (DateTimeException ignored) {
                // An invalid calendar value supplies neither a date claim nor effective-date proof.
            }
        }
        return new Dates(effective, from, through);
    }

    private static void add(Map<Dimension, Set<String>> values, Dimension dimension, String value) {
        values.computeIfAbsent(dimension, ignored -> new HashSet<>()).add(value);
    }

    private static boolean different(String a, String b) {
        return !a.isEmpty() && !b.isEmpty() && !a.equals(b);
    }

    private static boolean differentAmounts(Set<String> baseline, Set<String> candidate, String currency) {
        String prefix = currency + ":";
        return !baseline.stream().filter(value -> value.startsWith(prefix)).toList().stream().allMatch(candidate::contains)
                || !candidate.stream().filter(value -> value.startsWith(prefix)).allMatch(baseline::contains);
    }

    private static String first(Pattern pattern, String text) {
        Matcher matcher = pattern.matcher(text);
        return matcher.find() ? matcher.group() : "";
    }

    private static String number(String amount) {
        return new BigDecimal(amount.replace(",", "").replace('−', '-')).stripTrailingZeros().toPlainString();
    }

    private static boolean similar(String baseline, String candidate, boolean sameFacts) {
        String left = baseline.toLowerCase(Locale.ROOT);
        String right = candidate.toLowerCase(Locale.ROOT);
        Set<String> firstWords = words(left);
        Set<String> secondWords = words(right);
        if (jaccard(firstWords, secondWords) >= 0.45 || jaccard(grams(left), grams(right)) >= 0.45) return true;
        return sameFacts && !Collections.disjoint(firstWords, secondWords);
    }

    private static Set<String> words(String text) {
        return new HashSet<>(orderedWords(text));
    }

    private static List<String> orderedWords(String text) {
        List<String> result = new ArrayList<>();
        Matcher matcher = WORD.matcher(text);
        while (matcher.find()) {
            String word = matcher.group().replaceFirst("(?:에서는|에서|를|을|가|이)$", "");
            if (word.length() > 1 && Character.isLetter(word.charAt(0)) && !COMMON_WORDS.contains(word)) result.add(word);
        }
        return result;
    }

    private static Set<String> grams(String text) {
        Set<String> result = new HashSet<>();
        for (int i = 0; i + 3 <= text.length(); i++) result.add(text.substring(i, i + 3));
        return result;
    }

    private static double jaccard(Set<String> left, Set<String> right) {
        int common = 0;
        for (String value : left) if (right.contains(value)) common++;
        int union = left.size() + right.size() - common;
        return union == 0 ? 0 : (double) common / union;
    }
}
