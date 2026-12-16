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

    def test_target_checks_include_existing_nested_path_missing_and_nested_repo(self):
        from contextlib import nullcontext
        leaf=self.root/"资料"/"输出 1"
        leaf.mkdir(parents=True)
        (self.root/"sub"/".git").mkdir(parents=True)
        selected=check.folders(["资料","资料\\输出 1","missing","sub","资料"])
        with patch("native.isolated",return_value=nullcontext(self)):
            result=check.diagnose(self.root,lambda:None,selected)
        self.assertFalse(result["ok"])
        self.assertEqual([c["ok"] for c in result["checks"]],[True,True,True,False,False])
        self.assertFalse((self.root/"missing").exists())
        self.assertFalse(list(self.root.rglob("gempt-probe-*")))
        self.assertNotIn(str(self.root),str(result))

    def test_unsafe_folder_input(self):
        for value in (None,{},["a"]*7,"src",[None],[""],["/abs"],[".."],["C:src"],
                      ["\\\\server"],["src/../dir"],["src/.git"],["dir."],["dir/aux.txt"],
                      ["file:stream"],["a|b"],["bad\nname"],[".codex"],["x"*201]):
            with self.subTest(value=value),self.assertRaises(ValueError):
                check.folders(value)

    def test_link_component_never_probed(self):
        dest=self.root/"other"
        dest.mkdir()
        link=self.root/"alias"
        try:
            link.symlink_to(dest,target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertFalse(check.probe(self,True,"alias")["ok"])
        self.assertFalse(list(dest.iterdir()))

    def test_create_folder_failure_leaves_existing_directory_untouched(self):
        folder=self.root/"gempt-probe-fixed.tmp-dir"
        folder.mkdir()
        with patch.object(check.secrets,"token_hex",return_value="fixed"):
            result=check.probe(self,True)
        self.assertFalse(result["ok"])
        self.assertIn("创建子目录",result["hints"][0])
        self.assertEqual(list(self.root.iterdir()),[folder])

    def test_helper_cancellation_is_specific_and_redacted(self):
        for marker in ("orchestrator_helper_launch_canceled",
                       "ShellExecuteExW failed to launch setup helper: 1223"):
            hints=check.hints("secret path "+marker)
            self.assertEqual(hints,["沙箱设置助手启动已取消 (1223)"])
        self.assertEqual(check.hints("unrelated 1223"),[])
        self.assertNotIn("沙箱设置助手启动已取消 (1223)",
                         check.hints("ShellExecuteExW failed to launch setup helper: 12230"))

    def test_helper_nonzero_without_false_generic_exit(self):
        for line in ("orchestrator_helper_exit_nonzero","setup helper exited with status Some(1)"):
            self.assertEqual(check.hints(line),["沙箱设置助手异常退出"])
        for line in ("exited with status Some(1)","setup helper exited with status Some(0)"):
            self.assertFalse(check.hints(line))
