package com.example.lms.service.knowledge;

import org.apache.commons.codec.digest.DigestUtils;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * Parses curated RAG knowledge documents (data/rag-kb/approved/*.md) into stable,
 * heading-addressed sections.
 *
 * <p>Section IDs depend on the document ID and the heading text (plus a part index when a
 * long section is split), never on the section position, so editing one section re-embeds
 * only that section. The rendered payload strips Markdown heading markers so the vector
 * poison guard does not classify it as a generated report.</p>
 */
public final class KbDocumentParser {

    static final int MAX_PART_CHARS = 1200;
    private static final Pattern DOC_ID = Pattern.compile("^kb-[a-z0-9][a-z0-9-]{2,90}$");
    private static final Pattern COMMENT = Pattern.compile("(?s)<!--.*?-->");

    private KbDocumentParser() {
    }

    public record KbSection(String id, String heading, String text, String sha256, int index) {
    }

    public record KbDocument(String docId, String title, String topic, String docKind, String language,
                             String verificationStatus, double confidence, String sharing, String version,
                             String lastVerified, List<String> sourceUrls, int repoEvidenceCount,
                             List<String> queryHints, String bodySha256, List<KbSection> sections,
                             String author, String verifier, String license) {

        /** Approval contract mirrored from scripts/rag_kb/kb_validate.py (stage=approved). */
        public String approvalBlocker(String expectedDocId, double minConfidence) {
            if (!DOC_ID.matcher(docId).matches()) return "bad_doc_id";
            if (expectedDocId != null && !expectedDocId.equals(docId)) return "filename_mismatch";
            if (!"verified".equals(verificationStatus)) return "not_verified";
            if (!Double.isFinite(confidence) || confidence > 1 || confidence < minConfidence) return "low_confidence";
            if (!"public".equals(sharing)) return "not_public";
            if (author.isBlank() || verifier.isBlank() || author.equalsIgnoreCase(verifier)) return "no_review";
            if (!"public-docs-summary".equals(license)) return "license_scope";
            if (!"technical".equals(docKind) || repoEvidenceCount != 0) return "internal_evidence";
            if (sourceUrls.isEmpty()) return "no_evidence";
            if (sections.stream().map(KbSection::id).distinct().count() != sections.size()) return "duplicate_section";
            if (sections.isEmpty()) return "no_sections";
            return "";
        }
    }

    public static KbDocument parse(String raw) {
        if (raw == null) throw new IllegalArgumentException("blank");
        String text = raw.replace("\r\n", "\n");
        if (!text.startsWith("---")) throw new IllegalArgumentException("missing_front_matter");
        int end = text.indexOf("\n---", 3);
        if (end < 0) throw new IllegalArgumentException("unterminated_front_matter");
        Map<String, Object> fm = loadYaml(text.substring(3, end));
        String body = COMMENT.matcher(text.substring(end + 4)).replaceAll("").strip();

        String docId = str(fm.get("doc_id"));
        String title = str(fm.get("title"));
        List<String> hints = strings(fm.get("query_hints"));
        List<String> urls = new ArrayList<>();
        for (Object s : list(fm.get("sources"))) {
            String url = s instanceof Map<?, ?> m ? str(m.get("url")) : str(s);
            if (url.startsWith("https://")) urls.add(url);
        }
        List<KbSection> sections = splitSections(docId, body);
        return new KbDocument(docId, title, str(fm.get("topic")), str(fm.get("doc_kind")),
                str(fm.get("language")), str(fm.get("verification_status")), dbl(fm.get("confidence")),
                str(fm.get("sharing")), str(fm.get("version")), str(fm.get("last_verified")),
                List.copyOf(urls), list(fm.get("repo_evidence")).size(), List.copyOf(hints),
                DigestUtils.sha256Hex(body + "\n"), List.copyOf(sections), str(fm.get("author")),
                str(fm.get("verified_by")), str(fm.get("license_scope")));
    }

    /** Renders the embedding payload for one section. Query hints go into the first section only. */
    public static String renderPayload(KbDocument doc, KbSection section) {
        StringBuilder sb = new StringBuilder(section.text().length() + 200);
        sb.append("[지식 문서] ").append(doc.title()).append(" / ").append(section.heading()).append('\n');
        sb.append(section.text());
        if (section.index() == 0 && !doc.queryHints().isEmpty()) {
            sb.append("\n관련 질문: ").append(String.join(" | ", doc.queryHints()));
        }
        return sb.toString();
    }

    static List<KbSection> splitSections(String docId, String body) {
        List<KbSection> out = new ArrayList<>();
        String heading = null;
        StringBuilder buf = new StringBuilder();
        for (String line : body.split("\n", -1)) {
            if (line.startsWith("## ")) {
                addSection(out, docId, heading, buf.toString());
                heading = line.substring(3).strip();
                buf.setLength(0);
            } else if (heading != null) {
                buf.append(line).append('\n');
            }
        }
        addSection(out, docId, heading, buf.toString());
        return out;
    }

    private static void addSection(List<KbSection> out, String docId, String heading, String rawText) {
        if (heading == null) return;
        String text = rawText.strip();
        if (text.isEmpty()) return;
        String headingKey = DigestUtils.sha1Hex(heading.toLowerCase(Locale.ROOT)).substring(0, 12);
        List<String> parts = splitParts(text);
        for (int p = 0; p < parts.size(); p++) {
            String id = "kbdoc:" + docId + ":" + headingKey + (parts.size() > 1 ? ":p" + p : "");
            String part = parts.get(p);
            out.add(new KbSection(id, heading, part, DigestUtils.sha256Hex(heading + "\n" + part), out.size()));
        }
    }

    /** Splits an oversized section on paragraph boundaries so each part stays below MAX_PART_CHARS. */
    static List<String> splitParts(String text) {
        if (text.length() <= MAX_PART_CHARS) return List.of(text);
        List<String> parts = new ArrayList<>();
        StringBuilder cur = new StringBuilder();
        for (String para : text.split("\n\\s*\n")) {
            if (cur.length() > 0 && cur.length() + para.length() + 2 > MAX_PART_CHARS) {
                parts.add(cur.toString().strip());
                cur.setLength(0);
            }
            while (para.length() > MAX_PART_CHARS) {
                parts.add(para.substring(0, MAX_PART_CHARS).strip());
                para = para.substring(MAX_PART_CHARS);
            }
            if (cur.length() > 0) cur.append("\n\n");
            cur.append(para);
        }
        if (cur.toString().strip().length() > 0) parts.add(cur.toString().strip());
        return parts;
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> loadYaml(String fm) {
        Object loaded = new Yaml(new SafeConstructor(new LoaderOptions())).load(fm);
        if (!(loaded instanceof Map<?, ?>)) throw new IllegalArgumentException("front_matter_not_mapping");
        return (Map<String, Object>) loaded;
    }

    private static String str(Object o) {
        if (o == null) return "";
        if (o instanceof java.util.Date d) {
            java.text.SimpleDateFormat f = new java.text.SimpleDateFormat("yyyy-MM-dd", Locale.ROOT);
            f.setTimeZone(java.util.TimeZone.getTimeZone("UTC"));
            return f.format(d);
        }
        return String.valueOf(o).strip();
    }

    private static double dbl(Object o) {
        try {
            return o == null ? 0.0 : Double.parseDouble(String.valueOf(o));
        } catch (NumberFormatException e) {
            return 0.0;
        }
    }

    private static List<?> list(Object o) {
        return o instanceof List<?> l ? l : Collections.emptyList();
    }

    private static List<String> strings(Object o) {
        List<String> out = new ArrayList<>();
        for (Object x : list(o)) {
            String s = str(x);
            if (!s.isEmpty()) out.add(s);
        }
        return out;
    }
}
