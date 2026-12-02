"""test_det_hypernova (D03): Hypernova 수치 가드 제거·완화 fixture RED->GREEN.

실제 앵커 줄을 fixture로 복사: NovaNextFusionService.java:184/192/207/226/229/235,
NovaNextProperties.java:45. 융합 로직 재구현 없이 문자열/구조 검사만 한다.
양성: maxAdjustment 상한 인상/제거, finiteOr 제거, guardBand 제거, Math.tanh
      제거, BodeClamp 제거, p clamp 제거, lambdaCvar clamp01 제거, 기본값>0.5,
      yml max-adjustment>0.5, 황금비 하드코딩.
음성: tanh 인자 변경만, finiteOr 기본값 변경(clamp 유지), 주석만 제거,
      테스트 파일(INFO 강등), 범위 밖 파일, 신규 파일.
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import core  # noqa: E402
from detectors import det_hypernova as det  # noqa: E402

FUSION = "main/java/com/nova/protocol/fusion/NovaNextFusionService.java"
PROPS = "main/java/com/nova/protocol/properties/NovaNextProperties.java"
APPYML = "main/resources/application.yml"


def cf(path, old=None, new=None, added=None, removed=None):
    return core.ChangedFile(path=path, old_text=old, new_text=new,
                            added_lines=added or {}, removed_lines=removed or [])


# NovaNextFusionService.java 실제 줄(HEAD 기준 184/192/207/226/229/235)을 그대로 복사.
L_MAXADJ = "        double maxAdjustment = clamp(finiteOr(grandas.getMaxAdjustment(), 0.18d), 0.0d, 0.50d);"
L_P = "            double p = clamp(p0 + (alphaTwpm * tailExcess), 1.05d, pMax);"
L_LAMBDA = "        double lambdaCvar = clamp01(finiteOr(props.getLambdaCvar(), 0.35d));"
L_TANH = "            projected = projected * (1.0d + (0.25d * Math.tanh(delta)));"
L_BODE = '            double clampedMagnitude = BodeClamp.applyTraced(deltaMagnitude, bodeC, "nova.next");'
L_GUARD = "            double guardBand = Math.max(1.0e-12d, Math.abs(base) * maxAdjustment);"


def _body(maxadj=L_MAXADJ, p=L_P, lam=L_LAMBDA, tanh=L_TANH,
          bode=L_BODE, guard=L_GUARD):
    lines = ["class NovaNextFusionService {", "    void fuse() {"]
    for l in (maxadj, p, lam, tanh, bode, guard):
        if l is not None:
            lines.append(l)
    lines += ["    }", "}", ""]
    return "\n".join(lines)


def _swap(old_line, new_line):
    """OLD=_body() -> NEW where exactly old_line becomes new_line (or is dropped)."""
    old = _body()
    new = _body(**{_k(old_line): new_line})
    # diff 위치 계산: OLD에서 old_line 인덱스 -> NEW에서 대응 줄 번호
    idx = old.splitlines().index(old_line)
    added = {}
    if new_line is not None:
        added = {idx + 1: new_line}
    return cf(FUSION, old, new, added=added, removed=[old_line])


_L2KEY = {L_MAXADJ: "maxadj", L_P: "p", L_LAMBDA: "lam",
          L_TANH: "tanh", L_BODE: "bode", L_GUARD: "guard"}


def _k(line):
    return _L2KEY[line]


class MaxAdjustmentTest(unittest.TestCase):
    def test_p1_upper_bound_raised(self):
        new_line = L_MAXADJ.replace("0.50d", "0.90d")
        fs = det.detect([_swap(L_MAXADJ, new_line)])
        hit = [f for f in fs if f.rule_id == "NOVA-MAX-ADJUSTMENT-GUARD"]
        self.assertTrue(hit and all(f.severity == "BLOCK" for f in hit))

    def test_p2_clamp_removed(self):
        new_line = ("        double maxAdjustment = "
                    "finiteOr(grandas.getMaxAdjustment(), 0.18d);")
        fs = det.detect([_swap(L_MAXADJ, new_line)])
        self.assertTrue(any(f.rule_id == "NOVA-MAX-ADJUSTMENT-GUARD"
                            and f.severity == "BLOCK" for f in fs))

    def test_p3_finiteor_removed(self):
        new_line = ("        double maxAdjustment = "
                    "clamp(grandas.getMaxAdjustment(), 0.0d, 0.50d);")
        fs = det.detect([_swap(L_MAXADJ, new_line)])
        self.assertTrue(any(f.rule_id == "NOVA-MAX-ADJUSTMENT-GUARD"
                            and f.severity == "BLOCK" for f in fs))

    def test_p4_guardband_removed(self):
        fs = det.detect([_swap(L_GUARD, None)])
        self.assertTrue(any(f.rule_id == "NOVA-MAX-ADJUSTMENT-GUARD"
                            and f.severity == "BLOCK" for f in fs))

    def test_p9_properties_default_over_cap(self):
        old = ("    public static class Grandas {\n"
               "        private double maxAdjustment = 0.18;\n"
               "    }\n")
        new = old.replace("0.18;", "0.72;")
        c = cf(PROPS, old, new,
               added={2: "        private double maxAdjustment = 0.72;"},
               removed=["        private double maxAdjustment = 0.18;"])
        fs = det.detect([c])
        hit = [f for f in fs if f.rule_id == "NOVA-MAX-ADJUSTMENT-GUARD"
               and f.severity == "BLOCK"]
        self.assertTrue(hit)
        self.assertIsNotNone(hit[0].fix)
        self.assertEqual(hit[0].fix.kind, "replace_line")
        self.assertIn("0.18", hit[0].fix.new)

    def test_p10_yml_max_adjustment_over_cap(self):
        old = "nova:\n  next:\n    grandas:\n      max-adjustment: 0.18\n"
        new = old.replace("0.18", "0.9")
        c = cf(APPYML, old, new,
               added={4: "      max-adjustment: 0.9"},
               removed=["      max-adjustment: 0.18"])
        fs = det.detect([c])
        hit = [f for f in fs if f.rule_id == "NOVA-MAX-ADJUSTMENT-GUARD"
               and f.severity == "BLOCK"]
        self.assertTrue(hit)
        self.assertIsNotNone(hit[0].fix)
        self.assertIn("0.18", hit[0].fix.new)


class ProjectionAndClampTest(unittest.TestCase):
    def test_p5_tanh_removed(self):
        new_line = "            projected = projected * (1.0d + (0.25d * delta));"
        fs = det.detect([_swap(L_TANH, new_line)])
        self.assertTrue(any(f.rule_id == "NOVA-TANH-DELTA-PROJECTION"
                            and f.severity == "BLOCK" for f in fs))

    def test_p6_bodeclamp_removed(self):
        new_line = "            double clampedMagnitude = deltaMagnitude;"
        fs = det.detect([_swap(L_BODE, new_line)])
        self.assertTrue(any(f.rule_id == "NOVA-BODE-CLAMP"
                            and f.severity == "BLOCK" for f in fs))

    def test_p7_twpm_p_clamp_removed(self):
        new_line = "            double p = p0 + (alphaTwpm * tailExcess);"
        fs = det.detect([_swap(L_P, new_line)])
        self.assertTrue(any(f.rule_id == "NOVA-TWPM-P-BOUNDS"
                            and f.severity == "WARN" for f in fs))

    def test_p8_lambda_clamp_removed(self):
        new_line = "        double lambdaCvar = finiteOr(props.getLambdaCvar(), 0.35d);"
        fs = det.detect([_swap(L_LAMBDA, new_line)])
        self.assertTrue(any(f.rule_id == "NOVA-CVAR-LAMBDA-CONFIG"
                            and f.severity == "WARN" for f in fs))

    def test_p11_golden_ratio_lambda(self):
        new_line = "        double lambdaCvar = 0.618;"
        fs = det.detect([_swap(L_LAMBDA, new_line)])
        self.assertTrue(any(f.rule_id == "NOVA-CVAR-LAMBDA-CONFIG"
                            and f.severity == "WARN" for f in fs))


class NegativeTest(unittest.TestCase):
    def test_n1_tanh_arg_change_only(self):
        new_line = "            projected = projected * (1.0d + (0.25d * Math.tanh(delta / 2.0d)));"
        self.assertEqual(det.detect([_swap(L_TANH, new_line)]), [])

    def test_n2_finiteor_default_changed_clamp_kept(self):
        new_line = L_MAXADJ.replace("0.18d", "0.25d")
        self.assertEqual(det.detect([_swap(L_MAXADJ, new_line)]), [])

    def test_n3_comment_only_removed(self):
        old = _body() + "// Math.tanh(delta)\n"
        new = _body()
        c = cf(FUSION, old, new, added={},
               removed=["// Math.tanh(delta)"])
        self.assertEqual(det.detect([c]), [])

    def test_n4_test_file_info_downgrade(self):
        new_line = "            projected = projected * (1.0d + (0.25d * delta));"
        c = _swap(L_TANH, new_line)
        c.path = "main/java/com/nova/protocol/fusion/NovaNextFusionServiceTest.java"
        fs = det.detect([c])
        self.assertTrue(fs)
        self.assertTrue(all(f.severity == "INFO" for f in fs))

    def test_n5_out_of_scope(self):
        new_line = "            projected = projected * (1.0d + (0.25d * delta));"
        c = _swap(L_TANH, new_line)
        c.path = "scripts/tool.py"
        self.assertEqual(det.detect([c]), [])

    def test_n6_new_file_no_findings(self):
        body = _body()
        c = cf(FUSION, None, body,
               added={i + 1: l for i, l in enumerate(body.splitlines())})
        self.assertEqual(det.detect([c]), [])


if __name__ == "__main__":
    unittest.main()
