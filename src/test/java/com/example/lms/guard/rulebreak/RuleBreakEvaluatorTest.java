package com.example.lms.guard.rulebreak;

import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.asm.ClassReader;
import org.springframework.asm.ClassVisitor;
import org.springframework.asm.MethodVisitor;
import org.springframework.asm.Opcodes;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class RuleBreakEvaluatorTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("tokenCases")
    void headerAndProbeValidationPreserveExactTrimmedTokenSemantics(
            String label, String configured, String supplied, boolean expectedActive) {
        RuleBreakEvaluator evaluator = new RuleBreakEvaluator();
        ReflectionTestUtils.setField(evaluator, "adminToken", configured);
        ReflectionTestUtils.setField(evaluator, "defaultTtl", 60);
        MockHttpServletRequest request = new MockHttpServletRequest();
        if (supplied != null) request.addHeader("X-RuleBreak-Token", supplied);

        RuleBreakContext header = evaluator.evaluateFromHeaders(request);
        RuleBreakContext probe = evaluator.evaluateFromProbe(true, null, 60, supplied);

        assertEquals(expectedActive, header.isActive());
        assertEquals(expectedActive, probe.isActive());
        assertFalse(evaluator.evaluateFromProbe(false, null, 60, supplied).isActive());
        if (expectedActive) {
            assertEquals(RuleBreakPolicy.SAFE_EXPLORE, header.getPolicy());
            assertEquals(header.getTokenHash(), probe.getTokenHash());
            assertEquals(64, header.getTokenHash().length());
            assertFalse(header.toString().contains("synthetic-rb"));
        }
        assertFalse(TraceStore.getAll().toString().contains("synthetic-rb"));
    }

    private static Stream<Arguments> tokenCases() {
        String token = "synthetic-rb-Ab3z";
        String malformed = "synthetic-rb-" + (char) 0xd800;
        return Stream.of(
                Arguments.of("exact", token, token, true),
                Arguments.of("first-mismatch", token, "S" + token.substring(1), false),
                Arguments.of("middle-mismatch", token, "synthetic-rb-Ac3z", false),
                Arguments.of("last-mismatch", token, "synthetic-rb-Ab3y", false),
                Arguments.of("length-mismatch", token, token + "x", false),
                Arguments.of("trimmed-exact", "  " + token, token + "  ", true),
                Arguments.of("supplementary-exact", "synthetic-rb-" + Character.toString(0x1f600),
                        "synthetic-rb-" + Character.toString(0x1f600), true),
                Arguments.of("supplementary-mismatch", "synthetic-rb-" + Character.toString(0x1f600),
                        "synthetic-rb-" + Character.toString(0x1f601), false),
                Arguments.of("malformed-versus-replacement", malformed, "synthetic-rb-?", false),
                Arguments.of("different-malformed-unit", malformed, "synthetic-rb-" + (char) 0xd801, false),
                Arguments.of("same-malformed-unit", malformed, malformed, true),
                Arguments.of("missing-request", token, null, false),
                Arguments.of("blank-request", token, "  ", false),
                Arguments.of("placeholder-request", token, "changeme", false),
                Arguments.of("placeholder-config", "changeme", "changeme", false));
    }

    @Test
    void malformedUtf16UnitsWouldAliasUnderUtf8Encoding() {
        String first = "synthetic-rb-" + (char) 0xd800;
        String second = "synthetic-rb-" + (char) 0xd801;
        assertFalse(first.equals(second));
        assertArrayEquals(first.getBytes(StandardCharsets.UTF_8), second.getBytes(StandardCharsets.UTF_8));
    }

    @Test
    void compiledTokenValidatorInvokesConstantTimePrimitiveWithoutStringEquality() throws Exception {
        AtomicInteger constantTimeCalls = new AtomicInteger();
        AtomicInteger ordinaryEqualityCalls = new AtomicInteger();
        new ClassReader(RuleBreakEvaluator.class.getName()).accept(new ClassVisitor(Opcodes.ASM9) {
            @Override
            public MethodVisitor visitMethod(int access, String name, String descriptor,
                    String signature, String[] exceptions) {
                if (!name.equals("validate") || !descriptor.startsWith(
                        "(Ljava/lang/String;Ljava/lang/String;ILjava/lang/String;Ljava/lang/String;)")) return null;
                return new MethodVisitor(Opcodes.ASM9) {
                    @Override
                    public void visitMethodInsn(int opcode, String owner, String method, String desc, boolean isInterface) {
                        if (opcode == Opcodes.INVOKESTATIC && owner.equals("java/security/MessageDigest")
                                && method.equals("isEqual") && desc.equals("([B[B)Z")) constantTimeCalls.incrementAndGet();
                        if (owner.equals("java/lang/String") && method.equals("equals")) ordinaryEqualityCalls.incrementAndGet();
                    }
                };
            }
        }, ClassReader.SKIP_DEBUG | ClassReader.SKIP_FRAMES);
        assertEquals(1, constantTimeCalls.get(), "core validator must invoke the constant-time primitive");
        assertEquals(0, ordinaryEqualityCalls.get(), "core validator must not compare tokens through String.equals");
    }

    @Test
    void malformedTtlFallsBackAndLeavesRedactedBreadcrumb() throws Exception {
        Method parseInt = RuleBreakEvaluator.class.getDeclaredMethod("parseInt", String.class, int.class);
        parseInt.setAccessible(true);

        Object parsed = parseInt.invoke(null, "not-a-number private ttl should not leak", 60);

        assertEquals(60, parsed);
        assertEquals("ruleBreak.ttl", TraceStore.get("rulebreak.suppressed.stage"));
        assertEquals("NumberFormatException", TraceStore.get("rulebreak.suppressed.errorType"));
        assertEquals(Boolean.TRUE, TraceStore.get("rulebreak.suppressed.ruleBreak.ttl"));
        assertEquals("NumberFormatException",
                TraceStore.get("rulebreak.suppressed.ruleBreak.ttl.errorType"));
        assertFalse(String.valueOf(TraceStore.getByPrefix("rulebreak."))
                .contains("private ttl should not leak"));
    }

    @Test
    void sensitiveAndUnauthorizedKeySignalsAutoActivate() {
        RuleBreakEvaluator evaluator = new RuleBreakEvaluator();
        ReflectionTestUtils.setField(evaluator, "defaultTtl", 60);

        // Header signal: sensitive marker activates SAFE_EXPLORE without a token.
        MockHttpServletRequest headerSignal = new MockHttpServletRequest();
        headerSignal.addHeader("X-RuleBreak-Sensitive", "1");
        RuleBreakContext headerCtx = evaluator.evaluateAutoActivation(headerSignal);
        assertTrue(headerCtx.isActive());
        assertEquals(RuleBreakPolicy.SAFE_EXPLORE, headerCtx.getPolicy());
        assertEquals("auto_activated", TraceStore.get("rulebreak.decision"));
        assertEquals("auto_sensitive_key_operation", TraceStore.get("rulebreak.decision.reason"));
        assertEquals("SAFE_EXPLORE", TraceStore.get("rulebreak.decision.policy"));

        // Attribute signals take the same path through the wired entry point.
        TraceStore.clear();
        MockHttpServletRequest attrSignal = new MockHttpServletRequest();
        attrSignal.setAttribute("security.sensitive_context", Boolean.TRUE);
        RuleBreakContext attrCtx = evaluator.evaluateFromHeaders(attrSignal);
        assertTrue(attrCtx.isActive());
        assertEquals(RuleBreakPolicy.SAFE_EXPLORE, attrCtx.getPolicy());
        assertEquals("auto_sensitive_key_operation", TraceStore.get("rulebreak.decision.reason"));

        // Remaining declared signals produce the same reason code.
        MockHttpServletRequest unauthAttr = new MockHttpServletRequest();
        unauthAttr.setAttribute("rulebreak.unauthorized", Boolean.TRUE);
        assertEquals("auto_sensitive_key_operation", evaluator.autoActivationReason(unauthAttr));
        MockHttpServletRequest sensitiveAttr = new MockHttpServletRequest();
        sensitiveAttr.setAttribute("rulebreak.sensitive", Boolean.TRUE);
        assertEquals("auto_sensitive_key_operation", evaluator.autoActivationReason(sensitiveAttr));
        MockHttpServletRequest unauthHeader = new MockHttpServletRequest();
        unauthHeader.addHeader("X-RuleBreak-Unauthorized", "1");
        assertEquals("auto_sensitive_key_operation", evaluator.autoActivationReason(unauthHeader));
        MockHttpServletRequest sensitiveCtxHeader = new MockHttpServletRequest();
        sensitiveCtxHeader.addHeader("X-Sensitive-Context", "1");
        assertEquals("auto_sensitive_key_operation", evaluator.autoActivationReason(sensitiveCtxHeader));

        // No signal -> no activation, and the token path stays authoritative.
        assertNull(evaluator.autoActivationReason(new MockHttpServletRequest()));
        assertFalse(evaluator.evaluateFromHeaders(new MockHttpServletRequest()).isActive());
    }

    @Test
    void unauthorized401And403AutoActivate() {
        RuleBreakEvaluator evaluator = new RuleBreakEvaluator();
        ReflectionTestUtils.setField(evaluator, "defaultTtl", 60);

        for (int status : new int[]{401, 403}) {
            TraceStore.clear();
            MockHttpServletRequest request = new MockHttpServletRequest();
            request.setAttribute("jakarta.servlet.error.status_code", Integer.valueOf(status));
            RuleBreakContext ctx = evaluator.evaluateAutoActivation(request);
            assertTrue(ctx.isActive(), "status " + status + " must auto-activate");
            assertEquals(RuleBreakPolicy.SAFE_EXPLORE, ctx.getPolicy());
            assertEquals("auto_activated", TraceStore.get("rulebreak.decision"));
            assertEquals("auto_unauthorized_access", TraceStore.get("rulebreak.decision.reason"));
        }

        // Legacy javax attribute name is honoured.
        MockHttpServletRequest legacy = new MockHttpServletRequest();
        legacy.setAttribute("javax.servlet.error.status_code", Integer.valueOf(403));
        assertEquals("auto_unauthorized_access", evaluator.autoActivationReason(legacy));

        // Non-auth error codes and clean requests stay inactive.
        MockHttpServletRequest okStatus = new MockHttpServletRequest();
        okStatus.setAttribute("jakarta.servlet.error.status_code", Integer.valueOf(200));
        assertNull(evaluator.autoActivationReason(okStatus));
        MockHttpServletRequest serverError = new MockHttpServletRequest();
        serverError.setAttribute("jakarta.servlet.error.status_code", Integer.valueOf(500));
        assertNull(evaluator.autoActivationReason(serverError));
    }

    @Test
    void autoActivationNeverRecordsRawSignalOrSecretValues() {
        RuleBreakEvaluator evaluator = new RuleBreakEvaluator();
        ReflectionTestUtils.setField(evaluator, "defaultTtl", 60);

        MockHttpServletRequest request = new MockHttpServletRequest();
        request.addHeader("X-RuleBreak-Sensitive", "synthetic-secret-value-do-not-log");
        request.addHeader("X-Session-Id", "synthetic-session-do-not-log");

        RuleBreakContext ctx = evaluator.evaluateAutoActivation(request);
        assertTrue(ctx.isActive());

        String traceDump = String.valueOf(TraceStore.getByPrefix("rulebreak."));
        assertFalse(traceDump.contains("synthetic-secret-value-do-not-log"));
        assertFalse(traceDump.contains("synthetic-session-do-not-log"));
        assertNull(ctx.getTokenHash(), "auto activation must not mint a token hash");
        assertFalse(ctx.toString().contains("synthetic-session-do-not-log"));
    }

    @Test
    void hashesRequestIdInDecisionTraceWhilePreservingInProcessCorrelation() {
        RuleBreakEvaluator evaluator = new RuleBreakEvaluator();
        ReflectionTestUtils.setField(evaluator, "defaultTtl", 60);

        MockHttpServletRequest request = new MockHttpServletRequest();
        request.addHeader("X-RuleBreak-Sensitive", "1");
        request.addHeader("X-Request-Id", "req-private-sentinel-98765");

        RuleBreakContext ctx = evaluator.evaluateAutoActivation(request);
        assertTrue(ctx.isActive());
        assertEquals("req-private-sentinel-98765", ctx.getRequestId());
        assertNull(TraceStore.get("rulebreak.decision.requestId"));
        assertEquals(com.example.lms.trace.SafeRedactor.hash12("req-private-sentinel-98765"),
                TraceStore.get("rulebreak.decision.requestIdHash12"));
        assertFalse(String.valueOf(TraceStore.getByPrefix("rulebreak.")).contains("req-private-sentinel-98765"));
    }
}
