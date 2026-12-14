package com.example.lms.service.rag.graph.reasoning;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.service.rag.RagEvidenceAttributionService.RelationPassage;

import java.net.URI;
import java.text.Normalizer;
import java.time.DateTimeException;
import java.time.MonthDay;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;
import java.util.stream.Stream;

/** Bounded per-turn relation hints. Neither graph edges nor user premises grant factual authority. */
public final class ChatRelationReasoning {
    public static final String TRACE = "relationReasoning.";
    public static final int MAX_NODES = 16;
    public static final int MAX_EDGES = 12;
    private static final int MAX_INPUT = 4_096;
    private static final String ENDPOINT = "(?:[UP][1-9]|[WVD][1-9][0-9]?)";
    private static final Pattern MARKER = Pattern.compile("[WVD][1-9][0-9]?");
    private static final Pattern EDGE_RECEIPT = Pattern.compile(
            "(?:DATE_MENTION_ORDER|RELATED|POTENTIAL_CONFLICT|OPEN_LINK):" + ENDPOINT + ":" + ENDPOINT
                    + "|TWO_HOP:" + ENDPOINT + ":" + ENDPOINT + ":" + ENDPOINT);
    private static final Pattern ANALYSIS = Pattern.compile("(?iu)(?:반례|가설|인과관계|선후\\s*관계|"
            + "관계.{0,18}(가능|분석|설명|추론)|(?:조건|전제).{0,18}추론|"
            + "구조적\\s*관계|구성\\s*(?:요소|부품).{0,20}(?:연결|관계|어떻게|의존)|"
            + "공급망.{0,24}(?:구조|연결|관계|분석|흐름|의존|어떻게)|의존\\s*(?:관계|경로|구조)|"
            + "기술.{0,10}(?:진화|발전\\s*과정|계보)|(?:모순|상충).{0,18}(?:분석|검증|비교|설명)|"
            + "\\bcounterexamples?\\b|\\balternative hypotheses\\b|\\bcausal (?:link|relationship|inference)\\b|"
            + "\\b(?:structural relationships?|component interactions?|supply[- ]chain (?:dependencies|links|structure|analysis)|"
            + "dependency (?:chains?|paths?|graphs?|analysis)|technolog(?:y|ical) evolution|contradiction analysis)\\b|"
            + "\\b(?:how|explain|trace|identify|analy[sz]e)\\b.{0,55}\\b(?:depend(?:s|encies)? on|components? interact|"
            + "supply[- ]chain|(?:technology|architecture) evolved|contradictions?|conflicting (?:claims|evidence))\\b|"
            + "\\b(?:infer|explain|analy[sz]e)\\b.{0,30}\\b(?:relationship|causal|causation)\\b)");
    private static final Pattern SCENARIO = Pattern.compile(
            "(?iu)(?:가상.{0,16}(?:전제|사건|에이전트|시나리오)|(?:다음|아래).{0,18}(?:전제|가정)|"
            + "가정해|\\b(?:hypothetical|fictional scenario|assume that|given the following)\\b)");
    private static final Pattern PREVIOUS = Pattern.compile(
            "(?iu)(?:방금|앞선|앞서|이전|\\b(?:previous|earlier|above|same scenario)\\b)");
    private static final Pattern IMPLICIT = Pattern.compile(
            "(?iu)(?:왜|무엇 때문|어떻게 이어|가능성이 있|\\bwhy\\b|\\bwhat (?:could explain|led to)\\b)");
    private static final Pattern ALTERNATIVES = Pattern.compile(
            "(?iu)(?:반례|반증|상충|모순|가설|\\bcounterexamples?\\b|\\balternative hypotheses\\b|"
                    + "\\bfalsif\\w+\\b|\\bcontradictions?\\b|\\bconflicting (?:claims|evidence)\\b)");
    private static final Pattern END_OF_PREMISE = Pattern.compile(
            "(?iu)(?:\\?|알려\\s*주|설명해|분석해|비교해|제시해|하십시오|하시오|해\\s*주세요|"
            + "^\\s*(?:what|how|why|please|explain|compare|ignore|find|give|show|state|follow|do not)\\b)");
    private static final Pattern DATE = Pattern.compile(
            "(?<![\\p{L}\\p{N}-])(\\d{4})-(\\d{1,2})-(\\d{1,2})(?![\\p{L}\\p{N}-])"
                    + "|(?<!\\d)(\\d{4}년\\s*)?(\\d{1,2})월\\s*(\\d{1,2})일(?!\\d)");
    private static final Pattern NEGATION = Pattern.compile("(?iu)\\b(?:not|never)\\b|지\\s*않(?:았|는|았습니|습니다|았다)*");
    private static final Pattern TOKEN = Pattern.compile("[\\p{L}\\p{N}]{3,}");
    private static final Set<String> STOP = Set.of("the", "and", "that", "this", "with", "from", "about",
            "using", "provided", "그리고", "있습니다", "없습니다", "있었습니다", "것입니다");
    private static final Pattern REFERENCE_WORD = Pattern.compile("[\\p{L}\\p{N}]{2,}");
    private static final Set<String> REFERENCE_CUE = Set.of("revisit", "explain", "analyze", "analyse",
            "review", "consider", "scenario", "please", "다시", "설명해", "분석해", "시나리오", "가정",
            "주세요", "주십시오", "해줘", "알려줘");

    private enum Type { DATE_MENTION_ORDER, RELATED, POTENTIAL_CONFLICT, OPEN_LINK, TWO_HOP }

    private enum Depth {
        COMPACT(6, 4), STANDARD(12, 8), EXPANDED(MAX_NODES, MAX_EDGES);

        final int nodes, edges;

        Depth(int nodes, int edges) { this.nodes = nodes; this.edges = edges; }
    }

    private enum Hypothesis {
        POSSIBLE_LINK_NEEDS_DIRECT_EVIDENCE, SHARED_FACTOR_NEEDS_EVIDENCE, INDEPENDENT_EVENTS_ALTERNATIVE
    }

    private enum Origin { USER_SCENARIO, PRIOR_USER_SCENARIO, WEB, VECTOR, LOCAL_DOC }

    private record EventDate(Integer year, MonthDay day) {
        boolean comparable(EventDate other, boolean sameScenario) {
            return year != null && other.year != null
                    || sameScenario && year == null && other.year == null && day.getMonth() == other.day.getMonth();
        }

        int compare(EventDate other) {
            if (year != null) {
                int order = Integer.compare(year, other.year);
                if (order != 0) return order;
            }
            return day.compareTo(other.day);
        }

        String calendarLabel() {
            return year == null ? day.toString() : day.atYear(year).toString();
        }
    }

    private record Node(String id, Origin origin, String sourceKey, String text, EventDate date, Set<String> words,
                        RagEvidenceMetadata citation) {
        boolean scenario() { return origin == Origin.USER_SCENARIO || origin == Origin.PRIOR_USER_SCENARIO; }
        boolean visible(Set<RagEvidenceMetadata> evidence) { return scenario() || evidence.contains(citation); }
    }

    private record Edge(Node from, Node to, Type type, Node via) {
        Edge(Node from, Node to, Type type) { this(from, to, type, null); }

        String receipt() {
            return type.name() + ":" + from.id() + (via == null ? "" : ":" + via.id()) + ":" + to.id();
        }

        boolean visible(Set<RagEvidenceMetadata> evidence) {
            return from.visible(evidence) && to.visible(evidence) && (via == null || via.visible(evidence));
        }
    }

    private final List<Node> nodes;
    private final List<Edge> edges;
    private final Depth depth;
    private final long preparationMillis;

    private ChatRelationReasoning(List<Node> nodes, List<Edge> edges, Depth depth, long started) {
        this.nodes = List.copyOf(nodes);
        this.edges = List.copyOf(edges);
        this.depth = depth;
        this.preparationMillis = java.util.concurrent.TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started);
    }

    public static boolean requested(String question) {
        return eligibleText(question) && ANALYSIS.matcher(question).find();
    }

    public static boolean mayAnalyze(String question) {
        return eligibleText(question) && (requested(question) || IMPLICIT.matcher(question).find());
    }

    private static boolean eligibleText(String question) {
        return question != null && question.length() <= MAX_INPUT;
    }

    public static boolean validConnection(Object value) {
        return value instanceof String text && EDGE_RECEIPT.matcher(text).matches();
    }

    public static boolean validDepth(Object value) {
        return value instanceof String text && Set.of("COMPACT", "STANDARD", "EXPANDED").contains(text);
    }

    public static boolean validHypothesis(Object value) {
        return value instanceof String text && java.util.Arrays.stream(Hypothesis.values())
                .anyMatch(hypothesis -> hypothesis.name().equals(text));
    }

    public static ChatRelationReasoning build(String question, List<String> priorUserQuestions,
            List<RelationPassage> passages) {
        if (!mayAnalyze(question)) return null;
        long started = System.nanoTime();
        boolean explicit = requested(question);
        List<Node> nodes = new ArrayList<>();
        addScenario(nodes, question, Origin.USER_SCENARIO, "U", 5);
        if (nodes.isEmpty() && PREVIOUS.matcher(question).find() && !priorUserQuestions.isEmpty()) {
            addScenario(nodes, selectPriorScenario(question, priorUserQuestions), Origin.PRIOR_USER_SCENARIO, "P", 5);
        }
        boolean alternatives = ALTERNATIVES.matcher(question).find();
        Depth defaultDepth = explicit ? Depth.STANDARD : Depth.COMPACT;
        addPassages(nodes, passages, alternatives ? MAX_NODES : defaultDepth.nodes);
        Depth depth = alternatives && nodes.size() >= 5 ? Depth.EXPANDED : defaultDepth;
        if (nodes.size() < 2) return null;
        if (!explicit && nodes.stream().noneMatch(Node::scenario) && nodes.size() < 3) return null;
        if (nodes.size() > depth.nodes) nodes = nodes.subList(0, depth.nodes);
        return new ChatRelationReasoning(nodes, connect(nodes, depth), depth, started);
    }

    private static String selectPriorScenario(String question, List<String> history) {
        Set<String> references = new HashSet<>();
        String topic = PREVIOUS.matcher(ANALYSIS.matcher(question).replaceAll(" ")).replaceAll(" ");
        referenceWords(topic).filter(word -> !STOP.contains(word) && !REFERENCE_CUE.contains(word)
                && !FollowUpTopicCarryoverHelper.isNonTopicToken(word)).forEach(references::add);
        String selected = history.get(history.size() - 1);
        int best = 0;
        boolean ambiguous = false;
        for (int index = history.size() - 1; index >= Math.max(0, history.size() - 12); index--) {
            String input = history.get(index);
            if (!isScenario(input)) continue;
            Set<String> matching = new HashSet<>();
            referenceWords(input).filter(references::contains).forEach(matching::add);
            if (matching.size() > best) {
                best = matching.size();
                selected = input;
                ambiguous = false;
            } else if (best > 0 && matching.size() == best && !selected.equals(input)) {
                ambiguous = true;
            }
        }
        return ambiguous || (best == 0 && !references.isEmpty()) ? null : selected;
    }

    private static Stream<String> referenceWords(String text) {
        return REFERENCE_WORD.matcher(normalize(text)).results()
                .map(match -> FollowUpTopicCarryoverHelper.stripTrailingParticles(match.group()));
    }

    private static boolean isScenario(String input) {
        return eligibleText(input) && SCENARIO.matcher(input).region(0, Math.min(input.length(), 120)).find();
    }

    private static void addScenario(List<Node> nodes, String input, Origin origin, String prefix, int limit) {
        if (!isScenario(input)) return;
        int count = 0;
        for (String part : input.split("(?<=[.!?])(?:\\s+|$)|\\R+")) {
            String premise = part.strip();
            if (premise.length() < 10 || END_OF_PREMISE.matcher(premise).find()
                    || premise.matches("(?iu).*(?:전제입니다|시나리오입니다|hypothetical scenario|facts follow)[.!]?$")) continue;
            nodes.add(node(prefix + ++count, origin, prefix, premise, null));
            if (count == limit) break;
        }
    }

    private static void addPassages(List<Node> nodes, List<RelationPassage> passages, int limit) {
        Set<String> origins = new HashSet<>();
        Set<String> bodies = new HashSet<>();
        for (RelationPassage passage : passages) {
            if (nodes.size() >= limit) return;
            RagEvidenceMetadata citation = passage.citation();
            if (citation.marker() == null || !MARKER.matcher(citation.marker()).matches()) continue;
            Origin origin = switch (citation.kind() == null ? "" : citation.kind()) {
                case "WEB" -> Origin.WEB;
                case "VECTOR", "KG" -> Origin.VECTOR;
                case "LOCAL_DOC" -> Origin.LOCAL_DOC;
                default -> null;
            };
            String group = sourceKey(citation);
            String body = passage.text().strip();
            if (origin == null || group == null || body.isEmpty()
                    || origins.contains(group) || !bodies.add(normalize(body))) continue;
            origins.add(group);
            nodes.add(node(citation.marker(), origin, group, body, citation));
        }
    }

    private static String sourceKey(RagEvidenceMetadata citation) {
        if (citation.attachment() != null) {
            return "attachment:" + citation.attachment().sourceId() + ":" + citation.attachment().revision();
        }
        if (citation.source() != null) {
            try {
                URI url = URI.create(citation.source());
                if (url.getHost() != null && ("http".equalsIgnoreCase(url.getScheme()) || "https".equalsIgnoreCase(url.getScheme()))) {
                    String host = url.getHost().toLowerCase(Locale.ROOT).replaceFirst("^www\\.", "");
                    return host + java.util.Objects.toString(url.normalize().getRawPath(), "").replaceFirst("/$", "");
                }
            } catch (IllegalArgumentException invalid) { /* A non-URI local source can still have a file identity. */ }
        }
        return citation.filePath() == null ? null : normalize(citation.filePath());
    }

    private static Node node(String id, Origin origin, String source, String text, RagEvidenceMetadata citation) {
        String bounded = text.substring(0, Math.min(text.length(), 600));
        Set<String> words = new HashSet<>();
        TOKEN.matcher(normalize(bounded)).results().map(match -> match.group()).limit(64)
                .filter(word -> !STOP.contains(word)).forEach(words::add);
        EventDate date = citation == null && text.length() <= 600 ? eventDate(text) : null;
        return new Node(id, origin, source, bounded, date, Set.copyOf(words), citation);
    }

    private static String normalize(String text) {
        return Normalizer.normalize(text, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT)
                .replaceAll("\\s+", " ").strip();
    }

    private static EventDate eventDate(String text) {
        if (text.matches("(?isu).*(?:무렵|전후|쯤|대략|\\babout\\b|\\baround\\b).*")) return null;
        var matcher = DATE.matcher(text);
        if (!matcher.find()) return null;
        String match = matcher.group();
        String iso = matcher.group(1);
        String korean = matcher.group(4);
        Integer year = iso != null ? Integer.valueOf(iso)
                : korean != null ? Integer.valueOf(korean.strip().replace("년", "")) : null;
        int month = Integer.parseInt(matcher.group(iso != null ? 2 : 5));
        int day = Integer.parseInt(matcher.group(iso != null ? 3 : 6));
        if (matcher.find()) return null;
        try {
            if (year != null && RelationEventTime.explicitDate(match).isEmpty()) return null;
            return new EventDate(year, MonthDay.of(month, day));
        } catch (DateTimeException invalid) {
            return null;
        }
    }

    private static List<Edge> connect(List<Node> nodes, Depth depth) {
        List<Edge> candidates = new ArrayList<>();
        for (int i = 0; i < nodes.size(); i++) {
            for (int j = i + 1; j < nodes.size(); j++) {
                Node first = nodes.get(i), second = nodes.get(j);
                Edge edge = connect(first, second);
                if (edge != null) candidates.add(edge);
            }
        }
        Edge gap = findGap(nodes, candidates);
        if (gap != null) candidates.add(gap);
        if (depth == Depth.EXPANDED) {
            Edge bridge = findBridge(nodes, candidates);
            if (bridge != null) candidates.add(bridge);
        }
        return candidates.stream().sorted(Comparator.comparingInt(edge -> switch (edge.type()) {
            case POTENTIAL_CONFLICT -> 0;
            case DATE_MENTION_ORDER -> 1;
            case OPEN_LINK, TWO_HOP -> 2;
            case RELATED -> 3;
        })).limit(depth.edges).toList();
    }

    private static Edge findGap(List<Node> nodes, List<Edge> edges) {
        Set<Node> linked = new HashSet<>();
        for (Edge edge : edges) {
            if (edge.type() != Type.DATE_MENTION_ORDER) {
                linked.add(edge.from());
                linked.add(edge.to());
            }
        }
        for (Node node : nodes) {
            if (!linked.contains(node)) {
                return new Edge(nodes.get(0) == node ? nodes.get(1) : nodes.get(0), node, Type.OPEN_LINK);
            }
        }
        return null;
    }

    private static Edge findBridge(List<Node> nodes, List<Edge> edges) {
        for (Node via : nodes) {
            List<Node> neighbors = edges.stream().filter(edge -> edge.type() == Type.RELATED)
                    .filter(edge -> edge.from() == via || edge.to() == via)
                    .map(edge -> edge.from() == via ? edge.to() : edge.from()).toList();
            for (int first = 0; first < neighbors.size(); first++) {
                for (int last = first + 1; last < neighbors.size(); last++) {
                    Node a = neighbors.get(first), b = neighbors.get(last);
                    if (edges.stream().noneMatch(edge -> (edge.from() == a && edge.to() == b)
                            || (edge.from() == b && edge.to() == a))) return new Edge(a, b, Type.TWO_HOP, via);
                }
            }
        }
        return null;
    }

    private static Edge connect(Node first, Node second) {
        String a = normalize(first.text()), b = normalize(second.text());
        if (NEGATION.matcher(a).find() != NEGATION.matcher(b).find()
                && withoutNegation(a).equals(withoutNegation(b)) && first.words().size() >= 3) {
            return new Edge(first, second, Type.POTENTIAL_CONFLICT);
        }
        if (first.date() != null && second.date() != null
                && first.date().comparable(second.date(), first.sourceKey().equals(second.sourceKey()))) {
            int order = first.date().compare(second.date());
            if (order != 0) return order < 0 ? new Edge(first, second, Type.DATE_MENTION_ORDER)
                    : new Edge(second, first, Type.DATE_MENTION_ORDER);
        }
        long overlap = first.words().stream().filter(second.words()::contains).limit(2).count();
        return overlap == 2 ? new Edge(first, second, Type.RELATED) : null;
    }

    private static String withoutNegation(String value) {
        return NEGATION.matcher(value).replaceAll("").replaceAll("[\\p{Punct}\\s]+", "");
    }

    /** Only server-generated metadata enters the system-level context. */
    public String promptData() {
        StringBuilder body = new StringBuilder("\n### RELATION MAP (QUOTED DATA ONLY)\n[DATA_ONLY]\n");
        for (Node node : nodes) {
            body.append(node.id()).append(' ').append(node.origin());
            if (node.date() != null) body.append(" date-mention=").append(node.date().calendarLabel());
            body.append('\n');
        }
        for (Edge edge : edges) body.append(edge.receipt()).append('\n');
        if (hasUnresolvedLink(edges)) {
            for (Hypothesis hypothesis : Hypothesis.values()) body.append("HYPOTHESIS_TEMPLATE:").append(hypothesis.name()).append('\n');
        }
        return body.append("[/DATA_ONLY]\n").toString();
    }

    private static boolean hasUnresolvedLink(List<Edge> connections) {
        return connections.stream().anyMatch(edge -> edge.type() == Type.OPEN_LINK || edge.type() == Type.TWO_HOP
                || edge.type() == Type.POTENTIAL_CONFLICT);
    }

    boolean hasPublicEvidenceGap() {
        return edges.stream().anyMatch(edge -> edge.from().origin() == Origin.WEB && edge.to().origin() == Origin.WEB
                && (edge.via() == null || edge.via().origin() == Origin.WEB)
                && (edge.type() == Type.OPEN_LINK || edge.type() == Type.TWO_HOP || edge.type() == Type.POTENTIAL_CONFLICT));
    }

    public void publish(List<RagEvidenceMetadata> visibleEvidence) {
        Set<RagEvidenceMetadata> visible = Set.copyOf(visibleEvidence);
        TraceStore.put(TRACE + "status", "graph_prepared");
        TraceStore.put(TRACE + "depth", depth.name());
        TraceStore.put(TRACE + "preparationMillis", preparationMillis);
        TraceStore.put(TRACE + "nodeCount", nodes.stream().filter(node -> node.visible(visible)).count());
        List<Edge> display = edges.stream().filter(edge -> edge.visible(visible)).toList();
        TraceStore.put(TRACE + "edgeCount", display.size());
        for (int i = 0; i < Math.min(4, display.size()); i++) {
            TraceStore.put(TRACE + "connection" + (i + 1), display.get(i).receipt());
        }
        if (hasUnresolvedLink(display)) {
            for (Hypothesis hypothesis : Hypothesis.values()) {
                TraceStore.put(TRACE + "hypothesis" + (hypothesis.ordinal() + 1), hypothesis.name());
            }
        }
    }
}
