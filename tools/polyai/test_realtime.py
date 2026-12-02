import argparse
import asyncio
import base64
import io
import json
import logging
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http import HTTPStatus
from unittest.mock import AsyncMock, patch

from websockets.asyncio.server import serve

import realtime


LOOPBACK = "127.0.0.1"
DUMMY_API_KEY = "dummy-polyai-test-key"


def endpoint(server):
    port = server.sockets[0].getsockname()[1]
    return f"ws://{LOOPBACK}:{port}/"


class RealtimeAcceptanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_transport_is_disabled_by_default(self):
        with patch.object(realtime, "DirectConnection") as transport:
            with self.assertRaisesRegex(realtime.PolyError, "^polyai_disabled$"):
                async with realtime.connect_session(DUMMY_API_KEY):
                    self.fail("Disabled transport opened a session")
            transport.assert_not_called()

    async def test_http_401_is_classified_once_without_leaking_response(self):
        await self.check_upgrade_refusal(HTTPStatus.UNAUTHORIZED, "http_401")

    async def test_http_402_is_classified_once_without_leaking_response(self):
        await self.check_upgrade_refusal(HTTPStatus.PAYMENT_REQUIRED, "http_402")

    async def check_upgrade_refusal(self, status, expected):
        header_canary = "dummy-private-response-header"
        body_canary = "dummy-private-response-body"
        attempts = 0
        upgrades = 0
        entered = False

        def reject_request(connection, request):
            nonlocal attempts
            attempts += 1
            response = connection.respond(status, body_canary)
            response.headers["X-Test-Private"] = header_canary
            return response

        async def record_upgrade(connection):
            nonlocal upgrades
            upgrades += 1

        output = io.StringIO()
        logger = logging.getLogger()
        handler = logging.StreamHandler(output)
        logger.addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                async with serve(
                    record_upgrade, LOOPBACK, 0, process_request=reject_request
                ) as server:
                    with self.assertRaises(realtime.PolyError) as failure:
                        async with realtime.connect_session(
                            DUMMY_API_KEY, endpoint=endpoint(server), timeout=2
                        ):
                            entered = True
        finally:
            logger.removeHandler(handler)

        self.assertEqual(attempts, 1)
        self.assertEqual(upgrades, 0)
        self.assertFalse(entered, "Refused upgrade entered the session context")
        diagnostics = (
            output.getvalue(),
            str(failure.exception),
            repr(failure.exception),
            str(failure.exception.code),
        )
        for canary in (header_canary, body_canary, DUMMY_API_KEY):
            self.assertFalse(
                any(canary in diagnostic for diagnostic in diagnostics),
                "Private dummy data appeared in diagnostics",
            )
        self.assertEqual(failure.exception.code, expected)

    async def test_ws_4401_and_4402_close_codes_remain_distinct(self):
        for code in (4401, 4402):
            with self.subTest(code=code):
                async def close_after_upgrade(connection):
                    await connection.close(code=code, reason="synthetic-private-reason")
                async with serve(close_after_upgrade, LOOPBACK, 0) as server:
                    with self.assertRaisesRegex(realtime.PolyError, f"^ws_{code}$"):
                        async with realtime.connect_session(DUMMY_API_KEY, endpoint=endpoint(server)):
                            self.fail("Refused socket entered session")

    async def test_http_101_followed_by_immediate_close_does_not_open_session(self):
        statuses = []
        entered = False

        def record_status(connection, request, response):
            statuses.append(response.status_code)

        async def close_after_upgrade(connection):
            await connection.close(code=1000)

        async with serve(
            close_after_upgrade,
            LOOPBACK,
            0,
            process_response=record_status,
            close_timeout=1,
        ) as server:
            with self.assertRaises(realtime.PolyError) as failure:
                async with realtime.connect_session(
                    DUMMY_API_KEY, endpoint=endpoint(server), timeout=2
                ):
                    entered = True

        self.assertEqual(statuses, [HTTPStatus.SWITCHING_PROTOCOLS])
        self.assertFalse(entered, "The closed WebSocket entered the session context")
        self.assertEqual(failure.exception.code, "connection_closed")

    async def test_upgrade_redirect_keeps_key_at_original_host(self):
        redirected_requests = []

        async def unexpected(connection):
            redirected_requests.append(connection.request.path)

        async with serve(unexpected, LOOPBACK, 0) as dst:
            def redirect(connection, request):
                response = connection.respond(HTTPStatus.FOUND, "redirect")
                response.headers["Location"] = endpoint(dst)
                return response

            async with serve(unexpected, LOOPBACK, 0, process_request=redirect) as src:
                with self.assertRaisesRegex(realtime.PolyError, "^http_302$"):
                    async with realtime.connect_session(DUMMY_API_KEY, endpoint=endpoint(src)):
                        self.fail("Redirect opened a session")
        self.assertEqual(redirected_requests, [])

    async def test_unapproved_host_is_rejected_before_connecting(self):
        with patch.object(realtime, "DirectConnection") as transport:
            with self.assertRaisesRegex(realtime.PolyError, "^endpoint_not_allowed$"):
                async with realtime.connect_session(DUMMY_API_KEY, endpoint="wss://example.invalid/"):
                    self.fail("Unexpected provider connection")
        transport.assert_not_called()

    async def exercise_turn(self, mode, pcm=None, topics=None):
        events = []
        calls = [{"type": "function_call", "name": "draft_task", "call_id": "call_1",
                  "arguments": '{"title":"Review","objective":"Check the local test"}'}]

        async def scenario(socket):
            await socket.send('{"type":"session.created"}')
            events.append(json.loads(await socket.recv()))
            await socket.send('{"type":"session.updated"}')
            while True:
                event = json.loads(await socket.recv())
                events.append(event)
                if event["type"] == "response.create":
                    break

            if mode == "draft":
                await socket.send(json.dumps({"type":"response.done",
                                               "response":{"status":"completed","output":calls}}))
                for _ in range(2):
                    events.append(json.loads(await socket.recv()))
            if mode in ("wav", "smoke-audio"):
                await socket.send('{"type":"response.output_audio.delta","delta":"AAA="}')
                await socket.send('{"type":"response.output_audio_transcript.delta","delta":"Hello"}')
            else:
                await socket.send('{"type":"response.output_text.delta","delta":"Hello"}')
            await socket.send('{"type":"response.done","response":{"status":"completed",'
                              '"poly_cited_topics":["approved","unknown"]}}')

        async with serve(scenario, LOOPBACK, 0) as server:
            original = realtime.connect_session
            with patch.object(realtime, "connect_session",
                              lambda key, *, enabled: original(
                                  key, endpoint=endpoint(server), timeout=2, enabled=enabled)):
                args = argparse.Namespace(mode=mode, show=False, enable=True)
                result = await asyncio.wait_for(realtime.run(args, DUMMY_API_KEY, "fixture", pcm, topics), 4)
        return result, events

    async def test_text_uses_approved_topics_and_filters_reported_ids(self):
        topics = [{"name": "approved", "content": "Synthetic reference"}]
        result, seen = await self.exercise_turn("text", topics=topics)
        self.assertEqual(seen[0]["session"]["output_modalities"], ["text"])
        self.assertEqual(seen[0]["session"]["poly_knowledge"], topics)
        self.assertEqual([event["type"] for event in seen],
                         ["session.update", "conversation.item.create", "response.create"])
        self.assertEqual(result["citedTopics"], ["approved"])
        self.assertEqual(result["textChars"], 5)
        self.assertNotIn("text", result)

    async def test_wav_appends_pcm_then_requests_one_spoken_turn(self):
        pcm = bytes(realtime.FRAME_SAMPLES * 2)
        result, seen = await self.exercise_turn("wav", pcm=pcm)
        self.assertEqual(seen[0]["session"]["output_modalities"], ["audio"])
        self.assertIsNone(seen[0]["session"]["audio"]["input"]["turn_detection"])
        self.assertEqual([event["type"] for event in seen],
                         ["session.update", "input_audio_buffer.append",
                          "input_audio_buffer.commit", "response.create"])
        self.assertEqual(base64.b64decode(seen[1]["audio"]), pcm)
        self.assertEqual(result["audioBytes"], 2)

    async def test_draft_accepts_audio_and_echoes_call_id_for_follow_up(self):
        result, seen = await self.exercise_turn("draft", pcm=bytes(realtime.FRAME_SAMPLES * 2))
        self.assertEqual([tool["name"] for tool in seen[0]["session"]["tools"]], ["draft_task"])
        self.assertEqual(seen[-2]["item"]["call_id"], "call_1")
        self.assertEqual(seen[-1]["type"], "response.create")
        self.assertEqual(result["draft"], {"title":"Review", "objective":"Check the local test"})

    async def test_failed_response_is_not_success_after_a_delta(self):
        socket = AsyncMock()
        socket.recv.side_effect = [
            '{"type":"response.output_text.delta","delta":"Partial"}',
            '{"type":"response.done","response":{"status":"failed"}}',
        ]
        with self.assertRaisesRegex(realtime.PolyError, "^response_not_completed$"):
            await realtime.completed_response(socket, "response.output_text.delta")


class EnvironmentAcceptanceTests(unittest.TestCase):
    def test_cli_stays_disabled_with_a_key_present(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"POLY_API_KEY": DUMMY_API_KEY}, clear=True):
            with patch.object(realtime, "run") as runner, redirect_stdout(output):
                self.assertEqual(realtime.main(["smoke"]), 1)
                runner.assert_not_called()
        self.assertEqual(json.loads(output.getvalue()), {"status": "error", "code": "polyai_disabled"})

    def test_each_alias_and_matching_aliases_reach_the_same_offline_runner(self):
        for names in (("POLYAI_API_KEY",), ("POLY_API_KEY",), ("POLYAI_API_KEY", "POLY_API_KEY")):
            with self.subTest(names=names):
                async def offline_runner(_args, key, *_unused):
                    self.assertTrue(key == DUMMY_API_KEY)
                    self.assertFalse(set(os.environ) & {"POLYAI_API_KEY", "POLY_API_KEY"})
                    return {"status": "mock-only"}

                output = io.StringIO()
                with patch.dict(os.environ, dict.fromkeys(names, DUMMY_API_KEY), clear=True):
                    with patch.object(realtime, "run", offline_runner), redirect_stdout(output):
                        self.assertEqual(realtime.main(["smoke", "--enable"]), 0)
                self.assertEqual(json.loads(output.getvalue()), {"status": "mock-only"})

    def test_conflicting_aliases_and_missing_key_fail_without_running(self):
        for entries, expected in (
            ({"POLYAI_API_KEY": DUMMY_API_KEY, "POLY_API_KEY": "different-dummy-key"}, "key_alias_conflict"),
            ({}, "key_missing_or_invalid"),
        ):
            with self.subTest(expected=expected):
                output = io.StringIO()
                with patch.dict(os.environ, entries, clear=True):
                    with patch.object(realtime, "run") as runner, redirect_stdout(output):
                        self.assertEqual(realtime.main(["smoke", "--enable"]), 1)
                        runner.assert_not_called()
                self.assertEqual(json.loads(output.getvalue()), {"status": "error", "code": expected})
