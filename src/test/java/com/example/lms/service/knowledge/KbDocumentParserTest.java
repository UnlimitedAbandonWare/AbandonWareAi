package com.example.lms.service.knowledge;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class KbDocumentParserTest {

    @Test
    void sectionIdsDependOnHeadingNotPosition() {
        var a = KbDocumentParser.parse(KbDocumentIngestServiceTest.doc("kb-alpha-topic", "verified", 0.9, "Body."));
        String reordered = KbDocumentIngestServiceTest.doc("kb-alpha-topic", "verified", 0.9, "Body.")
                .replace("## 문제와 배경\nBody.\n\n## 검증 결과\nVerified against the source.\n",
                        "## 검증 결과\nVerified against the source.\n\n## 문제와 배경\nBody.\n");
        var b = KbDocumentParser.parse(reordered);
        assertThat(a.sections()).hasSize(2);
        assertThat(a.sections().stream().map(KbDocumentParser.KbSection::id).sorted().toList())
                .isEqualTo(b.sections().stream().map(KbDocumentParser.KbSection::id).sorted().toList());
        assertThat(a.approvalBlocker("kb-alpha-topic", 0.7)).isEmpty();
        assertThat(a.sourceUrls()).containsExactly("https://example.org/a");
        assertThat(a.lastVerified()).isEqualTo("2026-12-12");
    }

    @Test
    void longSectionsSplitIntoBoundedPartsAndPayloadHasNoMarkdownHeadings() {
        String para = "가".repeat(700);
        var doc = KbDocumentParser.parse(KbDocumentIngestServiceTest.doc("kb-long-topic", "verified", 0.9,
                para + "\n\n" + para + "\n\n" + para));
        List<KbDocumentParser.KbSection> parts = doc.sections().stream()
                .filter(s -> s.heading().equals("문제와 배경")).toList();
        assertThat(parts).hasSizeGreaterThan(1);
        assertThat(parts).allMatch(s -> s.text().length() <= KbDocumentParser.MAX_PART_CHARS);
        assertThat(parts.get(0).id()).endsWith(":p0");
        String payload = KbDocumentParser.renderPayload(doc, doc.sections().get(0));
        assertThat(payload).doesNotContain("## ").startsWith("[지식 문서] ").contains("관련 질문: q one | q two");
        assertThat(KbDocumentParser.renderPayload(doc, doc.sections().get(1))).doesNotContain("관련 질문");
    }

    @Test
    void approvalContractRejectsUnverifiedPrivateOrMismatchedDocuments() {
        var cand = KbDocumentParser.parse(KbDocumentIngestServiceTest.doc("kb-alpha-topic", "candidate", 0.9, "B."));
        assertThat(cand.approvalBlocker("kb-alpha-topic", 0.7)).isEqualTo("not_verified");
        var low = KbDocumentParser.parse(KbDocumentIngestServiceTest.doc("kb-alpha-topic", "verified", 0.5, "B."));
        assertThat(low.approvalBlocker("kb-alpha-topic", 0.7)).isEqualTo("low_confidence");
        var ok = KbDocumentParser.parse(KbDocumentIngestServiceTest.doc("kb-alpha-topic", "verified", 0.9, "B."));
        assertThat(ok.approvalBlocker("kb-other-topic", 0.7)).isEqualTo("filename_mismatch");
        var priv = KbDocumentParser.parse(KbDocumentIngestServiceTest.doc("kb-alpha-topic", "verified", 0.9, "B.")
                .replace("sharing: public", "sharing: private"));
        assertThat(priv.approvalBlocker("kb-alpha-topic", 0.7)).isEqualTo("not_public");
        assertThatThrownBy(() -> KbDocumentParser.parse("no front matter")).isInstanceOf(IllegalArgumentException.class);
    }
}
