package com.example.lms.probe.needle;

import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.Collections;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.params.provider.Arguments.arguments;

class NeedleProbeBoundaryTest {

    @ParameterizedTest(name = "{0}")
    @MethodSource("boundaryCases")
    void evaluatesEachDefaultBoundary(String description, int docCount, double authority, double duplicateRatio,
                                      double coverage, boolean expectedWeak) {
        var engine = new NeedleProbeEngine(new NeedleProbeProperties(), null, null);
        var document = Content.from(TextSegment.from("Synthetic pass-one evidence"));
        var documents = Collections.nCopies(docCount, document);
        // Supply individual scoring outputs so the other three signals stay comfortably in range.
        var quality = new NeedleProbeEngine.Quality(authority, duplicateRatio, coverage, docCount, docCount, docCount);

        Boolean weak = ReflectionTestUtils.invokeMethod(engine, "isEvidenceWeak", quality, documents);

        assertEquals(expectedWeak, weak, description);
    }

    private static Stream<Arguments> boundaryCases() {
        return Stream.of(
                arguments("documents below minimum", 1, 0.85, 0.25, 0.80, true),
                arguments("documents at minimum", 2, 0.85, 0.25, 0.80, false),
                arguments("documents above minimum", 3, 0.85, 0.25, 0.80, false),
                arguments("authority below minimum", 3, Math.nextDown(0.72), 0.25, 0.80, true),
                arguments("authority at minimum", 3, 0.72, 0.25, 0.80, false),
                arguments("authority above minimum", 3, Math.nextUp(0.72), 0.25, 0.80, false),
                arguments("duplicates below maximum", 3, 0.85, Math.nextDown(0.60), 0.80, false),
                arguments("duplicates at maximum", 3, 0.85, 0.60, 0.80, false),
                arguments("duplicates above maximum", 3, 0.85, Math.nextUp(0.60), 0.80, true),
                arguments("coverage below minimum", 3, 0.85, 0.25, Math.nextDown(0.32), true),
                arguments("coverage at minimum", 3, 0.85, 0.25, 0.32, false),
                arguments("coverage above minimum", 3, 0.85, 0.25, Math.nextUp(0.32), false)
        );
    }
}
