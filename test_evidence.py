import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import evidence
from gempt import Project, rpc


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base/"workspace"
        self.root.mkdir()
        subprocess.run(["git","init","-q",str(self.root)],check=True)
        self.cfg = dict(math="reason",work="code",daily=10,rounds=5,timeout=20,chars=9000)
        self.project = Project(self.root,self.cfg,home=base/"db")

    def run_work(self, source):
        # Stand in for the Codex process only. Run real local Python, Git and SQLite.
        real = subprocess.run
        def invoke(cmd, **kw):
            if cmd[0] == "git":
                return real(cmd, **kw)
            self.assertIn('approval_policy="never"',cmd)
            self.assertIn("--json",cmd)
            self.assertEqual(cmd[cmd.index("-s")+1],"workspace-write")
            self.assertEqual(kw["cwd"],self.root.resolve())
            proc = real([sys.executable,"-c",source],cwd=kw["cwd"],capture_output=True)
            item = dict(type="command_execution",command="python -c test",
                        aggregated_output=(proc.stdout+proc.stderr).decode(errors="replace"),
                        status="failed" if proc.returncode else "completed",exit_code=proc.returncode)
            events = [dict(type="item.completed",item=item),dict(type="turn.completed")]
            Path(cmd[cmd.index("-o")+1]).write_text("success claimed")
            return subprocess.CompletedProcess(cmd,0,
                "\n".join(map(json.dumps,events)).encode(),b"token=secret-value")
        with patch("gempt.shutil.which",return_value="codex"),patch("gempt.subprocess.run",side_effect=invoke):
            result = self.project.act("trial",0,"work","test",False)
        self.assertEqual(result["state"],"review",result)
        self.seq = result["seq"]
        return self.project.evidence("trial",self.seq)

    def accept(self):
        return self.project.act("trial",self.seq,"accept","checked",
                                command_index=0,artifact="result.txt")

    def test_verified_accept(self):
        evidence_data = self.run_work('from pathlib import Path; Path("result.txt").write_text("42"); print(42)')
        self.assertEqual(evidence_data["commands"][0]["output"].strip(),"42")
        self.assertNotIn("secret-value",json.dumps(evidence_data))
        reply = rpc(self.project,dict(method="tools/call",id=1,params=dict(
            name="evidence",arguments=dict(task="trial",seq=self.seq))))
        self.assertFalse(reply["result"]["isError"])
        with self.assertRaises(ValueError):
            self.project.evidence("other",self.seq)
        self.assertEqual(self.accept()["state"],"done")

    def test_no_file(self):
        self.run_work('print("success")')
        with self.assertRaisesRegex(ValueError,"artifact"):
            self.accept()

    def test_dirty_artifact_and_tamper(self):
        file = self.root/"result.txt"
        file.write_text("old")
        record = self.run_work('from pathlib import Path; Path("result.txt").write_text("new"); print("done")')
        self.assertEqual(record["files"][0]["path"],"result.txt")
        file.write_text("modified")
        with self.assertRaisesRegex(ValueError,"artifact"):
            self.accept()

    def test_failed_command(self):
        self.run_work('from pathlib import Path; Path("result.txt").write_text("bad"); raise SystemExit(2)')
        with self.assertRaisesRegex(ValueError,"successful"):
            self.accept()
        self.assertEqual(self.project.history("trial")[-1]["state"],"review")

    def test_backend(self):
        cfg = self.root/"config.toml"
        cfg.write_text('[windows]\nsandbox="elevated"\n')
        self.assertEqual(evidence.sandbox_override(self.root),["-c",'windows.sandbox="elevated"'])
        cfg.write_text('[windows]\nsandbox="off"\n')
        with self.assertRaises(ValueError):
            evidence.sandbox_override(self.root)

    def test_failure_evidence(self):
        with patch("gempt.shutil.which",return_value="codex"),patch("gempt.subprocess.run",
             return_value=subprocess.CompletedProcess([],1,b"",b"approval request failed")):
            report=self.project.act("math",0,"math","test",False)
        record=self.project.evidence("math",report["seq"])
        self.assertEqual(report["state"],"failed")
        self.assertEqual(record["exit_code"],1)
        self.assertIn("approval request failed",record["stderr_tail"])

    def test_late_patch_blocks_accept(self):
        record = self.run_work('from pathlib import Path; Path("result.txt").write_text("new"); print("done")')
        events = [dict(type="item.completed",item=dict(type="command_execution",
                      aggregated_output="verified",status="completed",exit_code=0)),
                  dict(type="item.completed",item=dict(type="file_change",status="completed")),
                  dict(type="turn.completed")]
        evidence.collect(record,"\n".join(map(json.dumps,events)).encode(),b"",0)
        with self.assertRaisesRegex(ValueError,"last patch"):
            evidence.verify(self.root,record,0,"result.txt")

    def test_accept_via_rpc(self):
        self.run_work('from pathlib import Path; Path("result.txt").write_text("42"); print(42)')
        args = dict(task="trial",version=self.seq,action="accept",note="checked")
        msg = dict(method="tools/call",id=2,params=dict(name="act",arguments=args))
        self.assertTrue(rpc(self.project,msg)["result"]["isError"])
        args.update(command_index=0,artifact="result.txt")
        self.assertFalse(rpc(self.project,msg)["result"]["isError"])
        self.assertEqual(self.project.history("trial")[-1]["state"],"done")

    def test_probe_payload_and_cleanup(self):
        import check_worker
        import contextlib
        import io
        demo = self.root.parent/"gempt-test"
        demo.mkdir()
        (demo/".git").mkdir()
        real = subprocess.run
        def sandbox(cmd,**kw):
            self.assertIn('sandbox_mode="workspace-write"',cmd)
            self.assertEqual(cmd[1],"sandbox")
            return real(cmd[cmd.index("--")+1:],**kw)
        with patch("check_worker.shutil.which",return_value="codex"),patch("check_worker.subprocess.run",side_effect=sandbox),contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check_worker.check(demo),0)
        self.assertEqual(list(demo.glob("gempt-probe-*")),[])

    def test_timeout_no_accept(self):
        with patch("gempt.shutil.which",return_value="codex"),patch("gempt.subprocess.run",
                side_effect=subprocess.TimeoutExpired(["codex"],5,stderr=b"timeout")):
            result = self.project.act("trial",0,"work","test",False)
        self.assertEqual(result["state"],"failed")
        self.assertTrue(self.project.evidence("trial",result["seq"])["timeout"])

    def test_patch_only_failure_then_verified_creation_in_same_task(self):
        self.cfg["rounds"]=2
        src=self.root/"src with space"
        src.mkdir()
        artifact="src with space/module.py"
        events=[dict(type="item.completed",item=dict(type="command_execution",command="probe",
                     aggregated_output="probe ok",status="completed",exit_code=0)),
                dict(type="item.completed",item=dict(type="file_change",status="failed")),
                dict(type="turn.completed")]
        def fake(root,model,role,prompt,timeout,effort,record):
            if record["run_seq"]==1:
                with (src/"probe.tmp").open("x") as f:
                    f.write("probe")
                (src/"probe.tmp").unlink()
                evidence.collect(record,"\n".join(map(json.dumps,events)).encode(),b"",0)
                return "Failed to write file"
            self.assertIn("上一轮补丁失败",prompt)
            self.assertIn("明确拒绝访问",prompt)
            self.assertIn("独占创建",prompt)
            with (src/"module.py").open("x",encoding="utf-8") as f:
                f.write("assert 2 + 2 == 4\nprint('verified')\n")
            proc=subprocess.run([sys.executable,"-I","-B",artifact],cwd=root,capture_output=True,check=True)
            event=dict(type="item.completed",item=dict(type="command_execution",command="run check",
                       aggregated_output=proc.stdout.decode(),status="completed",exit_code=proc.returncode))
            evidence.collect(record,"\n".join(map(json.dumps,[event,events[-1]])).encode(),b"",0)
            return "ready"
        with patch.object(self.project,"run",side_effect=fake):
            first=self.project.act("new",0,"work","test",False)
            self.assertEqual(first["rounds_remaining"],1)
            self.assertTrue(self.project.evidence("new",first["seq"])["patch_failed"])
            with self.assertRaises(ValueError):
                self.project.act("new",first["seq"],"accept","check",command_index=0,artifact=artifact)
            second=self.project.act("new",first["seq"],"work","finish",False)
            self.assertEqual(second["state"],"review",second)
            self.assertEqual(second["rounds_remaining"],0)
            done=self.project.act("new",second["seq"],"accept","verified",command_index=0,artifact=artifact)
            self.assertEqual(done["state"],"done")
            self.assertTrue(self.project.evidence("new",first["seq"])["patch_failed"])
