import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from gempt import FixedRoot, Project, rpc
import workspace as ws
from hub import Hub
from projects import Registry, scan
from setup_hub import install


class HubTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        self.a=self.base/"one"/"同名 app"
        self.b=self.base/"two"/"同名 app"
        self.cfg=dict(math="reason",work="code",daily=10,rounds=6,timeout=20,chars=48000)
        self.reg=Registry(self.base/"state")
        self.calls=[]
        def fake(root,model,role,prompt,*rest):
            self.calls.append((root,role,prompt))
            return "report for "+root.parent.name
        self.hub=Hub(self.cfg,self.reg,fake)
        for path in [self.a,self.b]:
            subprocess.run(["git","init","-q",str(path)],check=True)
        self.reg.add("alpha","矩阵计算",self.a,True)
        self.reg.add("beta","Android",self.b)
        self.alpha=self.select("矩阵计算")
        self.beta=self.select("beta")

    def call(self,name,**args):
        return self.hub.dispatch(name,args)

    def select(self,query):
        fields=self.call("select_project",query=query)
        return {k:fields[k] for k in ("project","binding")}

    def wait(self,selected,task="same"):
        for _ in range(100):
            rows=self.call("history",**selected,task=task)["result"]
            if rows and rows[-1]["state"]!="running":
                return rows
            time.sleep(.02)
        self.fail("Worker did not finish")

    def test_gemini_skill_example_through_rpc(self):
        skill=Path(__file__).parent/"skills"/"gempt-deliberate"/"SKILL.md"
        sample=skill.read_text(encoding="utf8").split("```json",1)[1].split("```",1)[0]
        params=dict(json.loads(sample),**self.beta)
        self.assertEqual(params["action"],"discuss")
        msg=dict(id=1,method="tools/call",params=dict(name="act",arguments=params))
        result=rpc(self.hub,msg)["result"]
        self.assertFalse(result["isError"],result)
        rows=self.wait(self.beta,params["task"])
        self.assertEqual(rows[-1]["state"],"discussion")
        self.assertEqual(self.calls[0][1],"discuss")
        self.assertIn(params["note"],self.calls[0][2])
        self.assertTrue(rpc(self.hub,msg)["result"]["isError"])
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.call("project_status",project="beta")["models"]["discuss"],"reason")

    def test_same_ids_and_decisions(self):
        for selected in (self.alpha,self.beta):
            self.call("act",**selected,task="same",version=0,action="math",note=selected["project"])
            self.wait(selected)
        self.call("act",**self.alpha,task="same",version=2,action="decide",note="alpha-only")
        self.call("act",**self.beta,task="same",version=2,action="math",note="another")
        self.wait(self.beta)
        self.assertEqual(self.calls[-1][0],self.b)
        self.assertNotIn("alpha-only",self.calls[-1][2])
        self.assertEqual(self.call("history",**self.alpha,task="same")["result"][-1]["note"],"alpha-only")
        self.assertEqual(self.call("project_status",project="alpha")["counts"],{"approved":1})
        self.assertEqual(self.call("project_status",project="beta")["counts"],{"discussion":1})

    def test_legacy_history_without_copy(self):
        p=Project(self.a,self.cfg,self.hub.run,self.reg.home)
        p.act("legacy",0,"math","first",False)
        p.act("legacy",2,"decide","keep me")
        hub=Hub(self.cfg,Registry(self.reg.home))
        rows=hub.dispatch("history",dict(**self.alpha,task="legacy"))["result"]
        self.assertEqual(rows[-1]["note"],"keep me")
        self.assertEqual(hub.dispatch("history",self.beta)["result"],[])

    def test_fixed_root_uses_registered_mxc_and_same_task(self):
        local=FixedRoot(self.a,self.cfg,self.hub.run,self.reg.home)
        local.act("same",0,"work","prior",False)
        with local.db() as db:
            ws.select_mxc(db,self.alpha["binding"],True)
        args=dict(task="same",version=2,action="work",note="continue")
        reply=rpc(local,dict(id=1,method="tools/call",params=dict(name="act",arguments=args)))["result"]
        self.assertFalse(reply["isError"],reply)
        self.assertEqual(json.loads(reply["content"][0]["text"])["seq"],3)
        rows=self.wait(self.alpha)
        self.assertEqual(rows[-1]["state"],"review")
        evidence=self.call("evidence",**self.alpha,task="same",seq=4)["result"]
        self.assertEqual(evidence["windows_sandbox"],"mxc")
        self.assertEqual(evidence["entrypoint"],"gempt")
        self.assertEqual(evidence["branch"],self.reg.resolve("alpha")["branch"])
        self.assertEqual(local.dispatch("evidence",dict(task="same",seq=4)),evidence)
        with self.assertRaisesRegex(ValueError,"Stale"):
            self.call("act",**self.alpha,**args)
        self.assertEqual(len(self.calls),2)
        self.assertFalse(self.call("history",**self.beta)["result"])

    def test_fixed_root_read_and_write_independent_per_branch(self):
        local=FixedRoot(self.a,self.cfg,self.hub.run,self.reg.home)
        with local.db() as db:
            ws.select_mxc(db,self.alpha["binding"],True,read=True)
        for role in ("math","discuss","work"):
            local.dispatch("act",dict(task=role,version=0,action=role,note="check"))
            seq=self.wait(self.alpha,role)[-1]["seq"]
            evidence=local.evidence(role,seq)
            self.assertEqual(evidence.get("windows_sandbox"),None if role=="work" else "mxc")
        subprocess.run(["git","-C",str(self.a),"symbolic-ref","HEAD","refs/heads/new"],check=True)
        local.dispatch("act",dict(task="other",version=0,action="math",note="check"))
        seq=self.wait(self.select("alpha"),"other")[-1]["seq"]
        self.assertNotIn("windows_sandbox",local.evidence("other",seq))

    def test_fixed_root_rejects_wrong_scope_and_stale_or_revoked_access(self):
        local=FixedRoot(self.a,self.cfg,self.hub.run,self.reg.home)
        args=dict(task="same",version=0,action="work",note="test")
        for extra in (dict(project="beta"),dict(binding="bad"),dict(session="native"),dict(fork_from="x")):
            with self.assertRaises(ValueError):
                local.dispatch("act",dict(args,**extra))
        with self.assertRaises(ValueError):
            local.dispatch("list_projects",{})
        self.reg.change("alpha","read-only")
        with self.assertRaisesRegex(ValueError,"Read-only"):
            local.dispatch("act",args)
        self.reg.change("alpha","remove")
        with self.assertRaisesRegex(ValueError,"Registration removed"):
            local.dispatch("act",args)
        self.reg.add("alpha","Alpha",self.a,stage=True)
        with self.assertRaisesRegex(ValueError,"Staged"):
            local.dispatch("act",args)
        self.assertFalse(self.calls)
        self.assertFalse(local.history())

    def test_fixed_root_no_registration_then_attached(self):
        root=self.base/"separate"/self.a.name
        subprocess.run(["git","init","-q",str(root)],check=True)
        local=FixedRoot(root,self.cfg,self.hub.run,self.reg.home)
        local.dispatch("act",dict(task="same",version=0,action="work",note="before"))
        for _ in range(200):
            if local.history("same")[-1]["state"]!="running":
                break
            time.sleep(.02)
        self.assertEqual(local.history("same")[-1]["state"],"review")
        self.assertEqual(self.calls[0][0],root.resolve())
        self.reg.add("new","New project",root)
        with self.assertRaisesRegex(ValueError,"Read-only"):
            local.dispatch("act",dict(task="same",version=2,action="work",note="after"))
        self.assertEqual(len(self.calls),1)

    def test_status_and_ambiguous(self):
        self.assertEqual(self.select("android"),self.beta)
        (self.a/"src").mkdir()
        self.assertEqual(self.select(str(self.a/"src")),self.alpha)
        for query in ("同名 app","未定义",str(self.a.parent)):
            with self.assertRaises(ValueError):
                self.select(query)
        with self.assertRaises(ValueError):
            self.call("history",project="alpha")
        with self.assertRaises(ValueError):
            self.call("history",project="alpha",binding=self.beta["binding"])

    def test_staged_only(self):
        self.reg.change("beta","remove")
        self.reg.add("beta","Android",self.b,stage=True)
        with self.assertRaises(ValueError):
            self.select("beta")
        with self.assertRaises(ValueError):
            self.call("register_project",project="beta",root=str(self.a),work=True)
        self.call("register_project",project="beta")
        self.assertEqual(self.reg.resolve("beta")["access"],"read-only")
        self.assertNotEqual(self.select("beta"),self.beta)

    def test_replaced_repository(self):
        self.b.rename(self.b.parent/"original")
        subprocess.run(["git","init","-q",str(self.b)],check=True)
        with self.assertRaises(ValueError):
            self.call("history",**self.beta)

    def test_branch_change(self):
        subprocess.run(["git","-C",str(self.a),"symbolic-ref","HEAD","refs/heads/switch-test"],check=True)
        with self.assertRaises(ValueError):
            self.call("history",**self.alpha)
        self.assertNotEqual(self.select("alpha"),self.alpha)

    def test_read_only_retry(self):
        def fail(*_):
            raise TimeoutError()
        p=Project(self.b,self.cfg,fail,self.reg.home)
        p.act("failed",0,"work","fail",False)
        with self.assertRaises(ValueError):
            self.call("act",**self.beta,task="failed",version=2,action="retry",note="not allowed")
        with self.assertRaises(ValueError):
            self.call("act",**self.beta,task="x",version=0,action="work",note="not allowed")
        self.assertFalse(self.calls)
        self.reg.change("beta","work")
        with self.assertRaises(ValueError):
            self.call("history",**self.beta)

    def test_inflight_immutable(self):
        gate=threading.Event()
        started=threading.Event()
        def worker(root,model,role,prompt,timeout,effort,record):
            started.set()
            if not gate.wait(5):
                raise TimeoutError()
            (root/"result.txt").write_text("42")
            record.update(exit_code=0,turn_completed=True,commands=[
                dict(exit_code=0,status="completed",output="42",command="test")])
            return "ok"
        self.hub.run=worker
        self.call("act",**self.alpha,task="same",version=0,action="work",note="sample")
        try:
            self.assertTrue(started.wait(3))
            self.select("Android")
            self.assertEqual(self.call("history",**self.beta)["result"],[])
        finally:
            gate.set()
            self.wait(self.alpha)
        self.assertFalse((self.b/"result.txt").exists())
        self.assertEqual(self.call("evidence",**self.alpha,task="same",seq=2)["result"]["files"][0]["path"],"result.txt")
        with self.assertRaises(ValueError):
            self.call("evidence",**self.beta,task="same",seq=2)
        out=self.call("act",**self.alpha,task="same",version=2,action="accept",note="ok",
                      command_index=0,artifact="result.txt")
        self.assertEqual(out["result"]["state"],"done")

    def test_no_arbitrary_paths(self):
        with self.assertRaises(ValueError):
            self.reg.add("folder","parent",self.a.parent)
        with self.assertRaises(ValueError):
            self.reg.add("duplicate","again",self.a)
        with self.assertRaises(ValueError):
            self.reg.add("alpha","矩阵计算",self.b)
        with self.assertRaises(ValueError):
            self.call("act",**self.alpha,task="x",action="work",version=0,note="test",background=False)

    def test_discover(self):
        gradle=self.a.parent/"new android"
        gradle.mkdir()
        (gradle/"settings.gradle.kts").touch()
        self.assertEqual({r["kind"] for r in scan(self.a.parent)},{"git","gradle-no-git"})
        self.assertEqual(len(self.call("list_projects")),2)

    def test_hub_progress_is_scoped_and_read_only(self):
        Project(self.a,self.cfg,self.hub.run,self.reg.home).act("demo",0,"math","question",False)
        self.assertEqual(self.call("history",**self.alpha,brief=True)["result"]["tasks"][0]["goal"],"question")
        self.assertFalse(self.call("history",**self.beta,brief=True)["result"]["tasks"])
        self.assertEqual(len(self.calls),1)
        with self.assertRaises(ValueError):
            self.call("history",project="alpha",binding=self.beta["binding"],brief=True)

    def test_rpc(self):
        args={"id":42,"method":"tools/call","params":{"name":"history","arguments":self.alpha}}
        self.assertFalse(rpc(self.hub,args)["result"]["isError"])
        args["params"]["arguments"]={}
        self.assertTrue(rpc(self.hub,args)["result"]["isError"])


class InstallerTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name).resolve()
        env=patch.dict(os.environ,HOME=str(self.home),USERPROFILE=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        self.base=self.home/"config"
        self.base.mkdir()
        self.cfg=self.base/"mcp_config.json"
        self.app=self.home/"app"
        self.app.mkdir()
        import shutil
        for name in ("hub.py","development.py","android_check.py","sandbox_check.py","desktop.py","onboarding.py","sessions.py","native.py","workspace.py","gempt.py","git_audit.py","evidence.py","projects.py","HUB_RULES.md"):
            shutil.copy(Path(__file__).parent/name,self.app/name)
        shutil.copy(Path(__file__).parent/"config.example.toml",self.app/"config.toml")
        shutil.copytree(Path(__file__).parent/"skills",self.app/"skills")
        self.skill=self.base/"skills"/"gempt-deliberate"/"SKILL.md"

    def setup_hub(self,remove=False):
        with contextlib.redirect_stdout(io.StringIO()) as log,patch("setup_hub.shutil.which",return_value="ok"):
            install(self.base,remove,self.app)
        return log.getvalue()

    def test_zero_bytes_and_repeat(self):
        self.cfg.touch()
        self.assertIn("0.7.0, 13 tools, act.session, discuss",self.setup_hub())
        self.assertIn("gempt-deliberate",self.skill.read_text(encoding="utf8"))
        self.assertNotIn("Updated:",self.setup_hub())
        self.assertEqual(len(list(self.base.glob("*.bak"))),1)

    def test_preserve_and_remove(self):
        obj={"mcpServers":{"gempt":{"command":"local"},"other":{"env":{"TOKEN":"SECRET"}}}}
        self.cfg.write_text(json.dumps(obj))
        self.assertNotIn("SECRET",self.setup_hub())
        self.assertIn("gempt_hub",json.loads(self.cfg.read_bytes())["mcpServers"])
        self.setup_hub(True)
        self.assertEqual(json.loads(self.cfg.read_bytes()),obj)
        self.assertFalse((self.base/"rules"/"gempt-hub.md").exists())
        self.assertFalse(self.skill.exists())

    def test_custom_skill_blocks_install_before_changes(self):
        self.skill.parent.mkdir(parents=True)
        self.skill.write_bytes(b"User skill")
        for remove in (False,True):
            with self.assertRaisesRegex(ValueError,"Different gempt-deliberate"):
                self.setup_hub(remove)
            self.assertEqual(self.skill.read_bytes(),b"User skill")
            self.assertFalse(self.cfg.exists())
            self.assertFalse((self.base/"rules").exists())

    def test_remove_keeps_neighbouring_skills(self):
        self.setup_hub()
        other=self.skill.with_name("local.md")
        other.write_bytes(b"user data")
        self.setup_hub(True)
        self.assertTrue(other.exists())
        self.assertFalse(self.skill.exists())

    def test_conflict(self):
        for s in ("{",'{"mcpServers":{"gempt_hub":{}}}'):
            self.cfg.write_text(s)
            with self.assertRaises(ValueError):
                self.setup_hub()
            self.assertEqual(self.cfg.read_text(),s)

    def test_cli_to_stdio_cross_process(self):
        git_root=self.home/"中文 repo"
        subprocess.run(["git","init","-q",str(git_root)],check=True)
        subprocess.run([sys.executable,"projects.py","add","demo",str(git_root),"--name","科研"],
                       capture_output=True,check=True)
        meta=Registry().resolve("demo")
        project=Project(git_root,{},home=self.home/".gempt")
        with project.db() as db:
            db.execute("INSERT INTO events(task,action,note,state) VALUES('legacy','accept','sample','done')")
        requests=[
            ("select_project",{"query":"科研"}),
            ("history",dict(project="demo",binding=meta["binding"],task="legacy")),
            ("act",dict(project="demo",binding=meta["binding"],task="unsafe",
                        version=0,action="work",note="refuse"))]
        wire="".join(json.dumps(dict(id=i,method="tools/call",params=dict(name=n,arguments=a),
                                     jsonrpc="2.0"))+"\n" for i,(n,a) in enumerate(requests))
        proc=subprocess.run([sys.executable,str(self.app/"hub.py"),"--config",str(self.app/"config.toml")],
                            input=wire.encode(),capture_output=True,check=True,timeout=15)
        replies=[json.loads(s)["result"] for s in proc.stdout.splitlines()]
        self.assertEqual(json.loads(replies[0]["content"][0]["text"])["binding"],meta["binding"])
        self.assertEqual(json.loads(replies[1]["content"][0]["text"])["result"][0]["state"],"done")
        self.assertTrue(replies[2]["isError"])
        self.assertEqual(project.history("unsafe"),[])

    def test_upgrade_rule_preserves_edits(self):
        rule=self.base/"rules"/"gempt-hub.md"
        rule.parent.mkdir()
        legacy=(self.app/"HUB_RULES.md").read_bytes().split(b"<!-- gempt-hub-native-v1 -->")[0].rstrip()
        rule.write_bytes(legacy)
        self.setup_hub()
        self.assertIn(b"gempt-hub-native-v1",rule.read_bytes())
        self.assertIn(b"gempt-hub-coordinator-v1",rule.read_bytes())
        self.assertEqual(len(list(rule.parent.glob("*.bak"))),1)
        rule.write_bytes(legacy+b"\nMy own changes")
        with self.assertRaises(ValueError):
            self.setup_hub()
        self.assertTrue(rule.read_bytes().endswith(b"My own changes"))

    def test_upgrade_first_preview_with_windows_line_endings(self):
        rule=self.base/"rules"/"gempt-hub.md"
        rule.parent.mkdir()
        current=(self.app/"HUB_RULES.md").read_bytes()
        preview=current.split(b"<!-- gempt-hub-coordinator-v1 -->")[0].rstrip()
        old=b"\xef\xbb\xbf"+b"\r\n".join(preview.splitlines())+b"\r\n"
        rule.write_bytes(old)
        self.setup_hub()
        self.assertEqual(rule.read_bytes(),current)
        self.assertEqual([p.read_bytes() for p in rule.parent.glob("*.bak")],[old])
        self.assertNotIn("Updated:",self.setup_hub())
        custom=old+b"Local rule\r\n"
        rule.write_bytes(custom)
        with self.assertRaises(ValueError):
            self.setup_hub()
        self.assertEqual(rule.read_bytes(),custom)
