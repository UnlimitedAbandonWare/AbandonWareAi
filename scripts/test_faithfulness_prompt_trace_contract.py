import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class FaithfulnessPromptTraceContractTest(unittest.TestCase):
    def test_prompt_trace_publisher_contract(self):
        source = ROOT / "main/java/com/example/lms/metrics/FaithfulnessPromptTracePublisher.java"
        self.assertTrue(source.exists(), "FaithfulnessPromptTracePublisher.java must exist")
        text = source.read_text(encoding="utf-8")

        for key in [
            "rag.eval.normalized.retrievalHitRate",
            "rag.eval.normalized.evidenceCoverage",
            "rag.eval.normalized.resultDepth",
            "rag.eval.normalized.schemaVersion",
            "rag.answerQuality.decision",
            "rag.answerQuality.faithfulnessScore",
            "rag.answerQuality.docCount",
            "rag.answerQuality.distinctSources",
        ]:
            self.assertIn(key, text)

        self.assertIn("TraceStore.putIfAbsent", text)
        self.assertIn("FaithfulnessMetricSnapshotStore.put", text)
        self.assertIn("REPAIR_WITH_WEB", text)
        self.assertNotIn("rawPrompt", text)
        self.assertNotIn("Authorization", text)

    def test_chat_workflow_publishes_prompt_metrics_before_llm_call(self):
        source = ROOT / "main/java/com/example/lms/service/ChatWorkflow.java"
        text = source.read_text(encoding="utf-8")

        # Primary generation executes the retry callback under the run's
        # publication permit and returns its draft before the PAIRING route.
        main_route = text.find("modelRouter.routeMain(")
        call = text.find("FaithfulnessPromptTracePublisher.publishBeforeLlm(")
        projection = text.find("RagFailureBlackboxService.projectCurrentTrace(", call)
        generation = text.find("ChatLlmGenerationStep.generate(", call)
        primary_call = text.find("() -> callWithRetryReportingSuccess(", generation)
        draft = text.find("draft = generation.draft();", generation)
        pairing_route = text.find('modelRouter.route("PAIRING",', draft)
        retry_wrapper = text.find("String out = callWithRetryReportingSuccessCore(", pairing_route)
        retry_core = text.find("private String callWithRetryReportingSuccessCore(", retry_wrapper)
        timed_chat = text.find("TimedChatModelCaller.chatResponse(", retry_core)

        self.assertGreater(main_route, 0, "ChatWorkflow must freeze the main route via routeMain")
        self.assertGreater(call, main_route, "main route is frozen before metric publish for budget projection")
        self.assertGreater(projection, call, "scorecard projection should run after metric publish")
        self.assertGreater(generation, projection, "scorecard projection must precede primary generation")
        self.assertGreater(primary_call, generation, "primary generation must receive the retry callback")
        self.assertGreater(draft, primary_call, "primary call must supply the draft")
        self.assertGreater(pairing_route, draft, "PAIRING guard route must run after the primary draft")
        self.assertGreater(retry_wrapper, pairing_route, "the retry wrapper must delegate to its core")
        self.assertGreater(retry_core, retry_wrapper, "the retry core must follow the wrapper")
        self.assertGreater(timed_chat, retry_core, "the retry core must own the timed primary invocation")

        step = source.with_name("ChatLlmGenerationStep.java").read_text(encoding="utf-8")
        permit = step.find("run.permitFoldStreaming(allowStreaming)")
        model_call = step.find("draft = modelCall.get();")
        self.assertGreater(permit, 0, "primary generation must acquire the publication permit")
        self.assertGreater(model_call, permit, "the generation step must invoke the model callback in the permit")


if __name__ == "__main__":
    unittest.main()
