import unittest

from scripts import devin_orch_router as router


class ExecutorRoleTests(unittest.TestCase):
    def recommend(self, task, queue_state=None):
        self.assertTrue(callable(getattr(router, "recommend_executor_role", None)))
        return router.recommend_executor_role(task, queue_state)

    def test_protected_anchors_route_to_sol_architect(self):
        paths = (
            "scripts/safe_service_port_ctl.py",
            "scripts/central_exec_coordinator.py",
            "scripts/chat_patch_verify_cycle.py",
            "var/central-coord/state.json",
            "run/g2-runtime",
            r".\Main\Resources\Static\assets\chat.js",
            "main/java/com/example/lms/chat/ChatService.java",
            "main/java/com/example/lms/api/ChatApiController.java",
        )
        for path in paths:
            with self.subTest(path=path):
                result = self.recommend({"access": "edit", "allowed_paths": ["scripts/a.py", path]})
                self.assertEqual(result["executor"], "sol-6.2")
                self.assertEqual(result["role"], "sol-architect")
                self.assertEqual(result["model"], "gpt-6.2-sol")
                self.assertFalse(result["splitRecommended"])

    def test_queue_pressure_routes_to_sol_at_each_threshold(self):
        task = {"access": "edit", "allowed_paths": ["scripts/a.py"]}
        for queue in ({"degraded": True}, {"cap": 0}, {"cap": 1}, {"pending": 40}):
            with self.subTest(queue=queue):
                result = self.recommend(task, queue)
                self.assertEqual(result["executor"], "sol-6.2")
                self.assertEqual(result["role"], "sol-architect")
                self.assertEqual(result["model"], "gpt-6.2-sol")
                self.assertTrue(result["retryAllowed"])

    def test_saturated_queue_routes_isolated_audit_to_sol_verifier(self):
        result = self.recommend({"access": "read-only", "goal": "Audit one module"}, {"pending": 40})
        self.assertEqual(result["executor"], "sol-6.2")
        self.assertEqual(result["role"], "sol-verifier")

    def test_read_only_verifier_and_acceptance_roles_use_sol_with_headroom(self):
        for role in ("sol-verifier", "acceptance-reviewer"):
            with self.subTest(role=role):
                result = self.recommend({"access": "read-only", "role": role}, {"cap": 5})
                self.assertEqual(result["executor"], "sol-6.2")
                self.assertEqual(result["role"], "sol-verifier")

    def test_cross_script_contract_routes_to_sol_even_with_two_files(self):
        result = self.recommend({
            "access": "edit",
            "allowed_paths": ["scripts/a.py", "scripts/b.py"],
            "goal": "Integrate the cross-script contract for job receipts",
        })
        self.assertEqual(result["executor"], "sol-6.2")
        self.assertEqual(result["role"], "sol-architect")

    def test_healthy_queue_routes_single_module_edit_to_devin(self):
        result = self.recommend({
            "access": "edit", "allowed_paths": ["main/resources/static-tools/a.py"],
            "acceptance": ["Confirm the check passes"],
        }, {"degraded": False, "cap": 2, "pending": 39})
        self.assertEqual(set(result), {
            "executor", "role", "model", "reason", "splitRecommended",
            "maxFilesPerWorker", "retryAllowed",
        })
        self.assertEqual((result["executor"], result["role"], result["model"]),
                         ("devin", "devin-worker", "swe-2-1-max"))
        self.assertIsInstance(result["reason"], str)
        self.assertTrue(result["reason"])
        self.assertFalse(result["splitRecommended"])
        self.assertIsInstance(result["maxFilesPerWorker"], int)
        self.assertTrue(result["retryAllowed"])

    def test_isolated_read_only_audit_can_stay_with_devin(self):
        result = self.recommend({"access": "read-only", "role": "auditor", "goal": "Audit one module"})
        self.assertEqual(result["executor"], "devin")
        self.assertEqual(result["role"], "devin-worker")

    def test_devin_split_threshold_is_more_than_three_files(self):
        paths = ["scripts/a.py", "scripts/b.py", "scripts/c.py", "scripts/d.py"]
        for count, split in ((3, False), (4, True)):
            with self.subTest(count=count):
                result = self.recommend({"access": "edit", "allowed_paths": paths[:count]})
                self.assertEqual(result["executor"], "devin")
                self.assertIs(result["splitRecommended"], split)
                self.assertEqual(result["maxFilesPerWorker"], 3)

    def test_no_retry_signals_override_devin_and_split_recommendation(self):
        for failure in ({"httpStatus": 429}, {"status": "401"}, {"reason": "HTTP 403"},
                        {"reasonCode": "usage_limit"}, {"action": "STOP_NO_RETRY"}):
            with self.subTest(failure=failure):
                result = self.recommend({
                    "access": "edit",
                    "allowed_paths": ["scripts/a.py", "scripts/b.py", "scripts/c.py", "scripts/d.py"],
                    **failure,
                }, {"cap": 10, "pending": 0})
                self.assertEqual(result["executor"], "sol-6.2")
                self.assertFalse(result["retryAllowed"])
                self.assertFalse(result["splitRecommended"])

    def test_http_status_mentioned_in_task_goal_is_not_a_failure_receipt(self):
        result = self.recommend({"access": "edit", "goal": "Add unit tests for HTTP 429"})
        self.assertEqual(result["executor"], "devin")
        self.assertTrue(result["retryAllowed"])


class FleetAccountingTests(unittest.TestCase):
    def summarize(self, jobs):
        self.assertTrue(callable(getattr(router, "summarize_fleet_accounting", None)))
        return router.summarize_fleet_accounting(jobs)

    def test_pending_and_queued_registrations_do_not_count_as_execution(self):
        self.assertEqual(self.summarize([
            {"run_id": "p", "state": "PENDING", "started": False},
            {"run_id": "q", "state": "QUEUED"},
            {"state": "READY"},
        ]), {"registered": 2, "started": 0, "running": 0, "terminal": 0, "accepted": 0})

    def test_start_receipts_terminal_states_and_acceptance_are_counted_separately(self):
        jobs = [
            {"run_id": "r", "state": "RUNNING"},
            {"run_id": "a", "state": "DONE", "startedAt": "2026-12-01T02:00:00+09:00",
             "accepted": True, "acceptanceStatus": "PASS"},
            {"run_id": "u", "state": "NEEDS_CONFIRM", "started": True, "accepted": False},
            {"run_id": "b", "state": "BLOCKED", "started": False},
            {"run_id": "c", "state": "CANCELLED", "accepted": True, "acceptanceStatus": "FAIL"},
            {"run_id": "d", "state": "DISPATCHING"},
        ]
        self.assertEqual(self.summarize(jobs),
                         {"registered": 6, "started": 3, "running": 1, "terminal": 4, "accepted": 1})

    def test_empty_fleet_has_zero_counts(self):
        self.assertEqual(self.summarize([]),
                         {"registered": 0, "started": 0, "running": 0, "terminal": 0, "accepted": 0})


if __name__ == "__main__":
    unittest.main()
