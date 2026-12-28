"""Exercise project controls with disposable Git roots. No real GPT calls."""
from http.client import HTTPConnection
from email.message import Message
from io import BytesIO
import concurrent.futures
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import console
import evidence
from gempt import Project
from hub import Hub
import launch
from projects import Registry


class Controls(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name).resolve()
        self.reg=Registry(base/"state")
        self.root=base/"实验 A"
        self.cfg=dict(math="reason",work="writer",math_effort="high",daily=8,rounds=5,timeout=10,chars=24000)
        for key,root in [("alpha",self.root),("beta",base/"other")]:
            subprocess.run(["git","init","-q",str(root)],check=True)
            self.reg.add(key,key,root,work=key=="alpha")
        self.calls=[]
        self.hub=Hub(self.cfg,self.reg,self.fake)
        self.sel=self.select("alpha")
        self.p=Project(self.root,self.cfg,self.fake,self.reg.home)

    def fake(self,root,model,role,prompt,timeout,effort,record):
        self.calls.append((model,role,json.loads(prompt.split("\n",1)[1]),effort))
        record.update(usage=dict(input=90,cached=10,output=15,total=105),exit_code=0,turn_completed=True)
        return "mock report"

    def select(self,key):
        return dict(project=key,binding=self.reg.resolve(key)["binding"])

    def ui(self,action="snapshot",**data):
        return console.api(self.reg,self.cfg,dict(self.sel,action=action,**data))

    def queue(self,op="list",**data):
        return self.hub.dispatch("queue",dict(self.sel,op=op,**data))

    def add(self,task="a",role="math",version=0):
        return self.queue("add",task=task,role=role,note="question",version=version)["id"]

    def wait(self,task):
        for i in range(250):
            rows=self.p.history(task)
            if rows and rows[-1]["state"]!="running":
                return rows[-1]
            time.sleep(.02)
        self.fail("No report")

    def test_proposal_requires_user_review(self):
        row=self.p.act("a",0,"math","ask",False)
        prop=dict(self.sel,op="propose",kind="lesson",body="skip dense inverse",task="a",seq=row["seq"])
        with self.assertRaises(ValueError):
            self.hub.dispatch("memory",dict(prop,seq=row["seq"]+100))
        proposed=self.hub.dispatch("memory",prop)
        self.assertFalse(proposed["confirmed"])
        self.assertEqual(self.hub.dispatch("memory",dict(self.sel,op="search"))["memories"],[])
        self.p.act("b",0,"math","ask",False)
        self.assertFalse(self.calls[-1][2]["confirmed_notes"])
        self.ui("approve",id=proposed["id"])
        self.assertEqual(self.hub.dispatch("memory",dict(self.sel,op="search",query="inverse"))["memories"][0]["task"],"a")
        self.assertFalse(self.hub.dispatch("memory",dict(self.select("beta"),op="search"))["memories"])
        self.ui("add",kind="constraint",body="2 GB")
        self.p.act("c",0,"discuss","ask",False)
        self.assertEqual([m["body"] for m in self.calls[-1][2]["confirmed_notes"]],["2 GB"])
        row=self.p.act("d",0,"math","ask",False)
        self.assertEqual(len(self.calls[-1][2]["confirmed_notes"]),2)
        self.assertIn(proposed["id"],self.p.evidence("d",row["seq"])["memory_ids"])
        self.ui("delete",id=proposed["id"])
        self.assertEqual(len(self.ui()["notes"]),1)
        self.assertEqual(len(self.p.history("a")),2)

    def test_invalid_memory_and_no_mcp_approval(self):
        with self.assertRaises(ValueError):
            self.ui("add",kind="finding",body="password=secret123")
        with self.assertRaises(ValueError):
            self.hub.dispatch("memory",dict(self.sel,op="approve",id=3))
        for n in range(7):
            self.ui("add",kind="constraint",body=str(n)+"a"*590)
        with self.assertRaisesRegex(ValueError,"Consolidate"):
            self.p.act("a",0,"discuss","ask",False)
        self.assertFalse(self.calls)

    def test_model_change_scoped_next_dispatch(self):
        self.ui("route",role="math",model="reason-next",effort="medium")
        self.assertEqual(self.ui()["models"]["discuss"],"reason-next")
        self.assertEqual(self.hub.dispatch("project_status",dict(project="beta"))["models"]["math"],"reason")
        self.p.act("a",0,"math","ask",False)
        self.assertEqual(self.calls[-1][0],"reason-next")
        self.assertEqual(self.calls[-1][3],"medium")
        self.ui("route",role="math",model=None)
        self.assertEqual(self.ui()["models"]["math"],"reason")
        for bad in ["--bad","oops space",123]:
            with self.assertRaises(ValueError):
                self.ui("route",role="math",model=bad)

    def test_queue_serial_wait_pause_resume_and_cancel(self):
        first=self.add()
        second=self.add("b","discuss")
        self.assertEqual(self.ui()["usage"]["calls"],0)
        self.assertFalse(self.calls)
        self.hub=Hub(self.cfg,Registry(self.reg.home),self.fake)
        with self.assertRaisesRegex(ValueError,"first"):
            self.queue("run",id=second)
        self.ui("job",op="pause",id=first)
        with self.assertRaisesRegex(ValueError,"paused"):
            self.queue("run",id=first)
        self.queue("run",id=second)
        report=self.wait("b")
        self.assertEqual(report["state"],"discussion")
        self.assertEqual(self.p.evidence("b",report["seq"])["queue_id"],second)
        self.queue("resume",id=first)
        self.queue("cancel",id=first)
        self.assertFalse(self.queue()["items"])
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.p.history("a"))
        with self.assertRaises(ValueError):
            self.queue("run",id=second)

    def test_queue_atomic_rejections(self):
        ident=self.add()
        with self.assertRaises(ValueError):
            self.add()
        with self.assertRaisesRegex(ValueError,"queued"):
            self.p.act("a",0,"math","bypass",False)
        self.ui("dispatch_pause",paused=True)
        with self.assertRaisesRegex(ValueError,"paused"):
            self.queue("run",id=ident)
        with self.assertRaisesRegex(ValueError,"paused"):
            self.p.act("z",0,"math","ask",False)
        self.ui("dispatch_pause",paused=False)
        self.ui("route",role="math",model="new")
        with self.assertRaisesRegex(ValueError,"Model changed"):
            self.queue("run",id=ident)
        self.ui("route",role="math",model=None)
        self.cfg["daily"]=1
        self.p.act("x",0,"math","ask",False)
        with self.assertRaisesRegex(ValueError,"Daily"):
            self.queue("run",id=ident)
        self.assertEqual(self.queue()["items"][0]["id"],ident)

    def test_access_from_console_persists_and_controls_dispatch(self):
        beta=self.select("beta")
        self.ui("add",kind="lesson",body="Keep this")
        before=self.ui()
        closed=self.ui("access",access="read-only")
        self.assertEqual(closed["meta"]["access"],"read-only")
        self.assertEqual(closed["notes"],before["notes"])
        self.assertEqual(self.select("beta"),beta)
        with self.assertRaisesRegex(ValueError,"stale"):
            self.hub.dispatch("history",self.sel)
        self.sel=self.select("alpha")
        self.assertEqual(self.sel["binding"],closed["meta"]["binding"])
        self.assertEqual(Registry(self.reg.home).resolve("alpha"),closed["meta"])
        with self.assertRaisesRegex(ValueError,"Read-only"):
            self.hub.dispatch("act",dict(self.sel,action="work",task="code",note="test",version=0))
        opened=self.ui("access",access="work")
        self.assertEqual(opened["meta"]["access"],"work")
        self.assertNotEqual(opened["meta"]["binding"],before["meta"]["binding"])
        self.assertEqual(self.select("beta"),beta)
        self.assertEqual(self.hub.dispatch("project_status",dict(project="alpha"))["access"],"work")
        self.assertFalse(self.calls)
        self.sel=self.select("alpha")
        self.hub.dispatch("act",dict(self.sel,action="work",task="code",note="test",version=0))
        self.assertEqual(self.wait("code")["state"],"review")
        self.assertEqual(len(self.calls),1)

    def test_access_rejects_invalid_stale_swapped_or_inactive(self):
        before=self.reg.resolve("alpha")
        for edits in [dict(access="remove"),dict(access=True),dict(access="read-only",project="beta"),
                      dict(access="read-only",binding=None),dict(access="read-only",root=str(self.root))]:
            with self.assertRaises(ValueError):
                self.ui("access",**edits)
        self.assertEqual(self.ui("access",access="work")["meta"],before)
        self.assertEqual(self.reg.resolve("beta")["access"],"read-only")
        self.assertEqual(self.reg.resolve("alpha"),before)
        with self.assertRaises(ValueError):
            self.hub.dispatch("access",dict(self.sel,access="read-only"))
        with self.assertRaises(ValueError):
            self.hub.dispatch("register_project",dict(project="beta",access="work"))
        self.ui("access",access="read-only")
        with self.assertRaisesRegex(ValueError,"重新确认"):
            self.ui("access",access="work")
        self.assertEqual(self.reg.resolve("alpha")["access"],"read-only")
        self.reg.change("alpha","remove")
        self.reg.add("alpha","alpha",self.root,stage=True)
        with self.assertRaisesRegex(ValueError,"Staged"):
            self.ui("access",access="work")
        self.assertFalse(self.reg.find("alpha")["writable"])

    def test_access_branch_switch_rolls_back(self):
        before=self.reg.resolve("alpha")
        with patch("projects.git",side_effect=[str(self.root),before["branch"],str(self.root),"moved"]):
            with self.assertRaisesRegex(ValueError,"分支已切换"):
                self.ui("access",access="read-only")
        self.assertEqual(self.reg.resolve("alpha"),before)
        subprocess.run(["git","-C",str(self.root),"symbolic-ref","HEAD","refs/heads/other-branch"],check=True)
        with self.assertRaisesRegex(ValueError,"重新确认"):
            self.ui("access",access="read-only")
        self.assertEqual(self.reg.resolve("alpha")["access"],"work")

    def test_access_two_windows_only_one_change_commits(self):
        from concurrent.futures import ThreadPoolExecutor
        barrier=threading.Barrier(2)
        def change():
            barrier.wait(timeout=5)
            try:
                return self.ui("access",access="read-only")["meta"]["access"]
            except ValueError as exc:
                self.assertIn("重新确认",str(exc))
                return "stale"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=[pool.submit(change) for _ in range(2)]
            self.assertCountEqual([r.result(timeout=20) for r in results],["read-only","stale"])
        self.assertEqual(self.reg.resolve("alpha")["access"],"read-only")

    def test_queue_rechecks_role_and_binding(self):
        self.p.act("a",0,"discuss","ask",False)
        with self.assertRaises(ValueError):
            self.add("a","work",2)
        ident=self.add("code","work")
        old=self.sel
        self.ui("access",access="read-only")
        self.sel=self.select("alpha")
        self.assertTrue(self.queue()["items"][0]["stale"])
        with self.assertRaises(ValueError):
            self.queue("run",id=ident)
        with self.assertRaises(ValueError):
            self.add("code2","work")
        with self.assertRaises(ValueError):
            console.api(self.reg,self.cfg,dict(old,action="dispatch_pause",paused=True))
        self.queue("cancel",id=ident)
        self.assertFalse(self.p.history("code"))

    def test_usage_accounting(self):
        self.cfg["prices"]={"reason":dict(input=10,cached=1,output=20)}
        self.p.act("a",0,"math","ask",False)
        with patch.object(self.p,"run",side_effect=TimeoutError()):
            self.p.act("b",0,"math","ask",False)
        stats=self.ui()["usage"]
        self.assertEqual((stats["calls"],stats["measured"],stats["priced"],stats["tokens"]),(2,1,1,105))
        self.assertAlmostEqual(stats["estimated_usd"],1110/1_000_000)
        self.assertEqual(stats["trend"][-1]["calls"],2)
        self.assertEqual(len(stats["trend"]),7)
        record={}
        evidence.collect(record,b'{"type":"turn.completed","usage":{"input_tokens":35,"cached_input_tokens":12,"output_tokens":6}}',b"",0)
        self.assertEqual(record["usage"]["total"],41)
        self.assertIsNone(evidence.token_counts({"input_tokens":1,"output_tokens":2,"cached_input_tokens":3}))

    def test_concurrent_run_only_once(self):
        ident=self.add()
        from concurrent.futures import ThreadPoolExecutor
        def run(_):
            try:
                self.queue("run",id=ident)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(run,range(2))),1)
        self.wait("a")
        self.assertEqual(len(self.calls),1)

    def test_launcher_refuses_active_worker(self):
        with self.p.db() as db:
            db.execute("INSERT INTO events(task,action,note,state) VALUES('x','math','q','running')")
        with self.assertRaisesRegex(ValueError,"Running"):
            launch.check_idle(self.reg.home)

    def test_fast_forward_guards(self):
        with patch("launch.git",return_value="main") as git:
            with self.assertRaises(ValueError):
                launch.update()
            self.assertEqual(git.call_count,1)
        with patch("launch.git",side_effect=[launch.BRANCH," M local"]):
            with self.assertRaisesRegex(ValueError,"Local changes"):
                launch.update()
        with patch("launch.git",side_effect=[launch.BRANCH,"","https://other.example/repo"]):
            with self.assertRaisesRegex(ValueError,"origin"):
                launch.update()

    def test_conversation_readback_after_restart_and_unknown_action(self):
        before=self.ui()
        self.assertIn('id="ui-version">'+before["console_version"]+'<',
                      (console.APP/"web"/"index.html").read_text(encoding="utf-8"))
        self.assertEqual(before["project_thread"]["mode"],"off")
        saved=self.ui("project_thread",selection="roles",previous=before["project_thread"])
        self.assertEqual(saved["project_thread"]["mode"],"roles")
        with self.assertRaisesRegex(ValueError,"退出控制台"):
            self.ui("unsupported_setting")
        reg=Registry(self.reg.home)
        fresh=console.api(reg,self.cfg,dict(self.sel,action="snapshot"))
        status=Hub(self.cfg,reg,self.fake).dispatch("project_status",{"project":"alpha"})
        self.assertEqual(fresh["project_thread"],saved["project_thread"])
        self.assertEqual(status["project_thread"],saved["project_thread"])
        self.assertFalse(self.calls)

    def test_denied_post_discards_only_declared_bytes_without_dispatch(self):
        handler=object.__new__(console.Handler)
        handler.server=Mock(local="127.0.0.1:1234",key="expected")
        handler.connection=Mock()
        handler.path="/api"
        body=b'{"action":"exit_console"}'
        for length,consumed in [(str(len(body)),len(body)),("0",0),("-1",0),("bad",0),("16001",0)]:
            with self.subTest(length=length), patch("console.api") as api, patch("console.json.loads") as parse:
                handler.headers=Message()
                for name,value in {"Host":handler.server.local,"Origin":"http://"+handler.server.local,
                                   "X-GemPT":"bad","Content-Type":"application/json",
                                   "Content-Length":length}.items():
                    handler.headers[name]=value
                handler.rfile=BytesIO(body+b"extra")
                handler.respond=Mock()
                handler.do_POST()
                self.assertEqual(handler.rfile.tell(),consumed)
                handler.respond.assert_called_once_with(403,b"Forbidden")
                parse.assert_not_called()
                api.assert_not_called()
                handler.server.shutdown.assert_not_called()

        handler.headers.replace_header("Content-Length",str(len(body)))
        handler.rfile=Mock()
        handler.rfile.read1.side_effect=[body[:5],TimeoutError()]
        handler.respond=Mock()
        handler.connection.gettimeout.return_value=4
        handler.do_POST()
        self.assertEqual(handler.rfile.read1.call_count,2)
        handler.connection.settimeout.assert_called_with(4)
        handler.respond.assert_called_once_with(403,b"Forbidden")

    def test_console_http_scope(self):
        with console.server(self.reg,self.cfg) as server:
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                def request(path="/api",payload=None,**changes):
                    headers={"Content-Type":"application/json","X-GemPT":server.key,"Origin":"http://"+server.local}
                    headers.update(changes)
                    conn=HTTPConnection(server.local,timeout=6)
                    try:
                        conn.request("GET" if payload is None else "POST",path,
                                     json.dumps(payload) if payload is not None else None,headers)
                        res=conn.getresponse()
                        return res.status,res.read()
                    finally:
                        conn.close()
                for path in ("/","/app.js","/style.css"):
                    self.assertEqual(request(path)[0],200)
                self.assertEqual(request("/config.toml")[0],404)
                self.assertEqual(request(payload={"action":"projects"},Origin="http://other.local")[0],403)
                self.assertEqual(request(payload={"action":"projects"},**{"X-GemPT":"bad"})[0],403)
                self.assertEqual(request(payload=dict(self.sel,action="work"))[0],400)
                status,data=request(payload=dict(self.sel,action="snapshot"))
                self.assertEqual(status,200)
                self.assertEqual(json.loads(data)["meta"]["project"],"alpha")
                change=dict(self.sel,action="access",access="read-only")
                self.assertEqual(request(payload=change,Origin="http://other.local")[0],403)
                self.assertEqual(request(payload=change,**{"X-GemPT":"bad"})[0],403)
                self.assertEqual(self.reg.resolve("alpha")["access"],"work")
                status,data=request(payload=change)
                self.assertEqual(status,200)
                self.assertEqual(json.loads(data)["meta"]["access"],"read-only")
                self.assertEqual(request(payload=dict(change,access="work"))[0],400)
                self.assertFalse(self.calls)
            finally:
                server.shutdown()
                worker.join(3)

    def test_live_limits_across_queue_history_and_hub(self):
        self.cfg["rounds"]=1
        first=self.p.act("old",0,"math","old",False)
        self.assertEqual(first["rounds_remaining"],0)
        limits=dict(daily=2,rounds=50,timeout=3600)
        snap=self.ui("limits",limits=limits)
        self.assertEqual(snap["usage"]["remaining"],1)
        self.assertEqual(self.p.history("old")[-1]["rounds_remaining"],49)
        self.assertEqual(self.hub.dispatch("project_status",{"project":"alpha"})["limits"],limits)
        self.assertEqual(self.hub.dispatch("project_status",{"project":"beta"})["limits"]["rounds"],1)
        ident=self.add("old","math",first["seq"])
        with patch.object(self.hub,"run",wraps=self.fake) as run:
            self.queue("run",id=ident)
            row=self.wait("old")
            self.assertEqual(run.call_args.args[4],3600)
        self.assertEqual(self.p.evidence("old",row["seq"])["limits"],limits)
        with self.assertRaisesRegex(ValueError,"Daily"):
            self.p.act("b",0,"math","quota",False)
        self.assertEqual(self.ui()["usage"]["calls"],2)
        self.ui("limits",limits=dict(limits,rounds=2,daily=100))
        with self.assertRaisesRegex(ValueError,"Task limit"):
            self.p.act("old",row["seq"],"math","quota",False)
        self.assertEqual(self.ui("limits",limits=None)["limits"]["rounds"],1)
        self.assertEqual(self.p.history("old")[-1]["rounds_remaining"],0)

    def test_bad_and_stale_settings_are_atomic(self):
        cfg=self.ui()["limits"]
        for invalid in [dict(cfg,rounds=0),dict(cfg,timeout=-1),dict(cfg,daily=True),
                        dict(cfg,timeout=5.5),{},dict(cfg,other=5),dict(cfg,daily=2**63)]:
            with self.assertRaises(ValueError):
                self.ui("limits",limits=invalid)
        with self.assertRaises(ValueError):
            self.ui("limits",limits=cfg,previous=dict(cfg,rounds=42))
        with self.assertRaises(ValueError):
            console.api(self.reg,self.cfg,dict(self.sel,action="limits",binding="old",limits=cfg))
        self.assertEqual(self.ui()["limits"],cfg)
        self.assertFalse(self.calls)

    def test_automatic_pause_blocks_queue_until_explicit_resume(self):
        ident=self.add("pending")
        with patch.object(self.p,"run",side_effect=ValueError("offline")):
            for n in range(1,4):
                row=self.p.act(str(n),0,"math","test",False)
                self.assertEqual(row["consecutive_failures"],n)
                self.assertEqual(row["paused"],n==3)
        self.assertEqual(self.ui()["pause_reason"],"failures")
        self.assertTrue(self.queue()["paused"])
        self.assertFalse(self.hub.dispatch("project_status",{"project":"beta"})["paused"])
        reopened=Project(self.root,self.cfg,self.fake,self.reg.home)
        with self.assertRaisesRegex(ValueError,"paused"):
            reopened.act("3",row["seq"],"retry","test",False)
        with self.assertRaisesRegex(ValueError,"paused"):
            self.queue("run",id=ident)
        self.assertEqual(self.queue()["items"][0]["id"],ident)
        self.assertTrue(self.ui("limits",limits=dict(daily=100,rounds=50,timeout=3600))["paused"])
        snap=self.ui("dispatch_pause",paused=False)
        self.assertEqual(snap["consecutive_failures"],0)
        self.assertFalse(self.calls)
        self.assertEqual(snap["usage"]["calls"],3)
        self.queue("run",id=ident)
        self.assertEqual(self.wait("pending")["state"],"discussion")
        self.assertEqual(len(self.calls),1)

    def test_rejected_requests_do_not_count_and_success_resets(self):
        with patch.object(self.p,"run",side_effect=ValueError("network")):
            row=self.p.act("a",0,"math","test",False)
            row=self.p.act("a",row["seq"],"retry","test",False)
        with self.assertRaises(ValueError):
            self.p.act("a",0,"retry","stale",False)
        self.assertEqual(self.ui()["consecutive_failures"],2)
        self.assertEqual(self.p.act("b",0,"math","ok",False)["consecutive_failures"],0)
        self.assertFalse(self.ui()["paused"])

    def test_review_with_failed_patch_and_no_artifacts_counts(self):
        def blocked(*args):
            args[-1].update(patch_failed=True)
            return "Could not write"
        with patch.object(self.p,"run",side_effect=blocked):
            version=0
            for _ in range(3):
                row=self.p.act("code",version,"work","test",False)
                self.assertEqual(row["state"],"review")
                version=row["seq"]
        self.assertEqual(row["pause_reason"],"failures")
        self.assertEqual(self.p.evidence("code",version)["failure_streak"],3)

    def test_timeout_pinned_and_late_worker_cannot_double_count(self):
        entered=threading.Event()
        gate=threading.Event()
        def worker(*args):
            entered.set()
            gate.wait(10)
            return "late"
        self.ui("limits",limits=dict(rounds=50,daily=100,timeout=3600))
        with patch.object(self.p,"run",side_effect=worker) as run:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(self.p.act,"slow",0,"math","run",False)
                try:
                    self.assertTrue(entered.wait(5))
                    self.ui("limits",limits=dict(rounds=50,daily=100,timeout=1))
                    with self.p.db() as db:
                        db.execute("UPDATE events SET at=datetime('now','-200 seconds')")
                    with self.assertRaisesRegex(ValueError,"Still running"):
                        self.p.act("slow",1,"recover","check",False)
                    with self.p.db() as db:
                        db.execute("UPDATE events SET at=datetime('now','-4000 seconds')")
                    self.p.act("slow",1,"recover","stopped",False)
                finally:
                    gate.set()
                self.assertEqual(future.result()["action"],"recover")
                self.assertEqual(run.call_args.args[4],3600)
        self.assertEqual(self.ui()["consecutive_failures"],1)

    def test_default_upgrade_preserves_crlf_bom_and_custom_settings(self):
        from gempt import load_config
        import contextlib
        import io
        path=self.root/"config.toml"
        old=('math="mine"\r\nrounds = 6 # custom comment\r\ndaily=20\r\ntimeout = 600\r\n'
             'chars=48000\r\n[prices.mine]\r\ninput=1\r\n').encode("utf-8-sig")
        path.write_bytes(old.replace(b"daily=20",b"daily=30"))
        launch.upgrade_limits(path)
        self.assertEqual(load_config(path)["rounds"],6)
        self.assertFalse(list(self.root.glob("*.bak")))
        path.write_bytes(old)
        with contextlib.redirect_stdout(io.StringIO()):
            launch.upgrade_limits(path)
            launch.upgrade_limits(path)
        self.assertEqual([f.read_bytes() for f in self.root.glob("*.bak")],[old])
        self.assertEqual(path.read_bytes(),old.replace(b"6 #",b"50 #").replace(b"=20",b"=100").replace(b"600",b"3600"))
        self.assertEqual(load_config(path)["prices"]["mine"]["input"],1)
