package com.example.lms.assist;

import java.util.*;
import java.util.regex.Pattern;

/**
 * Deterministic knowledge-graph context extracted from authorized prepared materials
 * (Even AI Conversate "Prep Notes" model). Entities are terms/amounts/dates found in
 * the same authorized text; relations are same-sentence co-occurrence edges labelled
 * with a relation keyword. Supports bounded multi-hop traversal for GraphRAG cues.
 * Read-only: no index writes, no history writes, no provider calls.
 */
public final class ConversateGraphContext {
    public enum EntityKind { TERM, AMOUNT, DATE }

    public record Entity(String name, EntityKind kind, String sourceId) {}

    /** One labelled edge: subject -predicate-> object inside a single authorized sentence. */
    public record Relation(String subject, String predicate, String object, String sourceId, String sentence) {}

    /** A hop chain through the graph; describe() is the lens-facing <=120 code point form. */
    public record Path(List<Relation> hops) {
        public Path { hops = hops == null ? List.of() : List.copyOf(hops); }
        public int hopCount() { return hops.size(); }
        public List<String> sourceIds() {
            var ids = new ArrayList<String>();
            for (var r : hops) if (!ids.contains(r.sourceId()) && ids.size() < 4) ids.add(r.sourceId());
            return List.copyOf(ids);
        }
        public String describe() {
            if (hops.isEmpty()) return "";
            var b = new StringBuilder(hops.get(0).subject());
            for (var r : hops) b.append(" -").append(r.predicate()).append("-> ").append(r.object());
            var text = b.toString();
            if (text.codePointCount(0, text.length()) <= 120) return text;
            // keep endpoints; compress the middle when the chain overflows the lens page budget
            var first = hops.get(0).subject();
            var last = hops.get(hops.size() - 1).object();
            text = first + " -" + hops.get(0).predicate() + "-> … -" + hops.get(hops.size() - 1).predicate() + "-> " + last;
            if (text.codePointCount(0, text.length()) <= 120) return text;
            int end = text.offsetByCodePoints(0, 119);
            return text.substring(0, end) + "…";
        }
    }

    private record Edge(String to, Relation relation) {}

    private static final Pattern AMOUNT = Pattern.compile("[0-9]+(?:[.,][0-9]+)*\\s*(?:만원|억원|원|달러|USD|개월|년|일|시간|%|개)");
    private static final Pattern DATE = Pattern.compile("[0-9]{4}[.-][0-9]{1,2}[.-][0-9]{1,2}|[0-9]{1,2}월\\s*[0-9]{1,2}일");
    private static final Pattern SUFFIX = Pattern.compile("(에서는|에서|으로|부터|까지|은|는|을|를|이|가|의|에|와|과|도|만|로)$");
    private static final Set<String> STOP = Set.of(
            "얼마", "언제", "어디", "무엇", "왜", "어떻게", "몇", "인가요", "되나요", "하나요", "있나요",
            "관계", "궁금해", "궁금합니다", "알려줘", "알려주세요", "대해", "대해서", "이다", "있다", "없다", "한다");
    private static final int MAX_SENTENCES = 256, MAX_ENTITIES = 512, MAX_PER_SENTENCE = 8, MAX_PATHS = 8, MAX_FRONTIER = 64;

    /** Ordered relation keywords; first match in the sentence labels every edge of that sentence. */
    private static final List<String[]> PREDICATES = List.of(
            new String[]{"승인", "승인"}, new String[]{"소속|상무|대표|팀장|부장|이사", "소속"},
            new String[]{"계약|체결", "계약"}, new String[]{"의존", "의존"}, new String[]{"담당", "담당"},
            new String[]{"지급|납부|지불", "지급"}, new String[]{"보증", "보증"}, new String[]{"포함", "포함"},
            new String[]{"제외", "제외"}, new String[]{"위약", "위약"}, new String[]{"납기|마감|기한", "기한"},
            new String[]{"협상", "협상"});

    private final Map<String, Entity> entities;
    private final Map<String, List<Edge>> adjacency;

    private ConversateGraphContext(Map<String, Entity> entities, Map<String, List<Edge>> adjacency) {
        this.entities = entities; this.adjacency = adjacency;
    }

    public int entityCount() { return entities.size(); }

    /** Builds the graph from already-authorized prepared materials only. Never reads live utterances. */
    public static ConversateGraphContext from(List<PreparedMaterialReader.Material> materials) {
        var entities = new LinkedHashMap<String, Entity>();
        var adjacency = new LinkedHashMap<String, List<Edge>>();
        if (materials == null) return new ConversateGraphContext(entities, adjacency);
        for (var material : materials) {
            if (material == null || material.text() == null) continue;
            int count = 0;
            for (String part : material.text().split("(?<=[.!?。])\\s+|\\R")) {
                if (count++ >= MAX_SENTENCES) break;
                String sentence = part.strip();
                if (sentence.isBlank()) continue;
                var names = entitiesIn(sentence);
                for (String name : names) {
                    EntityKind kind = AMOUNT.matcher(name).matches() ? EntityKind.AMOUNT
                            : DATE.matcher(name).matches() ? EntityKind.DATE : EntityKind.TERM;
                    entities.putIfAbsent(name, new Entity(name, kind, material.sourceId()));
                    if (entities.size() >= MAX_ENTITIES) break;
                }
                if (names.size() >= 2) {
                    String predicate = predicateOf(sentence);
                    for (int i = 0; i < names.size(); i++) for (int j = i + 1; j < names.size(); j++) {
                        String a = names.get(i), b = names.get(j);
                        adjacency.computeIfAbsent(a, k -> new ArrayList<>()).add(new Edge(b, new Relation(a, predicate, b, material.sourceId(), sentence)));
                        adjacency.computeIfAbsent(b, k -> new ArrayList<>()).add(new Edge(a, new Relation(b, predicate, a, material.sourceId(), sentence)));
                    }
                }
            }
        }
        return new ConversateGraphContext(entities, adjacency);
    }

    /**
     * Bounded multi-hop traversal. Seeds = graph entities surfaced by the live question;
     * returns up to MAX_PATHS paths of length 1..maxHops, preferring deeper hops and
     * paths terminating on AMOUNT/DATE facts. Deterministic order: hops desc, describe asc.
     */
    public List<Path> paths(String question, int maxHops) {
        if (question == null || maxHops < 1) return List.of();
        int depth = Math.min(maxHops, 3);
        var seeds = seeds(question);
        if (seeds.isEmpty()) return List.of();
        var found = new ArrayList<Path>();
        var seen = new HashSet<String>();
        record State(String node, List<Relation> hops) {}
        var frontier = new ArrayDeque<State>();
        for (String seed : seeds) frontier.add(new State(seed, List.of()));
        int expansions = 0;
        while (!frontier.isEmpty() && expansions++ < MAX_FRONTIER && found.size() < MAX_PATHS * 4) {
            var state = frontier.poll();
            var hops = state.hops();
            if (hops.size() >= 1) {
                String last = hops.get(hops.size() - 1).object();
                var kind = entities.containsKey(last) ? entities.get(last).kind() : EntityKind.TERM;
                if (hops.size() >= 2 || kind != EntityKind.TERM) {
                    var path = new Path(hops);
                    if (seen.add(path.describe())) found.add(path);
                }
            }
            if (hops.size() >= depth) continue;
            var onPath = new HashSet<String>();
            onPath.add(state.node());
            for (var r : hops) { onPath.add(r.subject()); onPath.add(r.object()); }
            for (var edge : adjacency.getOrDefault(state.node(), List.of())) {
                if (onPath.contains(edge.to())) continue; // simple paths only
                var next = new ArrayList<Relation>(hops);
                next.add(edge.relation());
                frontier.add(new State(edge.to(), next));
            }
        }
        found.sort(Comparator.comparingInt(Path::hopCount).reversed().thenComparing(Path::describe));
        return found.size() > MAX_PATHS ? List.copyOf(found.subList(0, MAX_PATHS)) : List.copyOf(found);
    }

    /** Question tokens that name (or are contained in) a known entity become traversal seeds. */
    private Set<String> seeds(String question) {
        var tokens = new HashSet<String>();
        for (String raw : question.toLowerCase(Locale.ROOT).replaceAll("[^\\p{L}\\p{N}]+", " ").strip().split("\\s+")) {
            String t = stripSuffix(raw);
            if (t.length() >= 2) tokens.add(t);
        }
        var seeds = new LinkedHashSet<String>();
        for (String name : entities.keySet())
            for (String t : tokens)
                if (name.equals(t) || (name.length() >= 3 && name.contains(t)) || (t.length() >= 3 && t.contains(name))) { seeds.add(name); break; }
        return seeds;
    }

    private static List<String> entitiesIn(String sentence) {
        var names = new ArrayList<String>();
        var amounts = AMOUNT.matcher(sentence);
        while (amounts.find() && names.size() < MAX_PER_SENTENCE) names.add(amounts.group().replace(" ", ""));
        var dates = DATE.matcher(sentence);
        while (dates.find() && names.size() < MAX_PER_SENTENCE) if (!names.contains(dates.group())) names.add(dates.group());
        for (String raw : sentence.toLowerCase(Locale.ROOT).replaceAll("[^\\p{L}\\p{N}]+", " ").strip().split("\\s+")) {
            if (names.size() >= MAX_PER_SENTENCE) break;
            String t = stripSuffix(raw);
            if (t.length() < 2 || t.length() > 12 || STOP.contains(t) || names.contains(t)) continue;
            names.add(t);
        }
        return names;
    }

    private static String predicateOf(String sentence) {
        for (var p : PREDICATES) if (sentence.matches(".*(?:" + p[0] + ").*")) return p[1];
        return "연관";
    }

    private static String stripSuffix(String token) {
        return token.length() > 2 ? SUFFIX.matcher(token).replaceFirst("") : token;
    }
}
