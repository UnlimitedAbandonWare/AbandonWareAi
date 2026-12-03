"""Offline UAW signature for composing additional checks around main /chat."""

from copy import deepcopy
from dataclasses import dataclass, replace
import hashlib
from pathlib import Path
import random
import re
import tempfile
import unittest

from test_chat_patch_verify_cycle import FakeRunner, base_handler, cycle, http_up, make_cfg, ok
from uaw_dynamic_skill_bridge import boltzmann, temperature


RELEASE_GATES = (
    'com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest',
    'com.example.lms.service.FinalVerifierRuntimeContractTest',
    'com.example.lms.api.ChatApiMobileRestoreAndSearchFlagTest',
)
REQUIRED_STEPS = ('preflight', 'authority', 'writer-check', 'port-inspect', 'build',
                  'candidate', 'rollout', 'health', 'browser', 'authority-release')
GRADE_SCORE = {'A': 1.0, 'B': 0.65, 'C': 0.35}
MAX_ARTIFACT_AGE_DAYS = 7


@dataclass(frozen=True)
class Skill:
    name: str
    grade: str
    outcomes: frozenset[str]
    circuit_open: bool = False


@dataclass(frozen=True)
class Artifact:
    selector: str
    grade: str
    outcomes: frozenset[str]
    age_days: int
    bound: bool = True


# The grades and ages here are synthetic. The identifiers are existing repo contracts.
SKILLS = (
    Skill('demo1-chat-deploy-verify', 'A', frozenset({'grounding', 'continuity'})),
    Skill('demo1-evidence-debugging', 'B', frozenset({'grounding'})),
    Skill('demo1-core-request-router', 'C', frozenset({'continuity'})),
)
ARTIFACTS = (
    Artifact('com.example.lms.service.ChatWorkflowPriorWebEvidenceTest', 'A',
             frozenset({'grounding', 'continuity'}), age_days=1),
    Artifact('com.example.lms.service.ChatWorkflowAlwaysSearchAndRescueTest', 'B',
             frozenset({'grounding'}), age_days=3),
    Artifact('com.example.lms.service.ChatWorkflowExpansionMultiTurnTest', 'C',
             frozenset({'continuity'}), age_days=5),
)
FOCUS = frozenset({'grounding', 'continuity'})


def weights(skills, artifacts, focus, observations):
    """Eligibility is checked before grading; only eligible pairs get probability."""
    if not focus:
        return {}
    artifacts = tuple(artifacts)
    scores = {}
    for skill in skills:
        if skill.circuit_open:
            continue
        for artifact in artifacts:
            if not artifact.bound or not 0 <= artifact.age_days <= MAX_ARTIFACT_AGE_DAYS:
                continue
            coverage = len(focus & skill.outcomes & artifact.outcomes) / len(focus)
            if coverage:
                key = (skill.name, artifact.selector)
                scores[key] = (0.35 * GRADE_SCORE[skill.grade]
                               + 0.35 * GRADE_SCORE[artifact.grade] + 0.30 * coverage)
    keys = sorted(scores)
    return dict(zip(keys, boltzmann([scores[key] for key in keys], temperature(observations))))


def choose(probabilities, seed):
    if probabilities:
        return random.Random(seed).choices(list(probabilities), list(probabilities.values()))[0]
    return None


def adoptable(receipt, run_id):
    build = receipt.get('build') or {}
    source_sha = build.get('sourceSha256')
    return (receipt['target'] == 'main' and receipt['cycleId'] == run_id
            and receipt['mode'] == 'full' and receipt['role'] == 'coordinator'
            and receipt['verdict'] == 'PASS' and receipt.get('publicReleaseGap') == 'MATCH'
            and build.get('buildId') == run_id
            and isinstance(source_sha, str) and re.fullmatch(r'[0-9a-f]{64}', source_sha) is not None
            and tuple((step['name'], step['status']) for step in receipt['steps'])
            == tuple((step, 'PASS') for step in REQUIRED_STEPS))


def adoption(baseline, baseline_id, candidate, candidate_id):
    if not adoptable(baseline, baseline_id):
        return 'HOLD'
    if candidate and adoptable(candidate, candidate_id):
        if candidate['build']['sourceSha256'] == baseline['build']['sourceSha256']:
            return 'CANDIDATE'
    return 'BASELINE'


def gradle_selectors(runner):
    (argv,) = runner.find('gradlew.bat')
    return [argv[index + 1] for index, arg in enumerate(argv) if arg == '--tests']


def exercise_cycle(run_id, selector=None, *, candidate_passed=True, stale=False):
    """Run the real cycle coordinator with a temporary repo and synthetic I/O."""
    with tempfile.TemporaryDirectory() as tmp:
        extra = ('--test', selector) if selector else ()
        cfg = make_cfg(tmp, target='main', extra=extra)
        source = cfg['root'] / 'main/java/SignatureFixture.java'
        source.parent.mkdir(parents=True)
        source.write_text('class SignatureFixture {}\n', encoding='utf-8')
        cfg['cycle_id'] = run_id
        cfg['cycle_dir'] = cfg['state_dir'] / 'cycles' / run_id

        def runtime_status(_argv):
            (jar,) = (cfg['build_root'] / run_id / 'libs').glob('*.jar')
            sha = hashlib.sha256(jar.read_bytes()).hexdigest()
            release = 'boot-' + ('0' * 16 if stale else sha[:16])
            return ok({'main': {'ready': True, 'alive': True, 'release': release}})

        def candidate_status(_argv):
            return ok({'candidatePassed': candidate_passed})

        def handler(argv):
            # Match an argument exactly. Cycle IDs also appear inside other arguments.
            if 'status' in argv and '--compact' in argv:
                return ok({'claims': [], 'portAuth': {'worker': run_id}})
            if 'status' in argv and any(part.endswith('manage.py') for part in argv):
                return runtime_status(argv)
            if 'candidate' in argv:
                return candidate_status(argv)
            if 'promote' in argv:
                jar_sha = argv[argv.index('--sha256') + 1]
                served_sha = '0' * 64 if stale else jar_sha
                return ok({'promoted': True, 'release': 'boot-' + served_sha[:20],
                           'browserVerify': {'verdict': 'PASS', 'jarSha256': served_sha, 'buildId': run_id,
                                             'url': 'https://abandonwareai.kro.kr/chat'}})
            return default_handler(argv)

        selectors = (*RELEASE_GATES, selector) if selector else RELEASE_GATES
        default_handler = base_handler(tmp, test_selectors=selectors)
        runner = FakeRunner(handler)
        receipt = cycle.run_cycle(cfg, runner=runner, http=http_up, env={})
        return receipt, runner


class UawChatSignatureTest(unittest.TestCase):
    def test_graded_combinations_explore_and_replay(self):
        probabilities = weights(SKILLS, ARTIFACTS, FOCUS, observations=8)
        winner = (SKILLS[0].name, ARTIFACTS[0].selector)
        self.assertEqual(winner, max(probabilities, key=probabilities.get))
        self.assertAlmostEqual(1.0, sum(probabilities.values()))
        replay = weights(reversed(SKILLS), reversed(ARTIFACTS), FOCUS, observations=8)
        draws = [choose(probabilities, seed) for seed in range(64)]
        self.assertEqual(draws, [choose(replay, seed) for seed in range(64)])
        self.assertGreater(len(set(draws)), 1)
        self.assertLessEqual(set(draws), probabilities.keys())

    def test_focus_and_observed_cycles_change_weights(self):
        pair = (SKILLS[0].name, ARTIFACTS[0].selector)
        cold = weights(SKILLS, ARTIFACTS, FOCUS, observations=0)
        warm = weights(SKILLS, ARTIFACTS, FOCUS, observations=30)
        self.assertGreater(warm[pair], cold[pair])
        grounding = weights(SKILLS, ARTIFACTS, {'grounding'}, observations=0)
        continuity = weights(SKILLS, ARTIFACTS, {'continuity'}, observations=0)
        self.assertIn((SKILLS[1].name, ARTIFACTS[1].selector), grounding)
        self.assertNotIn((SKILLS[1].name, ARTIFACTS[1].selector), continuity)
        self.assertTrue(all(probability > 0 for probability in warm.values()))

    def test_grades_both_matter_at_equal_coverage(self):
        probabilities = weights(SKILLS[:2], ARTIFACTS[:2], {'grounding'}, observations=0)
        top = probabilities[SKILLS[0].name, ARTIFACTS[0].selector]
        self.assertGreater(top, probabilities[SKILLS[1].name, ARTIFACTS[0].selector])
        self.assertGreater(top, probabilities[SKILLS[0].name, ARTIFACTS[1].selector])

    def test_expired_unbound_open_and_incompatible_pairs_are_excluded(self):
        for skill, artifact in (
            (replace(SKILLS[0], circuit_open=True), ARTIFACTS[0]),
            (SKILLS[0], replace(ARTIFACTS[0], age_days=MAX_ARTIFACT_AGE_DAYS + 1)),
            (SKILLS[0], replace(ARTIFACTS[0], age_days=-1)),
            (SKILLS[0], replace(ARTIFACTS[0], bound=False)),
            (SKILLS[1], ARTIFACTS[2]),
        ):
            with self.subTest(skill=skill, artifact=artifact):
                self.assertIsNone(choose(weights([skill], [artifact], FOCUS, 0), seed=2))

    def test_catalogue_points_to_main_test_sources(self):
        repo = Path(__file__).resolve().parents[1]
        for skill in SKILLS:
            self.assertTrue((repo / '.agents/skills' / skill.name / 'SKILL.md').is_file())
        for selector in (*RELEASE_GATES, *(item.selector for item in ARTIFACTS)):
            self.assertTrue((repo / 'src/test/java' / (selector.replace('.', '/') + '.java')).is_file())

    def test_repeated_main_cycles_preserve_the_release_baseline(self):
        baseline, baseline_runner = exercise_cycle('signature-baseline')
        self.assertTrue(adoptable(baseline, 'signature-baseline'))
        self.assertEqual(list(RELEASE_GATES), gradle_selectors(baseline_runner))
        seen = set()
        for turn in range(8):
            pair = choose(weights(SKILLS, ARTIFACTS, FOCUS, turn), seed=turn)
            self.assertIsNotNone(pair)
            _, selector = pair
            seen.add(selector)
            run_id = f'signature-candidate-{turn}'
            with self.subTest(run=run_id, pair=pair):
                receipt, runner = exercise_cycle(run_id, selector)
                self.assertEqual([*RELEASE_GATES, selector], gradle_selectors(runner))
                self.assertEqual('https://abandonwareai.kro.kr/chat',
                                 receipt['browser']['url'])
                self.assertEqual(run_id, receipt['browser']['buildId'])
                self.assertEqual(receipt['build']['sha256'], receipt['browser']['jarSha256'])
                self.assertEqual('CANDIDATE', adoption(baseline, 'signature-baseline',
                                                       receipt, run_id))
        self.assertGreater(len(seen), 1)

    def test_regressed_or_foreign_receipt_keeps_the_baseline(self):
        baseline, _ = exercise_cycle('signature-good')
        self.assertTrue(adoptable(baseline, 'signature-good'))
        self.assertEqual('BASELINE', adoption(baseline, 'signature-good', baseline, 'signature-new'))
        self.assertEqual('BASELINE', adoption(baseline, 'signature-good', None, 'signature-new'))
        rejected, runner = exercise_cycle('signature-regressed', ARTIFACTS[0].selector,
                                          candidate_passed=False)
        self.assertEqual('BASELINE', adoption(baseline, 'signature-good', rejected, 'signature-regressed'))
        self.assertEqual('HOLD', adoption(rejected, 'signature-regressed', baseline, 'signature-good'))
        self.assertFalse(runner.find('manage.py', 'promote'))
        stale, _ = exercise_cycle('signature-stale', ARTIFACTS[0].selector, stale=True)
        self.assertEqual('FAIL', stale['verdict'])
        self.assertEqual('PUBLIC_STALE', stale['publicReleaseGap'])
        self.assertEqual('BASELINE', adoption(baseline, 'signature-good', stale, 'signature-stale'))

    def test_missing_or_relabelled_build_evidence_is_rejected(self):
        baseline, _ = exercise_cycle('signature-original')
        receipt = deepcopy(baseline)
        receipt['cycleId'] = 'signature-relabelled'
        self.assertFalse(adoptable(receipt, 'signature-relabelled'))
        receipt['build']['buildId'] = 'signature-relabelled'
        receipt['build']['sourceSha256'] = None
        self.assertFalse(adoptable(receipt, 'signature-relabelled'))
        candidate, _ = exercise_cycle('signature-unpaired')
        candidate['build']['sourceSha256'] = '0' * 64
        self.assertTrue(adoptable(candidate, 'signature-unpaired'))
        self.assertEqual('BASELINE', adoption(baseline, 'signature-original',
                                              candidate, 'signature-unpaired'))


if __name__ == '__main__':
    unittest.main()
