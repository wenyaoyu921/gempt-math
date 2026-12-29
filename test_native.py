"""Protocol fixture runs a real child process, without an account or network."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from gempt import Project
from hub import Hub
import native
import console
from projects import Registry
import sessions


FAKE = r'''
import json,sys,pathlib,uuid,os,time
db=pathlib.Path(sys.argv[1])
def send(**msg):
    print(json.dumps(msg,ensure_ascii=False),flush=True)
for line in sys.stdin:
    req=json.loads(line)
    method=req.get("method")
    if "id" not in req:
        continue
    rid=req["id"]
    a=req["params"]
    mode=os.getenv("GEMPT_TEST_MODE","")
    threads=json.loads(db.read_text()) if db.exists() else {}
    if method=="initialize":
        out={"userAgent":"fake"}
    elif method=="test/echo":
        out=dict(text=a["text"],cwd=str(pathlib.Path.cwd()),utf8=sys.flags.utf8_mode)
    elif method=="config/read":
        out={"config":{}}
    elif method=="command/exec":
        policy=a["sandboxPolicy"]
        if policy["type"]=="readOnly":
            assert policy=={"type":"readOnly","networkAccess":False}
            assert "echo" in a["command"] or "/bin/echo" in a["command"]
            assert "-I" not in a["command"]
        else:
            assert policy["type"]=="workspaceWrite"
            if mode=="internet":
                assert policy["networkAccess"] and len(policy["writableRoots"])==2
            else:
                assert not policy["networkAccess"] and not policy["writableRoots"]
            assert mode!="require_read"
        assert pathlib.Path(a["cwd"]).samefile(".")
        if mode=="helper":
            send(id=rid,error=dict(message="helper_unknown_error: setup refresh had errors",code=-1))
            continue
        if mode=="sub_fail" and a["command"][-2]=="src":
            out=dict(exitCode=1,stdout="GEMPT:create:13",stderr="")
        elif mode=="file_fail" and "-I" in a["command"]:
            out=dict(exitCode=1,stdout="",stderr="CreateProcessAsUserW failed: 5")
        else:
            out=dict(exitCode=0,stdout=a["command"][-1],stderr="")
    elif method=="thread/name/set":
        assert a["threadId"] in threads and a["name"].startswith("GemPT · ")
        db.with_suffix(".named").write_text(a["name"],encoding="utf-8")
        out={}
    elif method=="thread/list":
        out={"data":list(threads.values())}
    elif method=="thread/read":
        if a["threadId"] not in threads or mode=="gone":
            send(id=rid,error={"message":"not found","code":-1})
            continue
        thread=threads[a["threadId"]]
        if mode=="moved":
            thread["cwd"]=str(db.parent)
        out=dict(thread=thread)
    elif method in ("thread/start","thread/resume","thread/fork"):
        assert a["approvalPolicy"]=="never"
        assert a.get("ephemeral",False)==False
        assert pathlib.Path(a["cwd"]).samefile(".")
        ident=a["threadId"] if method=="thread/resume" else str(uuid.uuid4())
        thread=dict(id=ident,ephemeral=False,modelProvider="openai",cwd=a["cwd"])
        if method=="thread/fork":
            thread["forkedFromId"]=a["threadId"]
        threads[ident]=thread
        db.write_text(json.dumps(threads))
        sandbox="readOnly" if a["sandbox"]=="read-only" else "workspaceWrite"
        if mode=="wrong":
            sandbox="dangerFullAccess"
        out=dict(model=a["model"],cwd=a["cwd"],modelProvider="openai",thread=thread,
                 approvalPolicy="never",sandbox={"type":sandbox})
    elif method=="turn/start":
        db.with_suffix(".sent").touch()
        if mode=="approval":
            send(method="item/commandExecution/requestApproval",id=123,params={})
            continue
        if mode=="timeout":
            time.sleep(10)
        assert a["threadId"]==ident and a["sandboxPolicy"]["type"]==sandbox
        assert a["approvalPolicy"]=="never"
        if mode=="internet" and sandbox=="workspaceWrite":
            assert a["sandboxPolicy"]["networkAccess"] is True
            assert a["sandboxPolicy"]["writableRoots"]==[str(db.parent/"cache"),os.environ["GRADLE_USER_HOME"]]
        else:
            assert not a["sandboxPolicy"]["networkAccess"] and not a["sandboxPolicy"].get("writableRoots")
        assert a["model"]==("reason" if sandbox=="readOnly" else "code")
        assert a["effort"]==("high" if sandbox=="readOnly" else "medium")
        tid=str(uuid.uuid4())
        db.with_suffix(".prompt").write_text(a["input"][0]["text"],encoding="utf8")
        if mode=="full":
            send(id=rid,result={"turn":{"id":tid}})
            send(method="turn/completed",params=dict(threadId=ident,turn=dict(id=tid,status="failed",
                error=dict(message="context full",codexErrorInfo="contextWindowExceeded"))))
            continue
        def item(kind,turn=tid,**data):
            send(method="item/completed",params=dict(threadId=ident,turnId=turn,item=dict(type=kind,**data)))
        def usage(turn,amount):
            send(method="thread/tokenUsage/updated",params=dict(threadId=ident,turnId=turn,
                tokenUsage={"total":{"inputTokens":500+amount,"cachedInputTokens":45,"outputTokens":80},
                            "last":{"inputTokens":amount,"cachedInputTokens":5,"outputTokens":20}}))
        usage(tid,30)
        item("agentMessage",text="interim",phase="commentary")
        send(id=rid,result={"turn":{"id":tid}})
        if sandbox=="workspaceWrite" and mode=="helper_exit":
            item("commandExecution",command="probe",status="failed",exitCode=-1,
                 aggregatedOutput="orchestrator_helper_exit_nonzero: setup helper exited with status Some(1)")
        elif sandbox=="workspaceWrite" and mode in ("cancel_helper","cancel_then_success"):
            for _ in range(2):
                item("commandExecution",command="probe",status="failed",exitCode=-1,
                     aggregatedOutput="orchestrator_helper_launch_canceled: ShellExecuteExW failed to launch setup helper: 1223")
            if mode=="cancel_then_success":
                item("commandExecution",command="check",aggregatedOutput="ok",status="completed",exitCode=0)
        elif sandbox=="workspaceWrite":
            pathlib.Path("artifact.txt").write_text("example")
            item("fileChange",status="completed")
            item("commandExecution",command="python verify.py",aggregatedOutput="42",status="completed",exitCode=0)
        usage(tid,70)
        usage(tid,70)
        usage("foreign",2000)
        item("agentMessage",phase="final_answer",text="L"*50000 if mode=="long" else "answer")
        item("agentMessage",turn="other",text="wrong answer")
        send(method="turn/completed",params=dict(threadId=ident,turn=dict(id=tid,status="completed")))
        continue
    else:
        raise RuntimeError(method)
    send(id=rid,result=out)
'''


class NativeTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base=Path(temp.name).resolve()
        self.root=base/"工作区 lab"
        subprocess.run(["git","init","-q",str(self.root)],check=True)
        self.reg=Registry(base/"home")
        self.reg.add("demo","Demo",self.root,True)
        self.cfg=dict(math="reason",work="code",math_effort="high",work_effort="medium",
                      daily=15,rounds=8,timeout=10,chars=48000)
        self.store=base/"store.json"
        self.hub=Hub(self.cfg,self.reg)
        self.p=Project(self.root,self.cfg,home=self.reg.home)
        self.servers=[]
        real=subprocess.Popen
        def spawn(cmd,*args,**kw):
            if len(cmd)>1 and cmd[1]=="app-server":
                self.servers.append(cmd)
                # Isolated Python ignores PYTHONUTF8. Match the UTF-8 JSONL wire on Windows.
                return real([sys.executable,"-I","-X","utf8","-u","-c",FAKE,str(self.store)],*args,**kw)
            return real(cmd,*args,**kw)
        mock=patch("native.subprocess.Popen",side_effect=spawn)
        mock.start()
        self.addCleanup(mock.stop)
        lookup=patch("native.shutil.which",return_value="codex")
        lookup.start()
        self.addCleanup(lookup.stop)

    def call(self,name,**params):
        binding=self.reg.resolve("demo")["binding"]
        return self.hub.dispatch(name,dict(project="demo",binding=binding,**params))

    def act(self,action,task="test",**kw):
        history=self.p.history(task)
        result=self.call("act",task=task,version=history[-1]["seq"] if history else 0,
                         action=action,note="test",**kw)["result"]
        if result["state"]!="running":
            return result
        limit=time.monotonic()+15
        while time.monotonic()<limit:
            row=self.p.history(task)[-1]
            if row["state"]!="running":
                return row
            time.sleep(.02)
        self.fail("timeout")

    def report(self,action,task="test",**kw):
        row=self.act(action,task,**kw)
        self.assertEqual(row["note"],"answer")
        return self.p.evidence(task,row["seq"])

    def test_development_only_work_and_revoke_while_resuming(self):
        base=self.root.parent
        cache=base/"cache"
        cache.mkdir()
        def set_dev(enabled):
            old=console.api(self.reg,self.cfg,dict(action="snapshot",project="demo"))
            return console.api(self.reg,self.cfg,dict(action="development",project="demo",
                binding=old["meta"]["binding"],previous=old["development"],
                options=dict(network=enabled,gradle=enabled,roots=[str(cache)] if enabled else [])))
        with patch.dict(os.environ,HOME=str(base),USERPROFILE=str(base)):
            self.assertTrue(set_dev(True)["development"]["network"])
            with patch.dict(os.environ,GEMPT_TEST_MODE="internet"):
                read=self.report("math",task="separate",session="native")
                self.assertNotIn("development",read)
                first=self.report("work",session="native")
                self.assertEqual(first["development"],dict(network=True,extra_count=1,gradle=True))
                self.assertNotIn(str(cache),json.dumps(first))
            set_dev(False)
            second=self.report("work")
            self.assertEqual(first["thread_id"],second["thread_id"])
            self.assertFalse(second["development"]["network"])

    def test_long_native_report_hub_and_console(self):
        with patch.dict(os.environ,GEMPT_TEST_MODE="long"):
            row=self.act("math",session="native")
        self.assertEqual(row["state"],"discussion")
        self.assertTrue(row["preview"])
        seq=row["seq"]
        last=self.call("history",task="test",report_seq=seq,offset=49000)["result"]
        self.assertEqual(last["text"],"L"*1000)
        self.assertIsNone(last["next_offset"])
        args=dict(project="demo",task="test",binding=self.reg.resolve("demo")["binding"])
        snap=console.api(self.reg,self.cfg,dict(args,action="snapshot"))
        self.assertTrue(snap["timeline"][0]["audit"]["paged"])
        args.update(action="report",report_seq=seq)
        self.assertEqual(console.api(self.reg,self.cfg,args)["text"],"L"*50000)
        for bad in (dict(binding="stale"),dict(task="wrong"),dict(report_seq=seq-1)):
            with self.assertRaises(ValueError):
                console.api(self.reg,self.cfg,dict(args,**bad))

    def test_utf8_mock_round_trip(self):
        prompt="核查矩阵的谱半径 ρ，保留符号 🧮"
        with native.isolated(self.root,10) as client:
            reply=client.request("test/echo",dict(text=prompt))
        self.assertTrue(Path(reply["cwd"]).samefile(self.root))
        self.assertEqual(reply["text"],prompt)
        self.assertEqual(reply["utf8"],1,"Mock must use UTF-8 even on non-UTF-8 hosts")

    def test_discuss_native_readonly_and_separate(self):
        self.reg.change("demo","read-only")
        start=self.report("discuss",session="native")
        self.assertEqual(start["sandbox"],"read-only")
        self.assertEqual(start["session_op"],"start")
        self.hub=Hub(self.cfg,Registry(self.reg.home))
        math=self.report("math")
        self.assertNotEqual(math["thread_id"],start["thread_id"])
        again=self.report("discuss")
        self.assertEqual(again["session_op"],"resume")
        self.assertEqual(again["thread_id"],start["thread_id"])
        self.assertNotEqual(again["turn_id"],start["turn_id"])
        self.assertEqual({s["role"] for s in self.call("list_sessions")["sessions"]},{"discuss","math"})
        self.act("decide")
        with self.assertRaisesRegex(ValueError,"Read-only"):
            self.act("work")
        self.assertFalse((self.root/"artifact.txt").exists())

    def test_queued_native_turn_usage_and_binding(self):
        added=self.call("queue",op="add",task="queued",version=0,role="discuss",
                        note="neutral",session="native")
        self.assertFalse(self.store.exists())
        self.call("queue",op="run",id=added["id"])
        for _ in range(400):
            row=self.p.history("queued")[-1]
            if row["state"]!="running":
                break
            time.sleep(.02)
        self.assertEqual(row["state"],"discussion")
        record=self.p.evidence("queued",row["seq"])
        self.assertEqual(record["usage"],dict(input=70,cached=5,output=20,total=90))
        self.assertEqual(record["session_op"],"start")
        self.assertEqual(record["role"],"discuss")
        self.assertEqual(self.report("discuss","queued")["thread_id"],record["thread_id"])

    def select_main(self,selection,previous=None):
        if previous is None:
            previous=self.status()["project_thread"]
        return console.api(self.reg,self.cfg,dict(action="project_thread",project="demo",
            binding=self.reg.resolve("demo")["binding"],selection=selection,previous=previous))

    def test_main_reuses_across_roles_models_tasks_and_restart(self):
        self.assertEqual(self.select_main("new")["project_thread"]["mode"],"new")
        self.assertFalse(self.store.exists())
        start=self.report("discuss",task="one")
        self.assertTrue(self.store.with_suffix(".named").exists())
        self.hub=Hub(self.cfg,Registry(self.reg.home))
        again=self.report("math",task="one",session="native")
        self.act("decide",task="one")
        write=self.report("work",task="one")
        self.assertEqual(self.act("accept",task="one",command_index=0,artifact="artifact.txt")["state"],"done")
        different=self.report("math",task="two")
        self.assertEqual(len(json.loads(self.store.read_text())),1)
        for row in (again,write,different):
            self.assertEqual(row["thread_id"],start["thread_id"])
            self.assertEqual(row["session_op"],"resume")
            self.assertNotEqual(row["turn_id"],start["turn_id"])
        self.assertEqual(write["sandbox"],"workspace-write")
        self.assertEqual(different["sandbox"],"read-only")
        self.assertEqual(different["model"],"reason")
        self.assertEqual(write["model"],"code")
        self.assertEqual(self.p.history("one")[-1]["state"],"done")
        self.assertEqual(self.p.history("two")[-1]["rounds_used"],1)
        self.assertEqual(self.status()["project_thread"]["thread_id"],start["thread_id"])

    def test_main_reuse_picked_existing_and_stop_when_gone(self):
        one=self.report("math",task="a",session="native")
        two=self.report("work",task="b",session="native")
        opts=console.api(self.reg,self.cfg,dict(action="thread_choices",project="demo",
                         binding=self.reg.resolve("demo")["binding"]))
        self.assertEqual(set(opts),{one["thread_id"],two["thread_id"]})
        with self.assertRaises(ValueError):
            self.select_main("8"*32)
        self.select_main(one["thread_id"])
        self.assertEqual(self.report("discuss",task="c")["thread_id"],one["thread_id"])
        self.assertFalse(self.store.with_suffix(".named").exists())
        with patch.dict(os.environ,GEMPT_TEST_MODE="gone"):
            self.assertEqual(self.act("work",task="gone")["state"],"failed")
        self.assertEqual(len(json.loads(self.store.read_text())),2)
        self.assertEqual(self.status()["project_thread"]["thread_id"],one["thread_id"])
        self.select_main("off")
        self.assertIsNone(sessions.choose(self.p,self.reg.resolve("demo")["branch"],"a","math",None,None))

    def test_reuse_per_role_and_temporary_override(self):
        self.select_main("roles")
        ids=set()
        for role in ("math","discuss","work"):
            a=self.report(role,task=role+"1")
            b=self.report(role,task=role+"2",session="native")
            self.assertEqual(a["thread_id"],b["thread_id"])
            self.assertEqual(a["thread_scope"],"role")
            ids.add(a["thread_id"])
        self.assertEqual(len(ids),3)
        self.hub.run=lambda *a:"answer"
        self.assertNotIn("thread_id",self.report("math",task="independent",session="temporary"))
        self.assertEqual(len(json.loads(self.store.read_text())),3)

    def test_main_binding_and_project_permissions(self):
        before=self.status()["project_thread"]
        self.select_main("new")
        with self.assertRaises(ValueError):
            self.select_main("roles",previous=before)
        original=self.report("math")
        subprocess.run(["git","-C",str(self.root),"symbolic-ref","HEAD","refs/heads/next"],check=True)
        self.assertEqual(self.status()["project_thread"]["mode"],"off")
        with self.assertRaises(ValueError):
            self.select_main(original["thread_id"])
        self.reg.change("demo","read-only")
        self.select_main("new")
        with self.assertRaises(ValueError):
            self.act("work",task="blocked")
        self.assertEqual(self.report("math",task="different")["sandbox"],"read-only")

    def test_main_keeps_id_on_preflight_failure_and_stops_after_unknown_start(self):
        self.select_main("new")
        with patch("sandbox_check.WINDOWS",True),patch.dict(os.environ,GEMPT_TEST_MODE="helper"):
            self.assertEqual(self.act("work")["state"],"failed")
        ident=self.status()["project_thread"]["thread_id"]
        self.assertEqual(self.report("retry")["thread_id"],ident)
        self.select_main("new")
        with patch.dict(os.environ,GEMPT_TEST_MODE="wrong"):
            self.assertEqual(self.act("math","bad")["state"],"failed")
        self.assertEqual(self.status()["project_thread"]["mode"],"starting")
        self.assertIn("创建中断",self.act("retry","bad")["note"])
        self.assertEqual(len(json.loads(self.store.read_text())),2)

    def test_fixed_service_uses_project_conversation_when_enabled(self):
        from gempt import FixedRoot
        self.select_main("new")
        original=self.report("discuss",task="first")
        local=FixedRoot(self.root,self.cfg,home=self.reg.home)
        self.assertEqual(local.dispatch("act",dict(action="math",task="second",version=0,note="test"))["state"],"running")
        for _ in range(400):
            row=self.p.history("second")[-1]
            if row["state"]!="running":
                break
            time.sleep(.02)
        self.assertEqual(row["state"],"discussion")
        self.assertEqual(self.p.evidence("second",row["seq"])["thread_id"],original["thread_id"])

    def test_display_name_keeps_binding_and_renames_on_next_turn(self):
        self.select_main("new")
        first=self.report("math")
        meta=self.reg.resolve("demo")
        args=dict(project="demo",binding=meta["binding"],op="name",previous_name="Demo",name="测试计算")
        result=self.hub.dispatch("conversation",args)
        self.assertEqual(result["name"],"测试计算")
        self.assertEqual(self.reg.resolve("测试计算")["binding"],meta["binding"])
        self.assertEqual(self.p.history("test")[-1]["seq"],first["report_seq"])
        with self.assertRaises(ValueError):
            self.hub.dispatch("conversation",args)
        second=self.report("math")
        self.assertEqual(second["thread_id"],first["thread_id"])
        self.assertIn("测试计算",self.store.with_suffix(".named").read_text(encoding="utf8"))
        self.assertFalse(self.status()["project_thread"]["rename_pending"])

    def test_handoff_after_confirmed_context_problem(self):
        self.select_main("new")
        first=self.report("math")
        args=dict(op="handoff",reason="context_limit",summary="固定精度，继续核对边界条件",source_seq=first["report_seq"])
        with self.assertRaises(ValueError):
            self.call("conversation",**args)
        with patch.dict(os.environ,GEMPT_TEST_MODE="full"):
            row=self.act("math")
        self.assertEqual(row["state"],"failed")
        with self.assertRaises(ValueError):
            self.call("conversation",**args)
        args["source_seq"]=row["seq"]
        self.assertFalse(self.call("conversation",**args)["dispatched"])
        self.assertEqual(len(json.loads(self.store.read_text())),1)
        self.assertEqual(self.p.history("test")[-1]["seq"],row["seq"])
        with self.assertRaises(ValueError):
            self.call("conversation",**args)
        second=self.report("retry")
        self.assertEqual(second["handoff_seq"],row["seq"])
        self.assertNotEqual(first["thread_id"],second["thread_id"])
        self.assertIn(args["summary"],self.store.with_suffix(".prompt").read_text(encoding="utf8"))
        self.assertEqual(self.report("math")["thread_id"],second["thread_id"])
        self.assertNotIn(args["summary"],self.store.with_suffix(".prompt").read_text(encoding="utf8"))

    def test_handoff_scoped_to_role_and_rejects_secret(self):
        self.select_main("roles")
        first=self.report("math")
        other=self.report("discuss","other")
        with self.assertRaises(ValueError):
            self.call("conversation",op="handoff",source_seq=first["report_seq"],
                      reason="context_loss",summary="password=do-not-store")
        self.call("conversation",op="handoff",source_seq=first["report_seq"],
                  reason="context_loss",summary="keep the constraint")
        self.assertEqual(self.report("discuss","other")["thread_id"],other["thread_id"])
        self.assertNotIn("keep the constraint",self.store.with_suffix(".prompt").read_text(encoding="utf8"))
        self.assertNotEqual(self.report("math")["thread_id"],first["thread_id"])

    def test_restart_and_roles(self):
        one=self.report("math",session="native")
        self.hub=Hub(self.cfg,Registry(self.reg.home))
        two=self.report("math")
        self.assertEqual(two["session_op"],"resume")
        self.assertEqual(one["thread_id"],two["thread_id"])
        self.assertNotEqual(one["turn_id"],two["turn_id"])
        self.act("decide")
        code=self.report("work")
        self.assertNotEqual(code["thread_id"],one["thread_id"])
        self.assertEqual(code["commands"][0]["output"],"42")
        self.assertEqual(len(self.call("list_sessions")["sessions"]),2)
        self.assertEqual(self.act("accept",command_index=0,artifact="artifact.txt")["state"],"done")

    def test_explicit_fork(self):
        one=self.report("math",session="native")
        two=self.report("math","other",session="fork",fork_from=one["thread_id"])
        self.assertNotEqual(two["thread_id"],one["thread_id"])
        self.assertEqual(two["forked_from"],one["thread_id"])
        three=self.report("math","other",session="fresh")
        self.assertNotEqual(three["thread_id"],two["thread_id"])

    def test_failure_does_not_fallback(self):
        first=self.report("math",session="native")
        self.store.with_suffix(".sent").unlink()
        with patch.dict(os.environ,GEMPT_TEST_MODE="gone"):
            self.assertEqual(self.act("math")["state"],"failed")
        self.assertFalse(self.store.with_suffix(".sent").exists())
        self.assertEqual(self.report("retry")["thread_id"],first["thread_id"])

    def test_blacklisted_thread(self):
        self.report("math",session="native")
        self.store.with_suffix(".sent").unlink()
        with patch.dict(os.environ,GEMPT_TEST_MODE="moved"):
            self.assertEqual(self.act("math")["state"],"failed")
        self.assertFalse(self.store.with_suffix(".sent").exists())

    def test_sandbox_mismatch_no_prompt(self):
        with patch.dict(os.environ,GEMPT_TEST_MODE="wrong"):
            self.assertEqual(self.act("math",session="native")["state"],"failed")
        self.assertFalse(self.store.with_suffix(".sent").exists())

    def test_decline_approval(self):
        with patch.dict(os.environ,GEMPT_TEST_MODE="approval"):
            self.assertIn("No permission granted",self.act("math",session="native")["note"])

    def test_external_permission_is_scoped_and_single_use(self):
        with native.isolated(self.root,10) as client:
            source=client.open("start",None,"reason","math")
            self.assertEqual(client.candidates()[0]["thread"],source)
        sessions.permit(self.p,self.reg.resolve("demo")["branch"],"test","math",source)
        self.assertFalse(sessions.permitted(self.p,"other","test","math",source))
        self.assertEqual(self.report("math",session="fork",fork_from=source)["forked_from"],source)
        self.assertFalse(sessions.permitted(self.p,self.reg.resolve("demo")["branch"],"test","math",source))

    def test_wrong_role_fork_refused(self):
        item=self.report("math",session="native")
        self.assertEqual(self.act("work","other",session="fork",fork_from=item["thread_id"])["state"],"failed")

    def test_timeout(self):
        self.cfg["timeout"]=1
        with patch.dict(os.environ,GEMPT_TEST_MODE="timeout"):
            self.assertEqual(self.act("math",session="native")["state"],"failed")

    def test_read_only_unchanged(self):
        self.reg.change("demo","read-only")
        with self.assertRaises(ValueError):
            self.act("work",session="native")
        self.assertEqual(self.call("list_sessions")["sessions"],[])

    def test_list_filtered_current_branch(self):
        self.report("math",session="native")
        subprocess.run(["git","-C",str(self.root),"symbolic-ref","HEAD","refs/heads/different"],
                       check=True)
        self.assertEqual(self.call("list_sessions")["sessions"],[])

    def test_temporary_does_not_detach(self):
        one=self.report("math",session="native")
        self.hub.run=lambda *args:"answer"
        second=self.report("math",session="temporary")
        self.assertNotIn("thread_id",second)
        self.assertEqual(self.report("math")["thread_id"],one["thread_id"])

    def test_fork_failure_retry_no_temporary_fallback(self):
        self.hub.run=lambda *args:self.fail("unexpected CLI call")
        self.assertEqual(self.act("math",session="fork",fork_from="1"*32)["state"],"failed")
        self.assertIn("No recoverable", self.act("retry")["note"])


    def test_sandbox_self_test_does_not_dispatch_or_open_thread(self):
        args=dict(action="sandbox_check",project="demo",binding=self.reg.resolve("demo")["binding"])
        def check(**params):
            return console.api(self.reg,self.cfg,dict(args,**params))
        self.assertTrue(check()["ok"])
        self.assertEqual([c["folder"] for c in check(folders=["src","src/test"])["checks"]],
                         [".","src","src/test"])
        with self.assertRaises(ValueError):
            check(folders=["src/../outside"])
        with patch.dict(os.environ,GEMPT_TEST_MODE="helper"):
            result=check()
            self.assertEqual(result["stage"],"process")
            self.assertFalse(result["ok"])
        with patch.dict(os.environ,GEMPT_TEST_MODE="file_fail"):
            result=check()
            self.assertEqual(result["stage"],"file")
            self.assertIn("进程启动 (5)",result["hints"])
        with self.assertRaises(ValueError):
            check(command=["ignored"])
        with self.assertRaises(ValueError):
            check(binding="stale")
        self.reg.change("demo","read-only")
        with self.assertRaises(ValueError):
            check(binding=self.reg.resolve("demo")["binding"])
        self.assertEqual(self.p.history(),[])
        self.assertFalse(self.store.exists())
        self.assertFalse(self.store.with_suffix(".sent").exists())

    def read_check(self,**args):
        return console.api(self.reg,self.cfg,dict(dict(action="read_check",project="demo",
            binding=self.reg.resolve("demo")["binding"]),**args))

    def status(self):
        return self.hub.dispatch("project_status",dict(project="demo"))

    def test_read_only_registration_fixed_check_and_separate_overrides(self):
        self.reg.change("demo","read-only")
        with patch("sandbox_check.WINDOWS",True),patch.dict(os.environ,GEMPT_TEST_MODE="require_read"):
            for bad in (dict(folders=[]),dict(command=["echo"]),dict(binding="wrong"),dict(mode="no")):
                with self.assertRaises(ValueError):
                    self.read_check(**bad)
            result=self.read_check(mode="mxc")
            self.assertTrue(result["ok"] and result["mxc"])
            self.assertNotIn("checks",result)
            self.assertFalse(self.store.exists())
            self.assertEqual(self.p.history(),[])
            status=self.status()
            self.assertEqual(status["access"],"read-only")
            self.assertIsNone(status["work_sandbox_override"])
            self.assertIsNone(status["last_write_check"])
            self.assertEqual(status["read_sandbox_override"],"mxc")
            self.assertEqual(status["last_read_check"]["after_seq"],0)
            self.assertEqual(status["last_read_check"]["tested_override"],"mxc")
            self.assertTrue(self.read_check()["tested_mxc"])
            self.assertFalse(self.read_check(mode="default")["mxc"])
            self.assertIsNone(self.status()["read_sandbox_override"])

    def test_read_failure_before_turn_then_resume(self):
        with patch("sandbox_check.WINDOWS",True):
            with patch.dict(os.environ,GEMPT_TEST_MODE="helper"):
                self.assertFalse(self.read_check(mode="mxc")["mxc"])
                self.assertIsNone(self.status()["read_sandbox_override"])
                self.assertIn("沙箱初始化",self.status()["last_read_check"]["hints"])
            self.assertTrue(self.read_check(mode="mxc")["ok"])
            with patch.dict(os.environ,GEMPT_TEST_MODE="helper"):
                row=self.act("math",session="native")
                self.assertEqual(row["state"],"failed")
                self.assertIn("只读自检",row["note"])
                self.assertFalse(self.store.with_suffix(".sent").exists())
                blocked=self.p.evidence("test",row["seq"])
                self.assertFalse(blocked["preflight"]["ok"])
            self.assertEqual(self.read_check()["last_read_check"]["after_seq"],row["seq"])
            resumed=self.report("retry")
            self.assertEqual(resumed["thread_id"],blocked["thread_id"])
            self.assertEqual(resumed["sandbox"],"read-only")
            self.assertTrue(resumed["preflight"]["ok"])

    def test_native_read_backend_scope(self):
        with patch("sandbox_check.WINDOWS",True):
            self.assertTrue(self.read_check(mode="mxc")["ok"])
            for role in ("discuss","math"):
                with patch.dict(os.environ,GEMPT_TEST_MODE="require_read"):
                    ro=self.report(role,task=role,session="native")
                self.assertEqual(ro["windows_sandbox"],"mxc")
                self.assertEqual(ro["sandbox"],"read-only")
                self.assertIn('windows.sandbox="mxc"',self.servers[-1])
            work=self.report("work",task="separate",session="native")
            self.assertNotIn("windows_sandbox",work)
            self.assertNotIn('windows.sandbox="mxc"',self.servers[-1])
            subprocess.run(["git","switch","--orphan","other"],cwd=self.root,check=True,capture_output=True)
            self.assertIsNone(self.status()["read_sandbox_override"])
            self.assertIsNone(self.status()["last_read_check"])

    def test_read_temporary_passes_backend_without_write(self):
        import gempt
        def respond(cmd,**kw):
            self.assertIn('windows.sandbox="mxc"',cmd)
            self.assertEqual(cmd[cmd.index("-s")+1],"read-only")
            self.assertIn('approval_policy="never"',cmd)
            Path(cmd[cmd.index("-o")+1]).write_text("answer")
            return subprocess.CompletedProcess(cmd,0,b"",b"")
        with patch("gempt.sys.platform","win32"),patch("gempt.subprocess.run",side_effect=respond):
            for role in ("math","discuss"):
                self.assertEqual(gempt.execute(self.root,"reason",role,"request",20,
                                               record={"windows_sandbox":"mxc"}),"answer")

    def test_windows_setup_error_before_turn_and_native_retry(self):
        with patch("sandbox_check.WINDOWS",True):
            with patch.dict(os.environ,GEMPT_TEST_MODE="helper"):
                row=self.act("work",session="native")
                self.assertEqual(row["state"],"failed")
                self.assertFalse(self.store.with_suffix(".sent").exists())
                blocked=self.p.evidence("test",row["seq"])
                self.assertNotIn("turn_id",blocked)
                self.assertFalse(blocked["preflight"]["ok"])
            resumed=self.report("retry")
            self.assertEqual(resumed["session_op"],"resume")
            self.assertEqual(resumed["thread_id"],blocked["thread_id"])
            self.assertTrue(resumed["preflight"]["ok"])

    def test_mxc_persists_only_after_success_and_only_for_work(self):
        args=dict(action="sandbox_check",project="demo",binding=self.reg.resolve("demo")["binding"],
                  mode="mxc",folders=["src"])
        def check(**params):
            return console.api(self.reg,self.cfg,dict(args,**params))
        with patch("sandbox_check.WINDOWS",False),self.assertRaises(ValueError):
            check()
        with patch("sandbox_check.WINDOWS",True):
            with self.assertRaises(ValueError):
                check(mode="unknown")
            with patch.dict(os.environ,GEMPT_TEST_MODE="file_fail"):
                bad=check()
                self.assertFalse(bad["ok"])
                self.assertFalse(bad["mxc"])
                self.assertTrue(bad["tested_mxc"])
            self.assertIsNone(self.hub.dispatch("project_status",dict(project="demo"))["work_sandbox_override"])
            first=self.report("work",session="native")
            self.assertNotIn("windows_sandbox",first)
            self.servers.clear()
            good=check()
            self.assertTrue(good["ok"] and good["mxc"])
            self.assertTrue(check(mode="current")["tested_mxc"])
            self.assertEqual(self.hub.dispatch("project_status",dict(project="demo"))["work_sandbox_override"],"mxc")
            resumed=self.report("work")
            self.assertEqual(resumed["thread_id"],first["thread_id"])
            self.assertEqual(resumed["windows_sandbox"],"mxc")
            self.assertEqual(resumed["sandbox"],"workspace-write")
            self.assertTrue(self.servers)
            for cmd in self.servers:
                self.assertIn('windows.sandbox="mxc"',cmd)
                self.assertIn('sandbox_mode="read-only"',cmd)
            record=self.report("math",task="other",session="native")
            self.assertNotIn("windows_sandbox",record)
            self.assertNotIn('windows.sandbox="mxc"',self.servers[-1])
            with patch.dict(os.environ,GEMPT_TEST_MODE="helper"):
                result=check(mode="default")
                self.assertFalse(result["ok"] or result["mxc"] or result["tested_mxc"])
            self.assertIsNone(self.hub.dispatch("project_status",dict(project="demo"))["work_sandbox_override"])

    def test_mxc_mixed_results_never_save_and_binding_changes_do_not_reuse(self):
        def enable():
            return console.api(self.reg,self.cfg,dict(action="sandbox_check",project="demo",
                binding=self.reg.resolve("demo")["binding"],mode="mxc",folders=["src"]))
        with patch("sandbox_check.WINDOWS",True):
            with patch.dict(os.environ,GEMPT_TEST_MODE="sub_fail"):
                result=enable()
            self.assertEqual([c["ok"] for c in result["checks"]],[True,False])
            self.assertFalse(result["mxc"])
            self.assertTrue(enable()["mxc"])
            self.reg.change("demo","read-only")
            self.reg.change("demo","work")
            self.assertIsNone(self.hub.dispatch("project_status",dict(project="demo"))["work_sandbox_override"])

    def test_mxc_temporary_work_uses_single_override(self):
        import gempt
        def respond(cmd,**kwargs):
            self.assertEqual([a for a in cmd if a.startswith("windows.sandbox=")],['windows.sandbox="mxc"'])
            self.assertIn("workspace-write",cmd)
            self.assertIn('approval_policy="never"',cmd)
            Path(cmd[cmd.index("-o")+1]).write_text("answer")
            return subprocess.CompletedProcess(cmd,0,b"",b"")
        with patch("gempt.sys.platform","win32"),patch("gempt.subprocess.run",side_effect=respond), \
                patch("evidence.sandbox_override",side_effect=AssertionError):
            self.assertEqual(gempt.execute(self.root,"code","work","request",20,
                                           record={"windows_sandbox":"mxc"}),"answer")

    def test_helper_launch_canceled_review_counts_once_per_turn(self):
        with patch("sandbox_check.WINDOWS",True),patch.dict(os.environ,GEMPT_TEST_MODE="cancel_helper"):
            for count in range(1,4):
                row=self.act("work",session="native")
                self.assertEqual(row["state"],"review")
                self.assertEqual(row["consecutive_failures"],count)
                self.assertEqual(row["paused"],count==3)
                record=self.p.evidence("test",row["seq"])
                self.assertTrue(record["preflight"]["ok"])
                self.assertTrue(record["helper_launch_canceled"] and record["counted_as_failure"])
                self.assertEqual(record["file_count"],0)
                self.assertEqual(len(record["commands"]),2)
            snap=console.api(self.reg,self.cfg,dict(action="snapshot",project="demo",task="test"))
            self.assertTrue(snap["timeline"][0]["audit"]["helper_launch_canceled"])
            self.assertEqual(snap["pause_reason"],"failures")

    def test_success_after_canceled_command_does_not_pause(self):
        with patch.dict(os.environ,GEMPT_TEST_MODE="cancel_then_success"):
            record=self.report("work",session="native")
        self.assertTrue(record["commands"][0]["helper_launch_canceled"])
        self.assertFalse(record.get("helper_launch_canceled"))
        self.assertFalse(record["counted_as_failure"])

    def test_helper_exit_then_check_and_resume_on_same_binding(self):
        def status():
            return self.hub.dispatch("project_status",dict(project="demo"))
        self.assertIsNone(status()["last_write_check"])
        with patch("sandbox_check.WINDOWS",True):
            with patch.dict(os.environ,GEMPT_TEST_MODE="helper_exit"):
                row=self.act("work",session="native")
            self.assertEqual(row["state"],"review")
            self.assertEqual(row["consecutive_failures"],1)
            evidence=self.p.evidence("test",row["seq"])
            self.assertTrue(evidence["helper_exit_nonzero"])
            self.assertNotIn("helper_launch_canceled",evidence)
            args=dict(action="sandbox_check",project="demo",binding=self.reg.resolve("demo")["binding"],
                      mode="mxc",folders=["src","tests"])
            with patch.dict(os.environ,GEMPT_TEST_MODE="helper"):
                console.api(self.reg,self.cfg,args)
            bad=status()["last_write_check"]
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["tested_override"],"mxc")
            self.assertIsNone(bad["work_sandbox_override"])
            self.assertEqual(bad["checks"],[])
            self.assertEqual(bad["requested_folders"],[".","src","tests"])
            ok=console.api(self.reg,self.cfg,args)
            proof=status()["last_write_check"]
            self.assertEqual(proof,ok["last_write_check"])
            self.assertTrue(proof["ok"])
            self.assertEqual(proof["after_seq"],row["seq"])
            self.assertEqual(proof["work_sandbox_override"],"mxc")
            self.assertEqual(len(proof["checks"]),3)
            self.assertNotIn(str(self.root),json.dumps(proof,ensure_ascii=False))
            self.assertEqual(status()["consecutive_failures"],1)
            self.assertEqual(self.p.history("test")[-1]["seq"],row["seq"])
            next_record=self.report("work")
            self.assertEqual(next_record["thread_id"],evidence["thread_id"])
            self.assertEqual(next_record["windows_sandbox"],"mxc")
            self.assertLess(status()["last_write_check"]["after_seq"],next_record["report_seq"])
            self.reg.change("demo","read-only")
            self.reg.change("demo","work")
            self.assertIsNone(status()["last_write_check"])
