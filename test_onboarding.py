"""Local approval is mocked. Files, Git, SQL transactions and Hub routing are real."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import onboarding
from gempt import Project, rpc
from hub import Hub
from projects import Registry


class Onboarding(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.parent = self.base/"项目 projects"
        self.parent.mkdir()
        self.reg = Registry(self.base/"state")
        cfg = dict(math="reason",work="code",daily=10,rounds=6,timeout=20,chars=48000)
        self.hub = Hub(cfg,self.reg,lambda *a: self.fail("Unexpected model call"))
        dialog = patch("onboarding.ask",return_value=True)
        self.ask = dialog.start()
        self.addCleanup(dialog.stop)
        self.a = self.parent/"示例 A"
        self.b = self.parent/"实验 B"

    def repo(self, folder):
        subprocess.run(["git","init","-q",str(folder)],check=True)

    def call(self, op, **args):
        return self.hub.dispatch("onboard_projects",dict(op=op,**args))

    def item(self,path,key="alpha",name="实验室"):
        return dict(project=key,root=str(path),name=name)

    def test_create_and_reopen(self):
        data = self.call("create",items=[self.item(self.a)])
        self.assertEqual(data["projects"][0]["access"],"read-only")
        self.assertEqual([p.name for p in self.a.iterdir()],[".git"])
        self.assertIn(str(self.a),self.ask.call_args.args[0])
        self.assertIn("实验室",self.ask.call_args.args[0])
        hub = Hub(self.hub.cfg,Registry(self.reg.home))
        meta = hub.dispatch("select_project",dict(query="实验室"))
        self.assertEqual((meta["branch"],meta["root"]),("main",str(self.a)))
        args = dict(project="alpha",binding=meta["binding"])
        self.assertEqual(hub.dispatch("history",args)["result"],[])
        with self.assertRaisesRegex(ValueError,"Read-only"):
            hub.dispatch("act",dict(args,action="work",version=0,note="run",task="one"))

    def test_scan_candidates_only(self):
        self.repo(self.a)
        self.reg.add("old","Old",self.a,True)
        self.b.mkdir()
        (self.b/"settings.gradle.kts").touch()
        (self.b/"private.txt").write_text("secret")
        self.repo(self.b/"nested")
        self.repo(self.parent/".private")
        result = self.call("scan",parent=str(self.parent))
        self.assertEqual({(c["kind"],c["registered"]) for c in result["candidates"]},
                         {("git","old"),("no-git",None)})
        self.assertNotIn("private",str(result))
        self.assertEqual(len(self.reg.rows()),1)

    def test_link_batch_once_no_edits(self):
        self.repo(self.a)
        self.repo(self.b)
        (self.a/"local.txt").write_text("unfinished")
        items = [self.item(self.a),self.item(self.b,"beta","另一个")]
        result = self.call("link",items=items)
        self.ask.assert_called_once()
        self.assertTrue(all(i["root"] in self.ask.call_args.args[0] for i in items))
        self.assertEqual([r["access"] for r in result["projects"]],["read-only"]*2)
        old = self.reg.resolve("alpha")
        self.assertEqual(self.call("link",items=items),result)
        self.assertEqual(self.reg.resolve("alpha"),old)
        self.assertEqual((self.a/"local.txt").read_text(),"unfinished")
        self.assertEqual(self.reg.resolve("beta")["root"],str(self.b))

    def test_batch_is_atomic(self):
        self.repo(self.a)
        self.b.mkdir()
        items = [self.item(self.a),self.item(self.b,"beta","Beta")]
        with self.assertRaises(ValueError):
            self.call("link",items=items)
        self.assertFalse((self.b/".git").exists())
        self.assertFalse(self.reg.rows())
        self.repo(self.b)
        for key,label in [("alpha","AAA"),("beta","实验室"),("beta","ALPHA")]:
            with self.assertRaises(ValueError):
                self.call("link",items=[items[0],self.item(self.b,key,label)])
            self.assertFalse(self.reg.rows())

    def test_no_automatic_init_or_overwrite(self):
        self.a.mkdir()
        (self.a/"x.txt").write_text("current work")
        for op in ["create","link"]:
            with self.assertRaises(ValueError):
                self.call(op,items=[self.item(self.a)])
            self.assertFalse((self.a/".git").exists())
        self.call("init",items=[self.item(self.a)])
        self.assertEqual((self.a/"x.txt").read_text(),"current work")
        self.assertFalse((self.a/".git"/"index").exists())
        with self.assertRaises(ValueError):
            self.call("init",items=[self.item(self.a,"beta","Beta")])

    def test_decline_no_files_no_scan(self):
        self.ask.return_value = False
        with patch("onboarding.safe_dir") as lookup:
            for op in ("scan","link","init","create"):
                args = dict(parent=str(self.parent)) if op=="scan" else dict(items=[self.item(self.a)])
                with self.assertRaises(ValueError):
                    self.call(op,**args)
            lookup.assert_not_called()
        self.assertFalse(self.a.exists())
        self.assertFalse(self.reg.rows())

    def test_invalid_requests_do_not_prompt(self):
        item = self.item(self.a)
        for items in [[dict(item,work=True)],[dict(item,name="bad\nname")],
                      [dict(item,project="bad id")], [dict(item,root="../foo")],
                      [dict(item,root=str(self.a/".."/"other"))],
                      [dict(item,root=str(self.a.anchor))],[dict(item,root="//host/share/path")],
                      [dict(item,root=str(self.a/".git"/"temp"))],[],[item]*9,[item,item]]:
            with self.assertRaises(ValueError):
                self.call("link",items=items)
        reply = rpc(self.hub,dict(id=1,method="tools/call",params=dict(name="onboard_projects",
                    arguments=dict(op="create",items=[item],approved=True))))
        self.assertTrue(reply["result"]["isError"])
        self.ask.assert_not_called()

    def test_conflicts_before_mkdir(self):
        self.repo(self.a)
        self.reg.add("alpha","Existing",self.a,True)
        original = self.reg.resolve("alpha")
        for item in [self.item(self.b),self.item(self.b,"new","Existing"),
                     self.item(self.a/"nested","nested","child"),
                     self.item(self.reg.home/"new","other","other")]:
            with self.assertRaises(ValueError):
                self.call("create",items=[item])
            self.assertFalse(Path(item["root"]).exists())
        with self.assertRaises(ValueError):
            self.call("link",items=[self.item(self.a,"alpha","Existing")])
        self.assertEqual(self.reg.resolve("alpha"),original)

    def test_old_path_memory_stays_private(self):
        self.repo(self.a)
        Project(self.a,self.hub.cfg,home=self.reg.home)
        with self.assertRaisesRegex(ValueError,"历史"):
            self.call("link",items=[self.item(self.a)])

    def test_no_nested_init(self):
        self.repo(self.a)
        with self.assertRaises(ValueError):
            self.call("init",items=[self.item(self.parent)])
        with self.assertRaises(ValueError):
            self.call("create",items=[self.item(self.a/"child")])
        self.assertFalse((self.a/"child").exists())
        self.assertFalse((self.parent/".git").exists())

    def test_symlinks_not_followed(self):
        self.repo(self.b)
        try:
            self.a.symlink_to(self.b,target_is_directory=True)
        except OSError:
            self.skipTest("Local symlink creation unavailable")
        for op,path in [("link",self.a),("create",self.a/"child")]:
            with self.assertRaises(ValueError):
                self.call(op,items=[self.item(path)])
        self.assertEqual(len(self.call("scan",parent=str(self.parent))["candidates"]),1)
        self.assertFalse((self.b/"child").exists())

    def test_init_error_preserves_files(self):
        self.a.mkdir()
        (self.a/"local").touch()
        with patch("onboarding.subprocess.run",side_effect=subprocess.TimeoutExpired("git",10)):
            with self.assertRaisesRegex(ValueError,"Git"):
                self.call("init",items=[self.item(self.a)])
        self.assertTrue((self.a/"local").is_file())
        self.assertFalse(self.reg.rows())


class ConsentTest(unittest.TestCase):
    def test_windows_yes_no_in_isolated_helper(self):
        # Stub the native dialog itself, leave the subprocess and UTF-8 pipes intact.
        run = subprocess.run
        message = "中文目录 A & B"
        for response in (6,7,0):
            def simulate(argv,**kwargs):
                preamble = f"""
import sys, ctypes, types
sys.platform = 'win32'
def dialog(owner, body, title, flags):
    assert body == {message!r} and flags & 0x100
    return {response}
ctypes.windll = types.SimpleNamespace(user32=types.SimpleNamespace(MessageBoxW=dialog))
"""
                return run([*argv[:-1],preamble + argv[-1]],**kwargs)
            with patch("onboarding.subprocess.run",side_effect=simulate):
                self.assertEqual(onboarding.ask(message),response==6)

    def test_only_exact_yes_from_ui(self):
        with patch("onboarding.subprocess.run") as run:
            for output in [b"",b"yes",b"yes\n"]:
                run.return_value = subprocess.CompletedProcess([],0,output)
                self.assertEqual(onboarding.ask("核对目录"),output==b"yes")
            self.assertEqual(run.call_args.kwargs["input"],"核对目录".encode())
            run.side_effect = subprocess.TimeoutExpired("ui",45)
            with self.assertRaisesRegex(ValueError,"超时"):
                onboarding.ask("test")
