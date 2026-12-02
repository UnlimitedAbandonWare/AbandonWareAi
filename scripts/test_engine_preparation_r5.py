"""R5 synthetic cache-key and isolation contract; no provider calls."""
import copy
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import engine_preparation as engine
NOW = 1800000000

def fixture():
    request = dict(tool="oauth-check", provider="chatgpt_oauth", account="a"*64,
                   session="b"*64, generation="c"*64, scopes=["resource.invoke"],
                   model="gpt-6.1-sol", mode="chat")
    return dict(request=request, evidence=dict(binding=copy.deepcopy(request),
        status="valid", proofKind="session_validated", checkedAt=NOW-10,
        expiresAt=NOW+3600, httpStatus=200))

def route(_):
    return dict(intent="oauth-check", verifiedExisting=True, generation="c"*64)

class R5Test(unittest.TestCase):
    def run_batch(self, items, lookup=route, now=NOW):
        with patch("socket.socket", side_effect=AssertionError("no network")), \
             patch("subprocess.run", side_effect=AssertionError("no dispatch")):
            return engine.prepare_many(items, now, lookup)

    def test_tuple_scope_never_reuses_list_decision_in_either_order(self):
        for target in ("request", "binding"):
            valid=fixture(); invalid=copy.deepcopy(valid)
            bound=invalid["request"] if target=="request" else invalid["evidence"]["binding"]
            bound["scopes"]=tuple(bound["scopes"])
            for items in ([valid, invalid], [invalid, valid]):
                with self.subTest(target=target, invalid_first=items[0] is invalid):
                    expected=[self.run_batch([x])["decisions"][0] for x in items]
                    got=self.run_batch(items)
                    self.assertEqual(got["decisions"], expected)
                    self.assertEqual((got["evaluationCount"],got["reusedDecisions"]),(2,0))

    def test_integer_subclass_cannot_reuse_valid_time_or_http(self):
        class NotExactInt(int): pass
        for field in ("checkedAt", "expiresAt", "httpStatus"):
            good=fixture(); bad=copy.deepcopy(good)
            bad["evidence"][field]=NotExactInt(bad["evidence"][field])
            for items in ([good,bad],[bad,good]):
                with self.subTest(field=field, bad_first=items[0] is bad):
                    expected=[self.run_batch([x])["decisions"][0] for x in items]
                    self.assertEqual(self.run_batch(items)["decisions"],expected)

    def test_exact_duplicates_ignore_object_key_insertion_order(self):
        a=fixture(); b=copy.deepcopy(a)
        b["request"]=dict(reversed(list(b["request"].items())))
        lookup=Mock(side_effect=route)
        got=self.run_batch([a,b,a],lookup)
        self.assertEqual((got["evaluationCount"],got["reusedDecisions"]),(1,2))
        self.assertEqual(lookup.call_count,1)

    def test_interleaved_decisions_keep_input_order(self):
        a=fixture(); b=copy.deepcopy(a); c=copy.deepcopy(a)
        b["evidence"]=None; c["evidence"]["status"]="expired"
        got=self.run_batch([a,b,a,c,b])
        self.assertEqual([d["state"] for d in got["decisions"]],
                         ["READY","UNKNOWN","READY","EXPIRED","UNKNOWN"])
        self.assertEqual((got["evaluationCount"],got["reusedDecisions"]),(3,2))

    def test_every_binding_dimension_has_separate_cache_entry(self):
        alternatives=dict(tool="db-check",provider="other",account="d"*64,
            session="d"*64,generation="d"*64,scopes=["other"],model="other",mode="rag")
        for field,value in alternatives.items():
            with self.subTest(field=field):
                a=fixture(); b=copy.deepcopy(a); b["request"][field]=value
                got=self.run_batch([a,b,a])
                self.assertEqual(got["decisions"][1]["reason"],"binding_mismatch")
                self.assertEqual((got["evaluationCount"],got["reusedDecisions"]),(2,1))

    def test_evidence_changes_are_never_coalesced(self):
        a=fixture(); b=copy.deepcopy(a); b["evidence"]["httpStatus"]=403
        got=self.run_batch([a,b,a])
        self.assertEqual([x["state"] for x in got["decisions"]],["READY","BLOCKED","READY"])
        self.assertEqual((got["evaluationCount"],got["reusedDecisions"]),(2,1))

    def test_decision_objects_are_independent(self):
        a=fixture(); got=self.run_batch([a,a])
        self.assertIsNot(got["decisions"][0],got["decisions"][1])
        got["decisions"][0]["state"]="SYNTHETIC_MUTATION"
        self.assertEqual(got["decisions"][1]["state"],"READY")

    def test_invocations_recheck_clock_and_route(self):
        a=fixture(); lookup=Mock(side_effect=route)
        self.assertEqual(self.run_batch([a,a],lookup)["decisions"][0]["state"],"READY")
        self.assertEqual(self.run_batch([a,a],lookup)["decisions"][0]["state"],"READY")
        self.assertEqual(lookup.call_count,2)
        self.assertEqual(self.run_batch([a,a],lookup,NOW+301)["decisions"][0]["state"],"UNKNOWN")
        self.assertEqual(lookup.call_count,2)

    def test_inputs_are_preserved_and_execution_stays_unapproved(self):
        a=fixture(); before=copy.deepcopy(a); got=self.run_batch([a,a])
        self.assertEqual(a,before)
        for d in got["decisions"]:
            self.assertFalse(d["executionAuthorized"])
            self.assertEqual(d["executionStatus"],"NOT_RUN")
            self.assertEqual(d["readinessScope"],"SUPPLIED_METADATA_ONLY")
            self.assertEqual(d["runtimeState"],"UNKNOWN")

if __name__=="__main__": unittest.main(verbosity=2)
