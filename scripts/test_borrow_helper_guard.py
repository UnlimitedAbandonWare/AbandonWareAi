"""Borrow-helper completeness guard for scripts/test_*.py.

For every class in scripts/test_*.py that copies members of a donor
TestCase (class-body ``X = Donor.Class.member`` assignments or
``Donor.Class.setUp(self)`` calls), assert the borrower also holds every
``self.``-helper the copied donor members dereference. Donor-member helper
sets are computed by AST over the donor methods — no checked-in manifest.

Motivation (wave22): a borrowed persistent-pwsh-host ``setUp``/``ps`` that
dereferences ``self._drain_ps``/``self._stop_ps_host`` failed later with a
per-suite AttributeError. This guard turns that miss into an immediate RED.
See data/agent-handoff/devin-wave22-pwsh-host-borrower-audit-261026/FOR_GROK.md.
"""
import ast
import os
from pathlib import Path
import sys
import unittest
import warnings

ROOT = Path(__file__).resolve().parents[1]
# [WHY 2026-10-26] 스캔 대상을 env로 바꿀 수 있게 해 둠 — backups/ 아래 temp
# [WHY 2026-10-26] fixture(helper 1줄 제거본)에 같은 가드를 돌려 RED를 재현할
# [WHY 2026-10-26] 때 쓴다. 기본값은 항상 실제 scripts/ 디렉터리.
SCAN_DIR = Path(os.environ.get("AWX_BHG_SCAN_DIR", str(ROOT / "scripts"))).resolve()

# [WHY 2026-10-26] unittest 프레임워크가 borrower 인스턴스에서 무조건 호출하는
# [WHY 2026-10-26] 멤버 — 복사해 두면 테스트 본문이 안 불러도 실행되므로
# [WHY 2026-10-26] '실행 가능한 borrowed member'로 분류해 필수 검사에 넣는다.
FRAMEWORK_MEMBERS = {"setUp", "tearDown", "setUpClass", "tearDownClass"}


def _flatten(node):
    """Attribute/Name 체인을 dotted parts로. 해석 불가한 형태면 None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        parts.reverse()
        return parts
    return None


def _classes(module_map, mod):
    info = module_map.get(mod)
    return info.classes if info else {}


class _ModuleInfo:
    """파스한 test_*.py 한 개: import alias 맵 + 클래스 테이블."""

    def __init__(self, path):
        self.module = path.stem
        self.path = path
        # [WHY 2026-10-26] 일부 파일이 BOM을 쓰므로 utf-8-sig로 연다. 파스 중
        # [WHY 2026-10-26] 나는 DeprecationWarning(invalid escape 등)은 남의
        # [WHY 2026-10-26] 파일의 문법 경고일 뿐 가드 판정과 무관 — 파스 구간만 뮤트.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.tree = ast.parse(path.read_text(encoding="utf-8-sig"),
                                  filename=str(path))
        self.aliases = {}     # 모듈 별칭 -> test 모듈 이름 (scripts.test_x -> test_x)
        self.from_names = {}  # from-import 이름 -> (모듈 이름, 심볼)
        self.classes = {}     # class name -> ClassDef
        for node in self.tree.body:
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.aliases[a.asname or a.name] = a.name.split(".")[-1]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                base = node.module.split(".")[-1]
                for a in node.names:
                    if a.name == base or a.name.startswith("test_"):
                        # `from scripts import test_x as g` — 모듈 별칭
                        self.aliases[a.asname or a.name] = a.name
                    else:
                        # `from scripts.test_x import Y` — 심볼 별칭
                        self.from_names[a.asname or a.name] = (base, a.name)
            elif isinstance(node, ast.ClassDef):
                self.classes[node.name] = node


class _Index:
    """스캔 디렉터리의 test_*.py 전수 인덱스 + donor 해석/의존 계산."""

    def __init__(self, scan_dir):
        self.modules = {}
        self._testcase = {}
        for path in sorted(scan_dir.glob("test_*.py")):
            try:
                self.modules[path.stem] = _ModuleInfo(path)
            except (SyntaxError, ValueError, OSError) as exc:
                # [WHY 2026-10-26] 파스 불가 파일 1개가 가드 전체를 죽이지 않게
                # [WHY 2026-10-26] 스킵하되 경고는 남긴다.
                print("BHG-WARN unparsed %s: %s" % (path.name, exc))

    def donor_of(self, ref_node, info):
        """`mod.Class`/`Class` AST -> (module, class); test_*.py 밖이면 None."""
        parts = _flatten(ref_node)
        if not parts:
            return None
        cls = parts[-1]
        prefix = parts[:-1]
        if not prefix:
            if cls in info.classes:
                return (info.module, cls)
            hit = info.from_names.get(cls)
            if hit and hit[1] in _classes(self.modules, hit[0]):
                return hit
            return None
        if len(prefix) == 1:
            mod = info.aliases.get(prefix[0])
        elif prefix[0] == "scripts":
            mod = prefix[-1]
        else:
            return None
        if mod in self.modules and cls in self.modules[mod].classes:
            return (mod, cls)
        return None

    def is_testcase(self, donor):
        """donor가 unittest.TestCase 계열인지 — 비-TestCase 헬퍼 클래스는 제외."""
        if donor in self._testcase:
            return self._testcase[donor]
        self._testcase[donor] = False  # 순환 상속 방지 — 재귀 중에는 False로 둔다
        mod, cls = donor
        node = _classes(self.modules, mod).get(cls)
        ok = False
        if node is not None:
            for b in node.bases:
                parts = _flatten(b) or []
                if parts and parts[-1] == "TestCase":
                    ok = True
                elif len(parts) == 1 and parts[0] in _classes(self.modules, mod):
                    ok = self.is_testcase((mod, parts[0]))
                if ok:
                    break
        self._testcase[donor] = ok
        return ok

    def member_names(self, mod, cls):
        """donor 클래스가 정의/복사한 멤버 이름 집합 (self.-helper 후보 풀)."""
        names = set()
        for stmt in _classes(self.modules, mod)[cls].body:
            if isinstance(stmt, ast.FunctionDef):
                names.add(stmt.name)
            elif isinstance(stmt, ast.Assign):
                names.update(t.id for t in stmt.targets if isinstance(t, ast.Name))
        return names

    def member_def(self, mod, cls, name, seen=None):
        """donor 멤버의 FunctionDef 해석; alias assign이면 donor를 따라간다."""
        seen = seen or set()
        key = (mod, cls, name)
        if key in seen or cls not in _classes(self.modules, mod):
            return None
        seen.add(key)
        info = self.modules[mod]
        for stmt in info.classes[cls].body:
            if isinstance(stmt, ast.FunctionDef) and stmt.name == name:
                return stmt
            if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Attribute):
                if any(isinstance(t, ast.Name) and t.id == name for t in stmt.targets):
                    donor = self.donor_of(stmt.value.value, info)
                    if donor:
                        return self.member_def(donor[0], donor[1], stmt.value.attr, seen)
        return None

    @staticmethod
    def self_loads(funcdef):
        """메서드 본문에서 Load로 참조하는 self.<name> 집합."""
        refs = set()
        for node in ast.walk(funcdef):
            if (isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load)
                    and isinstance(node.value, ast.Name) and node.value.id == "self"):
                refs.add(node.attr)
        return refs


def _audit(index):
    """borrower 전수 감사 -> (missing, latent, borrowers).

    missing: 실행 가능한(=self.<name> Load 또는 프레임워크 멤버) borrowed
             member가 donor에서 dereference하는 helper를 borrower가 안 갖춤 -> FAIL.
    latent : 복사만 하고 self로 한 번도 안 쓰는 member의 helper 결손 -> 경고만.
             (오늘의 NotebookLifetimeTests.git/ps 잔여 복사가 이 케이스 — 실행
             경로가 self.fixture.*라 AttributeError가 아직 안 난다. 실제로
             self.<name>을 부르는 순간 missing으로 올라가 즉시 RED.)
    """
    missing = []
    latent = []
    borrowers = []
    for mod, info in sorted(index.modules.items()):
        for cname, cdef in info.classes.items():
            copies = []   # (local_name, donor, donor_member)
            own = set()
            for stmt in cdef.body:
                if isinstance(stmt, ast.FunctionDef):
                    own.add(stmt.name)
                elif isinstance(stmt, ast.Assign):
                    for t in stmt.targets:
                        if isinstance(t, ast.Name):
                            own.add(t.id)
                    if isinstance(stmt.value, ast.Attribute):
                        donor = index.donor_of(stmt.value.value, info)
                        if donor and index.is_testcase(donor):
                            for t in stmt.targets:
                                if isinstance(t, ast.Name):
                                    copies.append((t.id, donor, stmt.value.attr))
            # `Donor.Class.setUp(self)` 호출 — borrower가 donor의 setUp을 직접
            # 돌리는 형태도 member 복사와 같은 위험이라 같이 모은다.
            for node in ast.walk(cdef):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "setUp" and node.args
                        and isinstance(node.args[0], ast.Name)
                        and node.args[0].id == "self"):
                    donor = index.donor_of(node.func.value, info)
                    if donor and index.is_testcase(donor):
                        copies.append(("setUp", donor, "setUp"))
            if not copies:
                continue
            # [WHY 2026-10-26] borrower 본문 전체에서 self.<name> Load를 모은다 —
            # [WHY 2026-10-26] 호출이든 bound-method 참조든 실행 경로면 동일 위험.
            invoked = index.self_loads(cdef)
            for local, donor, member in copies:
                fdef = index.member_def(donor[0], donor[1], member)
                if fdef is None:
                    continue  # donor 측 상수/비함수 멤버 — 분석 대상 아님
                need = (index.self_loads(fdef) & index.member_names(*donor)) - own
                if not need:
                    continue
                entry = (info.module, cname, local, donor, member, sorted(need))
                if local in invoked or member in FRAMEWORK_MEMBERS or local in FRAMEWORK_MEMBERS:
                    missing.append(entry)
                else:
                    latent.append(entry)
            borrowers.append((info.module, cname, len(copies)))
    return missing, latent, borrowers


class BorrowHelperGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = _Index(SCAN_DIR)
        cls.missing, cls.latent, cls.borrowers = _audit(cls.index)
        # 감사 요약은 매 실행 stdout으로 — tests.log에 실관측 borrower 지도를 남긴다.
        for mod, cname, n in cls.borrowers:
            print("BHG borrower %s::%s copies=%d" % (mod, cname, n))
        for mod, cname, local, donor, member, need in cls.latent:
            print("BHG-LATENT %s::%s copies %s.%s.%s unused-on-self; missing %s"
                  % (mod, cname, donor[0], donor[1], member, ",".join(need)))
        print("BHG summary scanned=%d borrowers=%d missing=%d latent=%d"
              % (len(cls.index.modules), len(cls.borrowers),
                 len(cls.missing), len(cls.latent)))

    def test_borrowers_carry_helpers_for_live_members(self):
        report = ["%s::%s borrows %s.%s.%s but lacks helper(s) %s"
                  % (mod, cname, donor[0], donor[1], member, ",".join(need))
                  for mod, cname, local, donor, member, need in self.missing]
        self.assertEqual([], report,
                         "borrowed donor member(s) dereference missing self.-helpers")

    def test_persistent_host_helper_sets(self):
        # 지시서 SSOT 앵커: wave22 감사가 고정한 donor별 helper 집합을
        # AST 계산이 그대로 재현하는지 확인 — 가드 자체의 회귀 방지.
        idx = self.index
        for mod, cls, member, expect in [
            ("test_scoped_blocker_recovery", "ScopedBlockerTests", "ps",
             {"_drain_ps", "_stop_ps_host"}),
            ("test_scoped_blocker_recovery", "ScopedBlockerTests", "setUp",
             {"_stop_ps_host"}),
            ("test_agent_scope_lease", "AgentScopeLeaseTests", "_run_ps",
             {"_drain_pwsh", "_stop_pwsh_host"}),
            ("test_agent_scope_lease", "AgentScopeLeaseTests", "setUp",
             {"_stop_pwsh_host"}),
        ]:
            if cls not in _classes(idx.modules, mod):
                continue  # fixture 스캔에 donor가 없으면 그 항목만 건너뜀
            fdef = idx.member_def(mod, cls, member)
            self.assertIsNotNone(fdef, "%s.%s.%s unresolved" % (mod, cls, member))
            helpers = idx.self_loads(fdef) & idx.member_names(mod, cls)
            self.assertTrue(expect <= helpers,
                            "%s.%s.%s helpers %s missing %s"
                            % (mod, cls, member, sorted(helpers), sorted(expect - helpers)))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))  # 직접 실행과 모듈 실행 양쪽 지원
    unittest.main()
