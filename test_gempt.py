import json
import sqlite3
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from gempt import Project, rpc

class Test(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base/"project"
        self.root.mkdir()
        self.cfg = dict(math="reason-a",work="code-b",daily=8,rounds=6,timeout=60,chars=48000)
        self.calls = []
        def fake(*args):
            self.calls.append(args)
            return "test report"
        self.p = Project(self.root,self.cfg,fake,self.base/"store")

    def act(self,action,note="note",task="ray"):
        events = self.p.history(task)
        return self.p.act(task,events[-1]["seq"] if events else 0,action,note,False)

    def test_discussion_is_independent_and_requires_decision(self):
        self.act("math",task="previous")
        self.act("decide","old recommendation",task="previous")
        self.cfg.update(discuss="critic-c",discuss_effort="medium")
        row=self.act("discuss","compare A and B")
        self.assertEqual(row["state"],"discussion")
        self.assertEqual(self.calls[-1][1:3],("critic-c","discuss"))
        self.assertEqual(self.calls[-1][5],"medium")
        self.assertNotIn("old recommendation",self.calls[-1][3])
        with self.assertRaises(ValueError):
            self.act("work")
        self.act("discuss","counterexample")
        self.assertIn("test report",self.calls[-1][3])
        self.act("decide","choose A")
        self.act("math","check assumptions")
        with self.assertRaises(ValueError):
            self.act("work")
        self.act("decide","choose B after review")
        self.assertEqual(self.act("work")["state"],"review")
        self.assertIn("choose B after review",self.calls[-1][3])
        self.assertEqual(self.act("discuss","revisit")["state"],"discussion")
        with self.assertRaises(ValueError):
            self.act("accept")

    def test_discuss_retry_and_budget(self):
        self.cfg.update(rounds=2,math_effort="high")
        with patch.object(self.p,"run",side_effect=ValueError("offline")):
            self.assertEqual(self.act("discuss")["state"],"failed")
        self.assertEqual(self.act("retry")["state"],"discussion")
        self.assertEqual(self.calls[-1][1:3],("reason-a","discuss"))
        self.assertEqual(self.calls[-1][5],"high")
        with self.assertRaisesRegex(ValueError,"Task limit"):
            self.act("discuss")

    def test_discuss_no_silent_model_change(self):
        self.cfg["discuss"]=""
        with self.assertRaisesRegex(ValueError,"model"):
            self.act("discuss")
        self.assertFalse(self.p.history())

    def test_flow(self):
        self.assertEqual(self.act("math")["state"],"discussion")
        with self.assertRaises(ValueError):
            self.act("work")
        self.act("math","check parallel case")
        self.act("decide","parallel means unknown")
        self.p = Project(self.root,self.cfg,self.p.run,self.base/"store")
        self.assertEqual(self.act("work")["state"],"review")
        self.assertEqual([a[1] for a in self.calls],["reason-a","reason-a","code-b"])
        self.assertIn("parallel means unknown",self.calls[-1][3])
        with self.assertRaisesRegex(ValueError,"Missing audit"):
            self.act("accept","passed 4 cases")
        self.act("work",task="other")
        self.assertIn("parallel means unknown",self.calls[-1][3])
        self.assertEqual(len(self.p.history()),2)

    def test_stale(self):
        self.act("work")
        with self.assertRaises(ValueError):
            self.p.act("ray",0,"work","duplicate")
        self.assertEqual(len(self.calls),1)

    def test_limits(self):
        self.cfg["daily"]=1
        self.act("math")
        with self.assertRaisesRegex(ValueError,"Daily"):
            self.act("math")

    def test_isolation(self):
        self.act("math")
        other=self.base/"second"
        other.mkdir()
        self.assertEqual(Project(other,self.cfg,self.p.run,self.base/"store").history(),[])

    def test_failure(self):
        with patch.object(self.p,"run",side_effect=TimeoutError()):
            self.assertEqual(self.act("math")["state"],"failed")
        self.assertEqual(self.act("retry")["state"],"discussion")

    def test_cli(self):
        self.p.run=__import__("gempt").execute
        def cli(cmd,**kw):
            self.assertIn('approval_policy="never"',cmd)
            self.assertEqual(cmd[cmd.index("-s")+1],"read-only")
            Path(cmd[cmd.index("-o")+1]).write_text("ok")
            return subprocess.CompletedProcess(cmd,0)
        with patch("gempt.shutil.which",return_value="codex"),patch("gempt.subprocess.run",side_effect=cli):
            self.assertEqual(self.act("math")["note"],"ok")

    def test_stdio(self):
        msgs = [{"id":i,"jsonrpc":"2.0","method":m} for i,m in enumerate(
            ["initialize","tools/list","tools/call"])]
        msgs[2]["params"]={"name":"history"}
        import os
        proc=subprocess.run([sys.executable,"gempt.py","--config","config.example.toml",
            "--root",str(self.root)],input="".join(json.dumps(m)+"\n" for m in msgs),
            env=dict(os.environ,HOME=str(self.base),USERPROFILE=str(self.base)),
            capture_output=True,text=True,check=True)
        replies=[json.loads(s)["result"] for s in proc.stdout.splitlines()]
        self.assertEqual(len(replies[1]["tools"]),3)
        self.assertFalse(replies[2]["isError"])

    def test_lock(self):
        import threading
        gate=threading.Event()
        def wait(*args):
            gate.wait(3)
            return "ok"
        self.p.run=wait
        self.p.act("one",0,"work","run")
        try:
            with self.assertRaisesRegex(ValueError,"busy"):
                self.p.act("two",0,"work","run")
            with self.assertRaisesRegex(ValueError,"Still running"):
                self.act("recover",task="one")
        finally:
            gate.set()
            import time
            for _ in range(50):
                if self.p.history("one")[-1]["state"]=="review":
                    break
                time.sleep(.01)
            self.assertEqual(self.p.history("one")[-1]["state"],"review")

    def test_missing_model(self):
        self.cfg["math"]=""
        with self.assertRaisesRegex(ValueError,"model"):
            self.act("math")
        self.assertEqual(self.p.history(),[])

    def test_effort_by_role(self):
        from gempt import execute
        import tomllib
        self.cfg.update(tomllib.loads(Path("config.example.toml").read_text(encoding="utf8")))
        self.cfg.update(discuss="critic-c",discuss_effort="medium")
        self.p.run = execute
        commands = []
        run = subprocess.run
        def cli(cmd, **kw):
            if cmd[0] == "git":
                return run(cmd, **kw)
            commands.append(cmd)
            Path(cmd[cmd.index("-o")+1]).write_text("ok")
            return subprocess.CompletedProcess(cmd, 0)
        with patch("gempt.shutil.which", return_value="codex"), patch("gempt.subprocess.run", side_effect=cli):
            self.act("discuss")
            self.act("math")
            self.act("decide")
            self.act("work")
        self.assertEqual(len(commands), 3)
        for cmd, role, sandbox in zip(commands, ("discuss","math","work"), ("read-only","read-only","workspace-write")):
            self.assertEqual(cmd[cmd.index("-s")+1], sandbox)
            self.assertEqual(cmd[cmd.index("-m")+1], self.cfg[role])
            self.assertEqual(cmd[cmd.index("-c")+1],
                             "model_reasoning_effort="+json.dumps(self.cfg[role+"_effort"]))
            self.assertEqual(cmd[-1], "-")

    def test_invalid_effort(self):
        self.cfg["math_effort"] = "high extra"
        with self.assertRaisesRegex(ValueError, "math_effort"):
            self.act("math")
        self.assertFalse(self.p.history())

    def test_db_commit_and_close(self):
        with self.p.db() as con:
            con.execute("CREATE TABLE probe (n INTEGER)")
            con.execute("INSERT INTO probe VALUES (1)")
        with self.assertRaises(sqlite3.ProgrammingError):
            con.execute("SELECT 1")
        with self.p.db() as check:
            self.assertEqual(check.execute("SELECT n FROM probe").fetchone()[0], 1)

    def test_db_rollback_and_close(self):
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with self.p.db() as con:
                con.execute("INSERT INTO events(task) VALUES ('discard')")
                raise RuntimeError("abort")
        with self.assertRaises(sqlite3.ProgrammingError):
            con.execute("SELECT 1")
        self.assertEqual(self.p.history("discard"), [])

    def test_history_budget_includes_failures_excludes_decision(self):
        with patch.object(self.p,"run",side_effect=ValueError("offline")):
            self.act("discuss")
            self.act("retry")
        self.act("retry")
        self.act("decide","choose")
        self.act("work")
        self.act("work")
        row=self.p.history("ray")[-1]
        self.assertEqual((row["seq"],row["rounds_used"],row["rounds_limit"],row["rounds_remaining"]),
                         (11,5,6,1))
        self.assertNotIn("上一轮补丁失败",self.calls[-1][3])
        self.assertEqual(self.act("math",task="unrelated")["rounds_remaining"],5)
        self.assertEqual(self.act("work")["rounds_remaining"],0)
        with self.assertRaisesRegex(ValueError,"Task limit"):
            self.act("work")
