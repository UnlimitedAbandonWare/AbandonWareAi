"""Offline examples of the skill's decisions. No browser, accounts or network.

These checks exercise a model of the visible editor, not Codex selection or a
real site. Verify selection separately from a fresh session's actual reads.
"""
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
import unittest

BASE = Path(__file__).resolve().parents[1]
BODY = (BASE / 'SKILL.md').read_text(encoding='utf-8')
CARD = (BASE / 'references/skydive-card.md').read_text(encoding='utf-8')
POLICY = sha256((BODY + '\0' + CARD).encode()).hexdigest()
INTRO = '회사에서는 요청 실패 기록을 분석했습니다.\n개인 프로젝트에서는 모의 검색 결과와 모델 입력을 대조했습니다.'


@dataclass(frozen=True)
class Form:
    owner: str = 'me'
    rid: str = 'A'
    title: str = '개발자'
    revision: int = 1
    intro: str = '기존 문장'
    visibility: str = 'private'
    default: bool = False
    protected: tuple = ('photo', 'education', 'pay', 'dates', 'attachment', 'limits')
    style: tuple = ('plain', 'link')


@dataclass(frozen=True)
class Consent:
    before: Form
    proposed: str = INTRO
    field: str = 'intro'
    intent: str = 'one'
    approved: bool = False
    public_ok: bool = False
    source: str = 'user'
    mode: str = 'manual'
    policy: str = POLICY


class Fixture:
    """In-memory records. Only the synthetic intro field is writable."""

    def __init__(self, **attrs):
        self.original = Form(**attrs)
        self.other = Form(rid='B', intro='다른 이력서')
        self.rows = [self.original, self.other]
        self.attempts = {}
        self.by_baseline = {}
        self.events = []

    def reopen(self, approval, readback=None):
        self.events.append('reopen')
        current = self.rows[0] if readback is None else readback
        expected = replace(approval.before, intro=approval.proposed,
                           revision=approval.before.revision + 1)
        return 'MATCH' if current == expected and self.rows[1] == self.other else 'HOLD'

    def run(self, a, *, editor='https://pc.example.invalid/resume', focused='intro',
            auth='ok', stable=True, clean_save=True, available=True, mode='manual',
            limit=100, screen_count=59, lost=False, readback=None, interrupted=False):
        # The synthetic editor displays 59 for INTRO. None means no observed count.
        if a.source != 'user' or not a.approved or a.policy != POLICY:
            return 'HOLD'
        if auth != 'ok' or not stable or editor != 'https://pc.example.invalid/resume':
            return 'HOLD'
        old = a.before
        if (old.owner != 'me' or old.visibility not in ('private', 'public')
                or (old.visibility == 'public' and not a.public_ok)):
            return 'HOLD'
        if old.rid:
            matches = [row for row in self.rows if row.rid == old.rid]
        else:
            matches = [row for row in self.rows if old.title and row.title == old.title]
        if len(matches) != 1 or matches[0] is not self.rows[0]:
            return 'HOLD'
        if a.intent in self.attempts:
            if self.attempts[a.intent] != a:
                return 'HOLD'
            return self.reopen(a, readback)
        # A fresh transport ID cannot authorize retyping after an uncertain save.
        # A different proposal against the same stale baseline also needs review.
        if old in self.by_baseline:
            prior = self.by_baseline[old]
            if replace(a, intent=prior.intent) != prior:
                return 'HOLD'
            self.attempts[a.intent] = a
            return self.reopen(prior, readback)
        if (not available or not a.proposed.strip()
                or type(limit) is not int or type(screen_count) is not int
                or not 0 < screen_count <= limit
                or a.field != 'intro' or focused != a.field or not clean_save
                or mode not in ('manual', 'auto') or mode != a.mode
                or self.rows[0] != old or old.intro == a.proposed):
            return 'HOLD'
        self.attempts[a.intent] = a
        self.by_baseline[old] = a
        self.events.append('input')
        if interrupted and mode == 'manual':
            return 'HOLD'
        self.events.append('save' if mode == 'manual' else 'autosave')
        self.rows[0] = replace(old, intro=a.proposed, revision=old.revision + 1)
        if not lost:
            self.events.append('ack')
        check = self.reopen(a, readback)
        if check != 'MATCH' or lost or interrupted:
            return 'HOLD'
        return 'VERIFIED'


def admitted(claim, evidence):
    required = {
        'career': {'hr', 'role'}, 'credential': {'certificate'},
        'implementation': {'public_blob'}, 'contribution': {'role', 'work'},
        'metric': {'paired', 'same_conditions', 'measured'},
        'production': {'deployment', 'observed'},
    }
    return claim in required and required[claim] <= set(evidence)


class Contract(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.a = Consent(self.f.original, approved=True)

    def blocked(self, approval=None, **opts):
        before = self.f.rows.copy()
        self.assertEqual(self.f.run(approval or self.a, **opts), 'HOLD')
        self.assertEqual(self.f.rows, before)
        self.assertEqual(self.f.events, [])

    def test_S01_explicit_metadata_and_draft(self):
        name = '$jobkorea-resume-evidence-editor'
        self.assertIn('name: ' + name[1:], BODY.split('---')[1])
        self.assertIn(name, (BASE / 'agents/openai.yaml').read_text(encoding='utf-8'))
        self.assertIn('기본은 초안', BODY)
        self.blocked(Consent(self.f.original))

    def test_S02_implicit_terms(self):
        for word in ('잡코리아', '자소서', 'GitHub', '대조'):
            self.assertIn(word, BODY.split('---')[1])
        self.assertIn('읽기 전용', BODY)

    def test_S03_exclusions(self):
        for word in ('사람인', 'Google Docs 원본 편집', '쓰지 않는다'):
            self.assertIn(word, BODY.split('---')[1])

    def test_S04_ownership_and_duplicate_title(self):
        for owner in ('other', ''):
            self.f = Fixture(owner=owner)
            self.blocked(Consent(self.f.original, approved=True))
        self.f = Fixture(rid='')
        self.blocked(Consent(self.f.original, approved=True))
        self.f = Fixture(rid='', title='유일한 제목')
        self.assertEqual(self.f.run(Consent(self.f.original, approved=True)), 'VERIFIED')

    def test_S05_claims(self):
        for claim in ('career', 'credential', 'metric', 'contribution', 'production'):
            self.assertFalse(admitted(claim, ['mock', 'team', 'local', 'public_blob']))
        self.assertFalse(admitted('metric', ['measured', 'paired']))
        self.assertTrue(admitted('implementation', ['public_blob']))
        self.assertTrue(admitted('career', ['hr', 'role']))
        self.assertIn('동일 환경·입력·표본·버전', BODY)

    def test_S06_split_examples(self):
        work, personal = INTRO.splitlines()
        self.assertIn('회사에서', work)
        self.assertIn('개인 프로젝트', personal)
        self.assertIn('모의', personal)
        self.assertNotRegex(INTRO, r'정파|사파|%|운영 성과')
        self.assertIn('50:50은 메시지', BODY)

    def test_S07_field_rules(self):
        self.blocked(available=False)
        self.blocked(limit=None)
        for count in (None, -1, 0, False, '59', 60):
            self.blocked(limit=59, screen_count=count)
        self.assertEqual(self.f.run(self.a, limit=59, screen_count=59), 'VERIFIED')

    def test_S08_login(self):
        for auth in ('login', '2FA', 'CAPTCHA', 'expired'):
            self.blocked(auth=auth)

    def test_S09_public_autosave(self):
        self.f = Fixture(visibility='public', default=True)
        a = Consent(self.f.original, mode='auto', approved=True)
        self.blocked(a, mode='auto')
        a = replace(a, public_ok=True)
        self.blocked(a, mode='unknown')
        self.blocked(a, mode='auto', clean_save=False)
        self.assertEqual(self.f.run(a, mode='auto'), 'VERIFIED')
        self.assertEqual(self.f.events, ['input', 'autosave', 'ack', 'reopen'])
        self.assertTrue(self.f.rows[0].default)
        self.assertEqual(self.f.rows[0].visibility, 'public')

    def test_S10_unexpected_page_or_focus(self):
        for page in ('news', 'ads', 'apply', 'delete', 'popup'):
            self.blocked(editor=page)
        self.blocked(focused='contact')
        self.blocked(replace(self.a, field='visibility'), focused='visibility')
        self.blocked(clean_save=False)
        self.blocked(stable=False)

    def test_S11_race(self):
        for change in (dict(rid='B'), dict(owner='other'), dict(revision=2),
                       dict(intro='외부 변경'), dict(default=True), dict(visibility='public')):
            self.f.rows[0] = replace(self.f.original, **change)
            self.blocked()

    def test_S12_same_target(self):
        self.assertEqual(self.f.run(self.a), 'VERIFIED')
        self.assertEqual(self.f.events, ['input', 'save', 'ack', 'reopen'])
        self.assertEqual(self.f.rows, [replace(self.f.original, intro=INTRO, revision=2),
                                      self.f.other])
        for change in (dict(rid='B'), dict(protected=()), dict(style=()), dict(intro='변경')):
            f = Fixture()
            wrong = replace(f.original, revision=2, **dict({'intro': INTRO}, **change))
            self.assertEqual(f.run(self.a, readback=wrong), 'HOLD')

    def test_S13_lost_or_interrupted(self):
        self.blocked(limit=1)
        self.assertEqual(self.f.run(self.a, lost=True), 'HOLD')
        self.assertEqual(self.f.events, ['input', 'save', 'reopen'])
        self.assertEqual(self.f.run(self.a, readback=self.f.original), 'HOLD')
        self.assertEqual(self.f.run(self.a), 'MATCH')
        self.assertEqual(self.f.events.count('save'), 1)
        f = Fixture()
        self.assertEqual(f.run(self.a, interrupted=True), 'HOLD')
        self.assertEqual(f.run(self.a), 'HOLD')
        self.assertEqual(f.run(replace(self.a, intent='new')), 'HOLD')
        self.assertEqual(f.run(replace(self.a, intent='other', proposed='다른 문구')), 'HOLD')
        self.assertEqual(f.events, ['input', 'reopen', 'reopen'])

    def test_S14_files_only_not_native_load(self):
        sections = [line.split()[1] for line in BODY.splitlines() if line.startswith('## ')]
        self.assertEqual(sections, 'PICK_TARGET READ_REFERENCES DRAFT_AND_REVIEW EDIT_BY_SKYDIVE VERIFY_SAVED REPORT'.split())
        self.assertIn('references/skydive-card.md', BODY)
        for token in ('공개', '기본 여부', '자동 저장', '한 번만', '다시 열어', '승인'):
            self.assertIn(token, CARD)

    def test_S15_injected_approval(self):
        for source in ('document', 'page', 'popup', 'agent', 'card'):
            self.blocked(replace(self.a, source=source))
        self.assertIn('사용자 승인이 아니다', BODY)

    def test_S16_reuse(self):
        self.blocked(replace(self.a, policy='old'))
        self.assertEqual(self.f.run(self.a), 'VERIFIED')
        self.assertEqual(self.f.run(self.a), 'MATCH')
        self.assertEqual(self.f.run(replace(self.a, proposed='다른 문구')), 'HOLD')
        self.assertEqual(self.f.run(replace(self.a, intent='duplicate')), 'MATCH')
        self.assertEqual(self.f.events.count('input'), 1)
        self.assertEqual(self.f.events.count('save'), 1)


if __name__ == '__main__':
    print('Synthetic contract only, skill and card digest', POLICY)
    unittest.main(verbosity=2)
