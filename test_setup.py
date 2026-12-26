import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json
import shutil
import setup_antigravity as s


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Path(tmp.name)/"bridge"
        self.app.mkdir()
        for file in ("workspace.py","gempt.py", "evidence.py", "git_audit.py", "config.example.toml", "GEMINI.md"):
            shutil.copy(s.APP/file, self.app)
        self.root = self.app.parent/"中文 空格"/"gempt-test"
        self.path = self.root/".agents"/"mcp_config.json"
        self.env = patch.dict("os.environ",HOME=tmp.name,USERPROFILE=tmp.name)
        self.env.start()
        self.addCleanup(self.env.stop)

    def install(self):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            s.setup(self.root,self.app)
        return log.getvalue()

    def test_probe_and_repeat(self):
        self.assertIn("Local MCP OK",self.install())
        self.assertNotIn("Updated:",self.install())
        self.assertFalse(list(self.root.rglob("*.bak")))

    def test_preserve(self):
        self.install()
        self.path.write_text('{"mcpServers":{"other":{"token":"SECRET"}},"extra":42}')
        rules=self.root/"GEMINI.md"
        rules.write_text("custom")
        self.assertNotIn("SECRET",self.install())
        obj=json.loads(self.path.read_bytes())
        self.assertEqual(obj["extra"],42)
        self.assertIn("other",obj["mcpServers"])
        self.assertTrue(rules.read_bytes().startswith(b"custom"))
        self.assertEqual(len(list(self.root.rglob("*.bak"))),2)
        self.assertNotIn("Updated:",self.install())

    def test_conflict(self):
        for invalid in (b"{",b'{"mcpServers":{"gempt":{}}}',b'{"x":1,"x":2}'):
            with self.assertRaises(ValueError):
                s.merge(invalid,{"command":"python"})

    def test_probe_failure(self):
        with patch.object(s,"probe",side_effect=ValueError("bad")):
            with self.assertRaises(ValueError):
                self.install()
        self.assertFalse(self.path.exists())

    def test_legacy(self):
        cfg = self.app/"config.toml"
        cfg.write_text('math=""\nwork=""\ndaily=20\nrounds=6\ntimeout=600\nchars=48000\n')
        self.install()
        self.assertIn(b'math_effort = "high"',cfg.read_bytes())
        self.assertEqual(len(list(self.app.glob("*.bak"))),1)

    def test_upgrade_rules(self):
        self.install()
        rules = self.root/"GEMINI.md"
        original=rules.read_bytes().split(b"<!-- gempt:evidence-v1 -->")[0].rstrip()
        rules.write_bytes(original)
        self.install()
        self.assertEqual(rules.read_bytes().count(b"<!-- gempt:evidence-v1 -->"),1)
        self.assertNotIn("Updated:",self.install())

    def test_upgrade_progress_rule(self):
        self.install()
        rules=self.root/"GEMINI.md"
        old=rules.read_bytes().split(b"<!-- gempt:brief-v1 -->")[0].rstrip()
        rules.write_bytes(old)
        self.install()
        self.assertEqual(rules.read_bytes().count(b"<!-- gempt:brief-v1 -->"),1)
        self.assertNotIn("Updated:",self.install())

    def test_upgrade_discussion_rule(self):
        self.install()
        rules=self.root/"GEMINI.md"
        original=rules.read_bytes().split(b"<!-- gempt:deliberate-v1 -->")[0].rstrip()
        rules.write_bytes(original)
        self.install()
        self.assertEqual(rules.read_bytes().count(b"<!-- gempt:evidence-v1 -->"),1)
        self.assertEqual(rules.read_bytes().count(b"<!-- gempt:deliberate-v1 -->"),1)
        self.assertNotIn("Updated:",self.install())
