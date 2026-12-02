"""test_det_secrets (D04): 추가-줄 하드코딩 비밀 탐지 RED->GREEN 픽스처.

가짜 비밀값은 런타임 문자열 결합으로만 만들어 이 파일 자체가 시크릿 가드의
리터럴 패턴에 걸리지 않게 한다(D4). 결합 조각 사이에 공백을 두어 패턴이
소스 텍스트를 자기 매칭하지 못하게 한다.
"""
import hashlib
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import core  # noqa: E402
from detectors import det_secrets as det  # noqa: E402


def cf(path, old=None, new=None, added=None, removed=None):
    return core.ChangedFile(path=path, old_text=old, new_text=new,
                            added_lines=added or {}, removed_lines=removed or [])


def _sha8(s):
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:8]


# 런타임 결합 가짜 비밀 — 소스에 완성형 리터럴이 남지 않는다.
SK = "sk-" + "A1b2" + "C3d4" * 5                       # openai 모양 24자
GHP = "ghp_" + "Z9y8" + "X7w6" * 4                     # github PAT 모양
AIZA = "AIza" + "Q1" + "w2" * 11                       # google ai 모양
JWT = "eyJ" + "aB1" * 6 + "." + "cD2" * 6 + "." + "eF3" * 4
PK = "-----BEGIN " + "RSA " + "PRIVATE KEY-----"
URL = "postgres://" + "svc" + ":" + "p9" + "q8" * 4 + "@db.local:5432/app"
BEARER = "Bearer " + "T0" + "k1" * 12
RT = "rt_" + "q7" + "w8" * 10                          # chatgpt refresh 모양
CLI_SECRET = "cs" + "_" + "L9" + "m8" * 10             # oauth client secret 모양
PW = "S3" + "cr" + "3t" + "Pw" + "9" + "Zx" + "8"      # 12자 비밀번호 모양
SYN = "sk-" + "abcdef" * 4                             # 알파벳 연속 synthetic


class PositiveBlockTest(unittest.TestCase):
    def test_p01_openai_key(self):
        c = cf("main/java/com/x/Cfg.java", "", "",
               {3: '    String key = "' + SK + '";'})
        fs = det.detect([c])
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].rule_id, "SECRET-HARDCODED-VALUE")
        self.assertEqual(fs[0].severity, "BLOCK")
        self.assertEqual(fs[0].file, "main/java/com/x/Cfg.java")
        self.assertEqual(fs[0].line, 3)

    def test_p02_bearer_header(self):
        c = cf("scripts/tool.py", "", "",
               {2: 'AUTH = "' + BEARER + '"'})
        fs = det.detect([c])
        self.assertTrue(any(f.rule_id == "SECRET-HARDCODED-VALUE"
                            and f.severity == "BLOCK" for f in fs))

    def test_p03_private_key_header(self):
        c = cf("main/java/com/x/Key.java", "", "", {5: PK})
        fs = det.detect([c])
        self.assertTrue(any(f.severity == "BLOCK" for f in fs))

    def test_p04_password_assignment(self):
        c = cf("configs/app.yml", "", "",
               {4: 'db.password: "' + PW + '"'})
        fs = det.detect([c])
        self.assertTrue(any(f.rule_id == "SECRET-HARDCODED-VALUE"
                            and f.severity == "BLOCK" for f in fs))

    def test_p05_oauth_client_secret(self):
        c = cf("scripts/oauth_client.py", "", "",
               {7: 'CLIENT_SECRET = "' + CLI_SECRET + '"'})
        fs = det.detect([c])
        self.assertTrue(any(f.severity == "BLOCK" for f in fs))

    def test_p06_url_credential(self):
        c = cf("configs/db.yaml", "", "",
               {9: 'url: "' + URL + '"'})
        fs = det.detect([c])
        self.assertTrue(any(f.severity == "BLOCK" for f in fs))

    def test_p07_github_and_google_keys(self):
        c = cf("scripts/cfg.py", "", "",
               {3: 'G = "' + GHP + '"', 4: 'H = "' + AIZA + '"'})
        fs = [f for f in det.detect([c]) if f.severity == "BLOCK"]
        self.assertGreaterEqual(len(fs), 2)

    def test_p08_jwt_and_refresh(self):
        c = cf("main/java/com/x/Tok.java", "", "",
               {2: 'String a = "' + JWT + '";', 3: 'String b = "' + RT + '";'})
        fs = [f for f in det.detect([c]) if f.severity == "BLOCK"]
        self.assertGreaterEqual(len(fs), 2)

    def test_p09_env_file_path_block(self):
        c = cf("main/resources/.env", None, "K=V", {1: "K=V"})
        fs = det.detect([c])
        self.assertTrue(any(f.rule_id == "SECRET-NO-SECRET-FILES"
                            and f.severity == "BLOCK" and f.line == 0
                            for f in fs))

    def test_p10_pem_path_block(self):
        c = cf("certs/server.pem", None, "x", {1: "x"})
        fs = det.detect([c])
        self.assertTrue(any(f.rule_id == "SECRET-NO-SECRET-FILES"
                            and f.severity == "BLOCK" for f in fs))


class InfoAndNegativeTest(unittest.TestCase):
    def test_n01_removed_lines_ignored(self):
        c = cf("main/java/com/x/Cfg.java", "", "", {},
               removed=['    String key = "' + SK + '";'])
        self.assertEqual(det.detect([c]), [])

    def test_n02_env_references_info(self):
        c = cf("main/java/com/x/Cfg.java", "", "", {
            3: '    String apiKey = System.getenv("OPENAI_API_KEY");',
            4: '    String token = "${TOKEN_VALUE}";',
            5: '    String url = "postgres://${DU}:${DP}@h/db";',
        })
        fs = det.detect([c])
        self.assertGreaterEqual(len(fs), 3)
        self.assertTrue(all(f.severity == "INFO" for f in fs))

    def test_n03_placeholder_info(self):
        c = cf("configs/app.yml", "", "",
               {4: 'password: "changeme' + '12345"'})
        fs = det.detect([c])
        self.assertTrue(all(f.severity == "INFO" for f in fs))
        self.assertGreaterEqual(len(fs), 1)

    def test_n04_fixture_dir_info(self):
        c = cf("src/test/java/com/x/KeyTest.java", "", "",
               {2: '    String k = "' + SK + '";'})
        fs = det.detect([c])
        self.assertGreaterEqual(len(fs), 1)
        self.assertTrue(all(f.severity == "INFO" for f in fs))

    def test_n05_clean_lines_no_findings(self):
        c = cf("main/java/com/x/Ok.java", "", "", {
            1: '    String s = "hello";',
            2: '    int x = 42;',
            3: '    logger.info("boot ok");',
        })
        self.assertEqual(det.detect([c]), [])

    def test_n06_message_masks_value(self):
        c = cf("scripts/tool.py", "", "",
               {2: 'KEY = "' + SK + '"'})
        fs = det.detect([c])
        self.assertGreaterEqual(len(fs), 1)
        for f in fs:
            self.assertNotIn(SK, f.message)
            self.assertNotIn(SK[4:], f.message)
            self.assertIn(_sha8(SK), f.message)
            self.assertIn("len=" + str(len(SK)), f.message)

    def test_n07_synthetic_info(self):
        c = cf("scripts/tool.py", "", "",
               {2: 'K = "' + SYN + '"'})
        fs = det.detect([c])
        self.assertTrue(all(f.severity == "INFO" for f in fs))
        self.assertGreaterEqual(len(fs), 1)

    def test_n08_dedup_same_token(self):
        c = cf("scripts/tool.py", "", "",
               {2: 'A = "' + SK + '"; B = "' + SK + '"'})
        fs = [f for f in det.detect([c])
              if f.rule_id == "SECRET-HARDCODED-VALUE"]
        self.assertEqual(len(fs), 1)

    def test_n09_expression_value_info(self):
        c = cf("main/java/com/x/Cfg.java", "", "",
               {3: '    String pwd = System.getProperty("x");'})
        fs = det.detect([c])
        self.assertTrue(all(f.severity == "INFO" for f in fs))
        self.assertGreaterEqual(len(fs), 1)

    def test_n10_env_template_not_blocked(self):
        c = cf(".env.example", None, "K=V", {1: "K=V"})
        fs = det.detect([c])
        self.assertFalse(any(f.rule_id == "SECRET-NO-SECRET-FILES"
                             and f.severity == "BLOCK" for f in fs))

    def test_n11_no_added_lines_no_findings(self):
        c = cf("scripts/tool.py", "old", "new", {}, ["x"])
        self.assertEqual(det.detect([c]), [])


if __name__ == "__main__":
    unittest.main()
