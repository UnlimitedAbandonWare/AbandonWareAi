"""Fault-inject the active native representation's completion-publication block.

This compiles the exact selected source block with explicit DTO/contract ports.
It proves publication and metadata preservation, not full-class integration,
JSON, ingress authentication, admission, HTTP status, or device behavior.
"""
from pathlib import Path
import hashlib
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "main/java/com/example/lms/api/NativeSyncChatRepresentation.java"
START = '        String model = answer.modelUsed() == null'
END = '\n    }\n\n    static ChatResponseDto completed('

PORTS = r'''
import java.time.Instant;
import java.util.List;
import java.util.UUID;
class ChatRequestDto { String getSessionId() { return "session-fixture"; } }
class ChatResponseDto {
    final String content, session, model; final boolean evidence;
    ChatResponseDto(String c, String s, String m, boolean e) {
        content=c; session=s; model=m; evidence=e;
    }
}
class EvenAgentChatContract {
    enum CompletionState { COMPLETED }
    record ResponseMetadata(String id, long created, String model) {}
    record Envelope(CompletionState state, String content, ResponseMetadata metadata) {}
    static Envelope toResponse(CompletionState s, String c, Object usage, ResponseMetadata m) {
        return new Envelope(s, c, m);
    }
}
class Completion extends ChatResponseDto {
    final EvenAgentChatContract.Envelope envelope;
    Completion(ChatResponseDto r, EvenAgentChatContract.Envelope e) {
        super(r.content, r.session, r.model, r.evidence); envelope=e;
    }
}
public class NativePublicationProbe {
    record Answer(String content, List<String> usedEvidenceIds, String fallbackReason, String modelUsed) {}
    static ChatResponseDto publish(Answer answer, ChatRequestDto dto) {
'''

PROBE = r'''
    }
    static void require(boolean pass, String why) { if (!pass) throw new AssertionError(why); }
    static void check(String reason, String model, boolean evidence, boolean completed) {
        var answer = new Answer("fixture-content", evidence ? List.of("e1") : List.of(), reason, model);
        var response = publish(answer, new ChatRequestDto());
        String expectedModel = model == null || model.isBlank() ? "unknown" : model;
        require((response instanceof Completion) == completed, "completion mismatch for reason=" + reason + ", model=" + model);
        require(response.content.equals(answer.content()), "content changed");
        require(response.session.equals("session-fixture"), "session changed");
        require(response.model.equals(expectedModel), "model metadata changed");
        require(response.evidence == evidence, "evidence metadata changed");
        if (completed) {
            var envelope = ((Completion)response).envelope;
            require(envelope.state() == EvenAgentChatContract.CompletionState.COMPLETED, "state changed");
            require(envelope.content().equals(answer.content()), "envelope content changed");
            require(envelope.metadata().model().equals(expectedModel), "envelope model changed");
            require(envelope.metadata().id().startsWith("chatcmpl_"), "id contract changed");
            require(envelope.metadata().created() > 0, "creation time absent");
        }
    }
    public static void main(String[] args) {
        switch (args[0]) {
            case "confirmed-evidence" -> check("none", "known-model", true, true);
            case "confirmed-empty-evidence" -> check("none", "known-model", false, true);
            case "unconfirmed" -> check("generation_unconfirmed", "known-model", true, false);
            case "timeout" -> check("generation_timeout", "g2-fallback", false, false);
            case "incomplete" -> check("generation_incomplete", "known-model", true, false);
            case "failure-reasons" -> {
                for (String reason : List.of("generation_blocked", "generation_unavailable", "budget_exhausted",
                        "empty_generation", "interrupted", "evidence_not_consumed", "empty_formatted_answer"))
                    check(reason, "known-model", true, false);
            }
            case "missing-model" -> {
                for (String model : new String[]{null, "", " ", "unknown", "UNKNOWN"})
                    check("none", model, false, false);
            }
            case "unknown-reasons" -> {
                for (String reason : new String[]{null, "", " ", "future_unconfirmed_state"})
                    check(reason, "known-model", false, false);
            }
            default -> throw new AssertionError("unrecognized test scenario");
        }
    }
}
'''


class NativeCompletionPublicationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("javac") or not shutil.which("java"):
            raise RuntimeError("JDK is required; do not count this suite as verified without it")
        cls.before = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
        text = SOURCE.read_text(encoding="utf-8")
        if text.count(START) != 1 or text.count(END) != 1:
            raise AssertionError("active publication block anchors must remain unique")
        block = text[text.index(START):text.index(END)]
        cls.temp = tempfile.TemporaryDirectory(prefix="native-publication-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.work = Path(cls.temp.name)
        java = cls.work / "NativePublicationProbe.java"
        java.write_text(PORTS + block + PROBE, encoding="utf-8")
        compiled = subprocess.run(["javac", "-encoding", "UTF-8", "-d", str(cls.work), str(java)],
                                  capture_output=True, text=True, encoding="utf-8", timeout=30)
        if compiled.returncode:
            raise AssertionError(compiled.stderr)

    @classmethod
    def tearDownClass(cls):
        if hashlib.sha256(SOURCE.read_bytes()).hexdigest() != cls.before:
            raise AssertionError("source drifted while the selected block was tested")

    def scenario(self, name):
        result = subprocess.run(["java", "-cp", str(self.work), "NativePublicationProbe", name],
                                capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_confirmed_with_evidence(self): self.scenario("confirmed-evidence")
    def test_confirmed_without_evidence(self): self.scenario("confirmed-empty-evidence")
    def test_unconfirmed_is_not_completion(self): self.scenario("unconfirmed")
    def test_timeout_is_not_completion(self): self.scenario("timeout")
    def test_incomplete_is_not_completion(self): self.scenario("incomplete")
    def test_other_observed_failures_are_not_completion(self): self.scenario("failure-reasons")
    def test_missing_model_is_not_completion(self): self.scenario("missing-model")
    def test_unknown_reason_is_not_completion(self): self.scenario("unknown-reasons")


if __name__ == "__main__":
    unittest.main()
