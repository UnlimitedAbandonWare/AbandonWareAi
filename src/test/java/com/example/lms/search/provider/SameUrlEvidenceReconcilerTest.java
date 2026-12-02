package com.example.lms.search.provider;

import com.example.lms.gptsearch.decision.SearchVolatilityClassifier;
import com.example.lms.search.provider.SameUrlEvidenceReconciler.EvidenceEntry;
import com.example.lms.search.provider.SameUrlEvidenceReconciler.EvidenceProof;
import com.example.lms.search.provider.SameUrlEvidenceReconciler.ReconciliationResult;
import com.example.lms.search.provider.SameUrlEvidenceReconciler.SameUrlRelation;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestReporter;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.TimeUnit;

import static com.example.lms.search.provider.SameUrlEvidenceReconciler.SameUrlRelation.*;
import static org.assertj.core.api.Assertions.assertThat;

class SameUrlEvidenceReconcilerTest {
    private static final String HOST = "https://docs.example.com";
    private static final String BASIC_PRICE = "Basic costs USD 15/month.";
    private static final String US_PRICE_OLD = "U.S. Basic costs USD 15/month.";
    private static final String US_PRICE_NEW = "U.S. Basic costs USD 19/month.";
    private static final String QUOTA_OLD = "Basic allows 100 requests/day.";
    private static final String QUOTA_NEW = "Basic allows 250 requests/day.";
    private static final String VERSION_OLD = "The latest stable CLI version is 2.4.0.";
    private static final String VERSION_NEW = "The latest stable CLI version is 2.5.0.";
    private static final String SUPPORT_YES = "Linux CSV export is supported.";
    private static final String SUPPORT_NO = "Linux CSV export is unsupported.";
    private static final EvidenceProof OLD = publisherProof("2026-10-01", false);
    private static final EvidenceProof NEW = publisherProof("2026-11-15", true);

    @Test
    void meetsFrozenSameUrlEvidenceV1Benchmark(TestReporter reporter) {
        List<Fixture> cases = frozenCases();
        assertThat(cases).hasSize(32);
        List<String> incorrect = new ArrayList<>();
        List<String> missedCritical = new ArrayList<>();
        List<String> falseSupersessions = new ArrayList<>();
        long elapsedNanos = 0;
        long maxElapsedNanos = 0;
        for (int i = 0; i < cases.size(); i++) {
            Fixture fixture = cases.get(i);
            String label = "case %02d".formatted(i + 1);
            var pair = SameUrlEvidenceReconciler.compareSameUrl(
                    fixture.baseline().get(0), fixture.candidate(), true, false, "");
            long started = System.nanoTime();
            ReconciliationResult result = SameUrlEvidenceReconciler.reconcileEntries(
                    fixture.baseline(), List.of(fixture.candidate()), fixture.cap(), true, false, "");
            long duration = System.nanoTime() - started;
            elapsedNanos += duration;
            maxElapsedNanos = Math.max(maxElapsedNanos, duration);
            boolean conflict = fixture.relation() == CONFLICT_UNRESOLVED;
            if (!Objects.equals(pair.relation(), fixture.relation()) || pair.conflictDetected() != conflict
                    || pair.slotReplaced() != (fixture.relation() == VERIFIED_UPDATE)
                    || !matchesMerge(fixture, result)) {
                incorrect.add(label + " expected " + fixture.relation() + " observed " + pair.relation()
                        + " with " + result.contributionCount() + " contributions");
            }
            if (fixture.criticalChange() && (pair.relation() != fixture.relation()
                    || (conflict && !result.hasUnresolvedConflict())
                    || (fixture.relation() == VERIFIED_UPDATE && result.updatedSlots() != 1)
                    || (fixture.relation() == OLDER_REJECTED && result.olderRejected() != 1))) {
                missedCritical.add(label);
            }
            if (fixture.relation() != VERIFIED_UPDATE && (pair.slotReplaced() || result.updatedSlots() != 0)) {
                falseSupersessions.add(label);
            }
            assertThat(result.elapsedMs()).as(label + " elapsedMs").isNotNegative();
        }
        int correct = cases.size() - incorrect.size();
        reporter.publishEntry("same-url-evidence-v1", "%d/%d correct, %d missed changes, %d false supersessions, "
                .formatted(correct, cases.size(), missedCritical.size(), falseSupersessions.size())
                + "%d µs total reconciliation, %d µs max"
                .formatted(TimeUnit.NANOSECONDS.toMicros(elapsedNanos), TimeUnit.NANOSECONDS.toMicros(maxElapsedNanos)));
        assertThat(correct).as("accuracy across all 32 fixtures, mismatches %s", incorrect)
                .isGreaterThanOrEqualTo(29);
        assertThat(missedCritical.size()).as("missed critical-fact changes %s", missedCritical).isZero();
        assertThat(falseSupersessions).as("false supersessions").isEmpty();
    }

    private static List<Fixture> frozenCases() {
        return List.of(
                // 01–04: wrapper, whitespace, live corroboration and tracking identity.
                same("/pricing", BASIC_PRICE, "Basic  costs USD 15/month.", EXACT_DUPLICATE),
                same("/limits", "Title: Limits\nBasic permits 100 requests/day.",
                        "Title: API limits\nBasic permits 100 requests/day.", EXACT_DUPLICATE),
                new Fixture(List.of(entry("/support", "Linux exports are supported.")),
                        entry("/support", "Linux exports are supported.", new EvidenceProof(null, false, true, true)),
                        EXACT_DUPLICATE, 1, true, false),
                different("/pricing?utm_source=a", "/pricing?gclid=b#plans", BASIC_PRICE, BASIC_PRICE, EXACT_DUPLICATE),
                // 05–08: equivalent price, quota, Korean polarity and calendar formatting.
                same("/pricing", "Basic costs USD 15.00 per month.",
                        "Basic’s monthly charge is 15 US dollars.", PARAPHRASE_DUPLICATE),
                same("/limits", "Basic permits up to 100 API requests daily.",
                        "Basic has a limit of 100 API calls per day.", PARAPHRASE_DUPLICATE),
                same("/support", "Linux에서 CSV 내보내기를 지원합니다.",
                        "Linux에서는 CSV 내보내기가 가능합니다.", PARAPHRASE_DUPLICATE),
                same("/release", "Atlas GA is scheduled for 2026-12-18.",
                        "Atlas becomes generally available on December 18, 2026.", PARAPHRASE_DUPLICATE),
                // 09–16: each trusted, newer publisher assertion replaces the only available slot.
                update("/pricing", US_PRICE_OLD, US_PRICE_NEW),
                update("/limits", QUOTA_OLD, QUOTA_NEW),
                update("/policy", "Workspace invitations require admin approval.",
                        "Workspace invitations no longer require admin approval."),
                update("/schedule", "The application deadline is December 8, 2026.",
                        "The application deadline is December 15, 2026."),
                update("/downloads", VERSION_OLD, VERSION_NEW),
                update("/support", SUPPORT_NO, SUPPORT_YES),
                update("/release", "Atlas GA is scheduled for December 12, 2026.",
                        "Atlas GA is scheduled for December 18, 2026."),
                update("/lifecycle", "Atlas v1 reaches end of support on December 31, 2026.",
                        "Atlas v1 reaches end of support on February 28, 2027."),
                // 17–20: complementary claims under a full cap.
                same("/api", "API v2 supports bulk export.", "Export files are retained for 30 days.", COMPLEMENTARY),
                same("/pricing", US_PRICE_OLD, "EU Basic costs EUR 17/month.", COMPLEMENTARY),
                same("/pricing", "U.S. Basic costs USD 15 on monthly billing.",
                        "U.S. Basic costs USD 150 on annual billing.", COMPLEMENTARY),
                new Fixture(List.of(entry("/limits", "Basic allows 100 requests/day through December 31, 2026.")),
                        entry("/limits", "Basic allows 250 requests/day starting January 1, 2027.",
                                publisherProof("2027-01-01", false)), COMPLEMENTARY, 1, false, false),
                // 21–26: unresolved changes, including footer and retrieval timestamps.
                same("/support", SUPPORT_YES, SUPPORT_NO, CONFLICT_UNRESOLVED),
                same("/pricing", US_PRICE_OLD, US_PRICE_NEW + " The page footer reads December 1, 2026.",
                        CONFLICT_UNRESOLVED),
                same("/schedule", "Applications close December 8, 2026.",
                        "Applications close December 15, 2026.", CONFLICT_UNRESOLVED),
                same("/downloads", VERSION_OLD, VERSION_NEW, CONFLICT_UNRESOLVED),
                same("/limits", QUOTA_OLD, QUOTA_NEW + " Only a current retrieval timestamp is available.",
                        CONFLICT_UNRESOLVED),
                different("/support?utm_campaign=a", "/support?fbclid=b", SUPPORT_YES, SUPPORT_NO, CONFLICT_UNRESOLVED),
                // 27–28: explicit older publisher assertions.
                older("/pricing", US_PRICE_NEW, "Archived U.S. Basic price was USD 15/month."),
                older("/downloads", VERSION_NEW, "Archived stable CLI version was 2.4.0."),
                // 29–32: different document identifiers, pages, paths and cross-host control.
                new Fixture(List.of(entry("/docs?id=atlas-a", "Atlas A overview."),
                        EvidenceEntry.of("Atlas background, first hit."),
                        EvidenceEntry.of("Atlas background, second hit.")),
                        entry("/docs?id=atlas-b", "Atlas B specifications."), null, 3, false, false),
                different("/manual?page=1", "/manual?page=2", "CSV export setup is covered here.",
                        "PDF export setup is covered here.", null),
                different("/service/a", "/service/b", "Service A is operating.", "Service B is closed.", null),
                new Fixture(List.of(entry("/status", "Atlas is operating.")),
                        entry("https://notice.example.org/alert", "Atlas is closed."), null, 2, false, true));
    }

    private static boolean matchesMerge(Fixture fixture, ReconciliationResult result) {
        List<String> original = fixture.baseline().stream().map(EvidenceEntry::snippet).toList();
        String incoming = fixture.candidate().snippet();
        SameUrlRelation relation = fixture.relation();
        if (relation == null) return matchesDistinct(fixture, result, original);
        if (result.sameUrlGroups() != 1 || result.addedNewUrls() != 0 || result.complementaryAdded() != 0) return false;
        boolean update = relation == VERIFIED_UPDATE;
        boolean conflict = relation == CONFLICT_UNRESOLVED;
        String incomingKey = contentKey(fixture.candidate());
        String originalKey = contentKey(fixture.baseline().get(0));
        return result.mergedSnippets().equals(update ? List.of(incoming) : original)
                && result.contributionCount() == (update ? 1 : 0)
                && result.hasAdoptedEvidence() == update
                && result.updatedSlots() == (update ? 1 : 0)
                && result.exactDeduped() == (relation == EXACT_DUPLICATE ? 1 : 0)
                && result.paraphraseDeduped() == (relation == PARAPHRASE_DUPLICATE ? 1 : 0)
                && result.olderRejected() == (relation == OLDER_REJECTED ? 1 : 0)
                && result.unresolvedConflicts() == (conflict ? 1 : 0)
                && result.conflictContentKeys().contains(incomingKey) == conflict
                && result.retainedLegacyContentKeys().contains(originalKey) == !update
                && result.adoptedCodexContentKeys().contains(incomingKey) == update
                && result.corroboratedCodexContentKeys().contains(originalKey) == fixture.corroborated()
                && result.corroboratedLive() == (fixture.corroborated() ? 1 : 0)
                && result.eligibleForLiveFreshness() == (update || fixture.corroborated());
    }

    private static boolean matchesDistinct(Fixture fixture, ReconciliationResult result, List<String> original) {
        boolean admitted = original.size() < fixture.cap();
        List<String> expected = new ArrayList<>(original);
        if (admitted) expected.add(fixture.candidate().snippet());
        return result.sameUrlGroups() == 0 && result.mergedSnippets().equals(expected)
                && !result.hasUnresolvedConflict() && result.corroboratedLive() == 0
                && result.addedNewUrls() == (admitted ? 1 : 0)
                && result.contributionCount() == (admitted ? 1 : 0)
                && result.eligibleForLiveFreshness() == admitted
                && SearchVolatilityClassifier.detectSnippetConflict(expected) == fixture.crossHostConflict();
    }

    @Test
    void hashesClaimBodyAndPreservesMaterialTokens() {
        String canonical = "url:docs.example.com/pricing";
        String baseline = "Title: Pricing\nBasic costs USD ＋１５.００ and is supported.\nURL: " + HOST + "/pricing";
        String alternate = "title: Plan\nBasic  costs USD +15.00 and is supported.\nurl: " + HOST + "/pricing?gclid=x";
        String hash = SameUrlEvidenceReconciler.contentVersionHash(baseline);
        assertThat(hash).matches("ver:[a-f0-9]{64}");
        assertThat(SameUrlEvidenceReconciler.evidenceContentKey(canonical, alternate)).isEqualTo(canonical + "#" + hash);
        for (String changed : List.of(alternate.replace("+15", "-15"), alternate.replace("USD", "EUR"),
                alternate.replace("supported", "not supported"), alternate.replace("15", "19"))) {
            assertThat(SameUrlEvidenceReconciler.contentVersionHash(changed)).isNotEqualTo(hash);
        }
        assertThat(SameUrlEvidenceReconciler.extractCanonicalUrl("<a href='" + HOST + "/pricing'>source</a>"))
                .isEqualTo(canonical);
        assertThat(SameUrlEvidenceReconciler.extractCanonicalUrl("URL: https://server.internal/private")).isEmpty();
    }

    @Test
    void corroboratesOnlyLiveRetainedContentAndTracksConflictEvenAtCapacity() {
        String baseline = entry("/support", SUPPORT_YES).snippet();
        String duplicate = entry("/support?utm_source=check", SUPPORT_YES).snippet();
        String disagreement = entry("/support", SUPPORT_NO).snippet();
        var match = SameUrlEvidenceReconciler.reconcile(List.of(baseline), List.of(duplicate), 1, true, false, "");
        assertThat(match.corroboratedLive()).isEqualTo(1);
        assertThat(match.contributionCount()).isZero();
        assertThat(match.eligibleForLiveFreshness()).isTrue();
        assertThat(SameUrlEvidenceReconciler.reconcile(List.of(baseline), List.of(duplicate), 1, true, true, "")
                .eligibleForLiveFreshness()).isFalse();
        var conflict = SameUrlEvidenceReconciler.reconcile(
                List.of(baseline), List.of(duplicate, disagreement), 1, true, false, "");
        assertThat(conflict.mergedSnippets()).containsExactly(baseline);
        assertThat(conflict.unresolvedConflicts()).isEqualTo(1);
        assertThat(conflict.corroboratedLive()).isZero();
        assertThat(conflict.eligibleForLiveFreshness()).isFalse();
    }

    private static Fixture same(String path, String baseline, String candidate, SameUrlRelation relation) {
        return different(path, path, baseline, candidate, relation);
    }

    private static Fixture different(String left, String right, String baseline, String candidate, SameUrlRelation relation) {
        return new Fixture(List.of(entry(left, baseline)), entry(right, candidate), relation,
                relation == null ? 2 : 1, false, false);
    }

    private static Fixture update(String path, String baseline, String candidate) {
        return new Fixture(List.of(entry(path, baseline, OLD)), entry(path, candidate, NEW),
                VERIFIED_UPDATE, 1, false, false);
    }

    private static Fixture older(String path, String baseline, String candidate) {
        return new Fixture(List.of(entry(path, baseline, NEW)), entry(path, candidate, OLD),
                OLDER_REJECTED, 1, false, false);
    }

    private static EvidenceEntry entry(String locator, String text) {
        return entry(locator, text, EvidenceProof.none());
    }

    private static EvidenceEntry entry(String locator, String text, EvidenceProof proof) {
        String url = locator.startsWith("/") ? HOST + locator : locator;
        return new EvidenceEntry(text + "\nURL: " + url, null, proof);
    }

    private static String contentKey(EvidenceEntry entry) {
        return SameUrlEvidenceReconciler.evidenceContentKey(entry.canonicalUrl(), entry.snippet());
    }

    private static EvidenceProof publisherProof(String date, boolean supersedes) {
        return new EvidenceProof(LocalDate.parse(date), supersedes, false, true);
    }

    private record Fixture(List<EvidenceEntry> baseline, EvidenceEntry candidate, SameUrlRelation relation, int cap,
            boolean corroborated, boolean crossHostConflict) {
        boolean criticalChange() {
            return relation == VERIFIED_UPDATE || relation == CONFLICT_UNRESOLVED || relation == OLDER_REJECTED;
        }
    }

    @Test
    void swappedFeatureSupportIsNotCollapsedAsParaphrase() {
        String baseline = "Linux CSV export is supported. macOS PDF export is unsupported.";
        String candidate = "Linux CSV export is unsupported. macOS PDF export is supported.";
        assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                entry("/support", baseline), entry("/support", candidate), true, false, "").relation())
                .isEqualTo(CONFLICT_UNRESOLVED);
        assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                entry("/support", baseline, OLD), entry("/support", candidate, publisherProof("2026-11-01", false)),
                true, false, "").relation()).isEqualTo(VERIFIED_UPDATE);
    }

    @Test
    void undatedOrOlderCopyOfDatedClaimDoesNotCorroborateLiveFreshness() {
        var baseline = entry("/support", SUPPORT_YES, publisherProof("2026-11-01", false));
        var liveProof = new EvidenceProof(null, false, true, false);
        var undatedCopy = entry("/support", SUPPORT_YES, liveProof);
        var undated = SameUrlEvidenceReconciler.reconcileEntries(
                List.of(baseline), List.of(undatedCopy), 1, true, false, "");
        assertThat(undated.corroboratedLive()).isZero();
        assertThat(undated.eligibleForLiveFreshness()).isFalse();

        var olderProof = new EvidenceProof(LocalDate.parse("2026-10-01"), false, true, false);
        var olderCopy = entry("/support", SUPPORT_YES, olderProof);
        var archivedCopy = entry("/support", "Archived: Linux CSV export was supported.", liveProof);
        for (var copy : List.of(olderCopy, archivedCopy)) {
            var rejected = SameUrlEvidenceReconciler.reconcileEntries(
                    List.of(baseline), List.of(copy), 1, true, false, "");
            assertThat(rejected.olderRejected()).isOne();
            assertThat(rejected.corroboratedLive()).isZero();
            assertThat(rejected.eligibleForLiveFreshness()).isFalse();
        }
    }

    @Test
    void swappedMultiProductPricesAndQuotasAreNotCollapsedAsParaphrase() {
        String prices = "Basic costs $10/month and Pro costs $20/month.";
        String swappedPrices = "Basic costs $20/month and Pro costs $10/month.";
        assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                entry("/pricing", prices), entry("/pricing", swappedPrices), true, false, "").relation())
                .isEqualTo(CONFLICT_UNRESOLVED);
        assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                entry("/pricing", prices, OLD), entry("/pricing", swappedPrices, publisherProof("2026-11-01", false)),
                true, false, "").relation()).isEqualTo(VERIFIED_UPDATE);

        String quotas = "Basic allows 100 requests/day and Pro allows 500 requests/day.";
        String swappedQuotas = "Basic allows 500 requests/day and Pro allows 100 requests/day.";
        assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                entry("/limits", quotas), entry("/limits", swappedQuotas), true, false, "").relation())
                .isEqualTo(CONFLICT_UNRESOLVED);

        String paraphrase = "Monthly fee for Basic is USD 10, while Pro is USD 20/month.";
        assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                entry("/pricing", prices), entry("/pricing", paraphrase), true, false, "").relation())
                .isEqualTo(PARAPHRASE_DUPLICATE);
    }

    @Test
    void undatedComplementaryFactAgainstDatedBaselineDoesNotPromoteLiveFreshness() {
        String baseline = entry("/reference", "As of 2026-11-01, Basic costs USD 15/month.").snippet();
        String undated = entry("/reference", SUPPORT_YES).snippet();
        String dated = entry("/reference", "As of 2026-11-15, " + SUPPORT_YES).snippet();

        var retained = SameUrlEvidenceReconciler.reconcile(List.of(baseline), List.of(undated), 2, true, false, "");
        assertThat(retained.mergedSnippets()).containsExactly(baseline, undated);
        assertThat(retained.complementaryAdded()).isOne();
        assertThat(retained.contributionCount()).isOne();
        assertThat(retained.eligibleForLiveFreshness()).isFalse();

        var qualified = SameUrlEvidenceReconciler.reconcile(List.of(baseline), List.of(dated), 2, true, false, "");
        assertThat(qualified.mergedSnippets()).containsExactly(baseline, dated);
        assertThat(qualified.complementaryAdded()).isOne();
        assertThat(qualified.eligibleForLiveFreshness()).isTrue();
    }

    @Test
    void undatedDuplicateOfSiblingSlotInDatedGroupDoesNotPromoteLiveFreshness() {
        String undated = entry("/pricing", SUPPORT_YES).snippet();
        List<String> baseline = List.of(
                entry("/pricing", "As of 2026-11-01, Basic costs USD 15/month.").snippet(), undated);
        var duplicate = SameUrlEvidenceReconciler.reconcile(baseline, List.of(undated), 2, true, false, "");
        assertThat(duplicate.exactDeduped()).isOne();
        assertThat(duplicate.corroboratedLive()).isZero();
        assertThat(duplicate.eligibleForLiveFreshness()).isFalse();

        String dated = entry("/pricing", "As of 2026-11-15, " + SUPPORT_YES).snippet();
        var refreshed = SameUrlEvidenceReconciler.reconcile(baseline, List.of(dated), 2, true, false, "");
        assertThat(refreshed.eligibleForLiveFreshness()).isTrue();
    }

    @Test
    void intraClauseSwappedPricesAreNotCollapsedAsParaphrase() {
        String baseline = "Atlas/Boreal cost $10/$20 respectively.";
        String candidate = "Atlas/Boreal cost $20/$10 respectively.";
        assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                entry("/pricing", baseline), entry("/pricing", candidate), true, false, "").relation())
                .isEqualTo(CONFLICT_UNRESOLVED);
        assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                entry("/pricing", baseline, OLD), entry("/pricing", candidate, publisherProof("2026-11-01", false)),
                true, false, "").relation()).isEqualTo(VERIFIED_UPDATE);
    }

    @Test
    void olderSiblingUpdateDoesNotQualifyGroupFreshnessAgainstNewerSameUrlEntry() {
        List<String> baseline = List.of(
                entry("/pricing", "As of 2026-11-01, Basic costs USD 15/month.").snippet(),
                entry("/pricing", "Effective 2026-12-01, Linux CSV export is supported.").snippet());
        String older = entry("/pricing", "As of 2026-11-15, Basic costs USD 19/month.").snippet();
        var olderUpdate = SameUrlEvidenceReconciler.reconcile(baseline, List.of(older), 2, true, false, "");
        assertThat(olderUpdate.updatedSlots()).isOne();
        assertThat(olderUpdate.eligibleForLiveFreshness()).isFalse();

        String newer = entry("/pricing", "As of 2026-12-05, Basic costs USD 19/month.").snippet();
        var newerUpdate = SameUrlEvidenceReconciler.reconcile(baseline, List.of(newer), 2, true, false, "");
        assertThat(newerUpdate.updatedSlots()).isOne();
        assertThat(newerUpdate.eligibleForLiveFreshness()).isTrue();
    }

    @Test
    void singleLetterAndDigitModelPriceSwapsAreNotCollapsedAsParaphrase() {
        for (List<String> subjects : List.of(List.of("Model A", "Model B"), List.of("Plan 1", "Plan 2"))) {
            String baseline = "%s costs $10. %s costs $20.".formatted(subjects.get(0), subjects.get(1));
            String candidate = "%s costs $20. %s costs $10.".formatted(subjects.get(0), subjects.get(1));
            assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                    entry("/pricing", baseline), entry("/pricing", candidate), true, false, "").relation())
                    .isEqualTo(CONFLICT_UNRESOLVED);
            assertThat(SameUrlEvidenceReconciler.compareSameUrl(
                    entry("/pricing", baseline, OLD),
                    entry("/pricing", candidate, publisherProof("2026-11-01", false)), true, false, "").relation())
                    .isEqualTo(VERIFIED_UPDATE);
        }
    }
}
