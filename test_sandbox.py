import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import sandbox_check as check


class SandboxCheck(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        env=patch.dict(os.environ,CODEX_HOME=str(self.root))
        env.start()
        self.addCleanup(env.stop)

    def request(self,method,args):
        self.assertEqual(method,"command/exec")
        self.assertEqual(Path(args["cwd"]),self.root)
        self.assertEqual(args["sandboxPolicy"],check.policy("work"))
        self.assertFalse(args["sandboxPolicy"]["networkAccess"])
        self.assertEqual(args["sandboxPolicy"]["writableRoots"],[])
        command=args["command"]
        if "-I" in command:
            self.assertEqual(command[1:5],["-I","-S","-B","-c"])
        proc=subprocess.run(command,capture_output=True,cwd=self.root,timeout=8)
        return dict(exitCode=proc.returncode,stdout=proc.stdout.decode("utf8","replace"),
                    stderr=proc.stderr.decode("utf8","replace"))

    def test_fixed_commands_in_temp_dir(self):
        (self.root/"existing.txt").write_text("untouched")
        self.assertTrue(check.probe(self)["ok"])
        self.assertTrue(check.probe(self,write=True)["ok"])
        self.assertEqual(list(self.root.iterdir()),[self.root/"existing.txt"])
        self.assertEqual((self.root/"existing.txt").read_text(),"untouched")

    def test_no_clobber(self):
        target=self.root/"gempt-probe-fixed.tmp"
        target.write_text("prior data")
        with patch.object(check.secrets,"token_hex",return_value="fixed"):
            self.assertFalse(check.probe(self,write=True)["ok"])
        self.assertEqual(target.read_text(),"prior data")

    def test_new_log_bytes_only(self):
        folder=self.root/".sandbox"
        folder.mkdir()
        path=folder/"sandbox.2026-01-01.log"
        path.write_text("deny ACE failed on C:/Temp: error 32\n")
        def fail(*args):
            with path.open("a",encoding="utf8") as f:
                f.write("deny ACE failed on C:/private/user/.git: SetNamedSecurityInfoW failed: 5 secret=hidden\n")
            raise ValueError("helper_unknown_error: setup refresh had errors")
        with patch.object(self,"request",side_effect=fail):
            result=check.probe(self)
        self.assertFalse(result["ok"])
        self.assertIn("Git 元数据 (5)",result["hints"])
        for word in ("user","private","hidden","32","Temp","临时目录"):
            self.assertNotIn(word,json.dumps(result,ensure_ascii=False))

    def test_false_success_no_marker(self):
        with patch.object(self,"request",return_value=dict(exitCode=0,stdout="OK",stderr="")):
            self.assertFalse(check.probe(self)["ok"])
