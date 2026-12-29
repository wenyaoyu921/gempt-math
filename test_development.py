"""Offline permission, Android and live activity regression tests."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import android_check
import console
import development
import gempt
from hub import Hub
from projects import Registry
import sandbox_check as sc


class DevelopmentTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.home=self.base/"user"
        self.home.mkdir()
        env=patch.dict(os.environ,HOME=str(self.home),USERPROFILE=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        self.reg=Registry(self.home/".gempt")
        self.root=self.base/"测试 project"
        self.cache=self.base/"build data"
        self.cache.mkdir()
        for ident,path in (("demo",self.root),("other",self.base/"other")):
            subprocess.run(["git","init","-q",str(path)],check=True)
            self.reg.add(ident,ident,path,True)
        self.cfg=gempt.load_config(Path(__file__).with_name("config.example.toml"))
        self.meta=self.reg.resolve("demo")
        self.key=dict(project="demo",binding=self.meta["binding"])
        self.off=dict(network=False,gradle=False,roots=[])
        self.on=dict(network=True,gradle=True,roots=[str(self.cache)])

    def ui(self,action="snapshot",**kw):
        return console.api(self.reg,self.cfg,dict(self.key,action=action,**kw))

    def save(self,options):
        return self.ui("development",options=options,previous=self.ui()["development"])

    def test_binding_and_stale_requests(self):
        self.assertEqual(self.ui()["development"],self.off)
        self.save(self.on)
        self.assertTrue(Path(self.ui()["gradle_cache"]).is_dir())
        self.assertEqual(self.ui()["development"],self.on)
        self.assertEqual(console.api(self.reg,self.cfg,dict(action="snapshot",project="other"))["development"],self.off)
        with self.assertRaises(ValueError):
            self.ui("development",options=self.off,previous=self.off)
        subprocess.run(["git","symbolic-ref","HEAD","refs/heads/second"],cwd=self.root,check=True)
        self.assertEqual(self.ui()["development"],self.off)
        with self.assertRaises(ValueError):
            self.save(self.on)
        self.reg.change("demo","read-only")
        self.key["binding"]=self.reg.resolve("demo")["binding"]
        with self.assertRaises(ValueError):
            self.save(self.on)

    def test_reject_invalid_directory_and_options(self):
        for value in ("", ".", str(self.base),str(self.home),str(self.root),str(self.base/"other"),
                      str(self.reg.home),self.cache.anchor,str(self.cache/".."/"build data"),str(self.home/"missing")):
            with self.subTest(folder=value),self.assertRaises(ValueError):
                self.save(dict(self.off,roots=[value]))
        for option in (dict(self.off,network="true"),dict(self.off,command="test"),dict(self.off,roots=["x"]*5)):
            with self.assertRaises(ValueError):
                self.save(option)
        self.assertEqual(self.ui()["development"],self.off)

    def test_revalidate_directory_at_dispatch(self):
        self.save(self.on)
        self.cache.rmdir()
        with self.assertRaises(ValueError):
            development.validate(self.on,self.meta,self.reg)
        self.assertEqual(self.save(self.off)["development"],self.off)

    def test_sandbox_grant_work_only(self):
        opts=self.save(self.on)
        grant=development.validate(self.on,self.meta,self.reg)
        self.assertEqual(sc.policy("math",grant),dict(type="readOnly",networkAccess=False))
        self.assertEqual(sc.policy("work",grant)["writableRoots"],[str(self.cache),opts["gradle_cache"]])
        self.assertTrue(sc.policy("work",grant)["networkAccess"])
        self.assertFalse(sc.policy("work")["networkAccess"])

    def test_temporary_worker_arguments_and_events(self):
        self.save(self.on)
        record=gempt.RunRecord()
        record.grant=development.validate(self.on,self.meta,self.reg)
        seen=[]
        record.notify=lambda *args:seen.append(args)
        def run(cmd,**kw):
            self.assertIn("sandbox_workspace_write.network_access=true",cmd)
            self.assertEqual(cmd.count("--add-dir"),2)
            self.assertEqual(kw["env"]["GRADLE_USER_HOME"],record.grant["gradle_home"])
            self.assertIn("--ignore-user-config",cmd)
            self.assertIn("workspace-write",cmd)
            Path(cmd[cmd.index("-o")+1]).write_text("ok")
            kw["stdout"].write(b'{"type":"item.completed","item":{"type":"command_execution","command":"gradlew test","status":"completed","exit_code":0}}\n')
            return subprocess.CompletedProcess(cmd,0,None,b"")
        with patch("gempt.subprocess.run",side_effect=run),patch("gempt.shutil.which",return_value="codex"):
            self.assertEqual(gempt.execute(self.root,"code","work","example",10,record=record),"ok")
        self.assertIn("Gradle",seen[0][0])
        self.assertEqual(seen[0][1:],(1,0))

    def test_status_only_shows_actual_events(self):
        seen,finish=threading.Event(),threading.Event()
        def worker(root,model,role,prompt,timeout,effort,record):
            record.observe("item/completed",dict(type="fileChange",status="completed"))
            record.observe("item/started",dict(type="commandExecution",command="gradlew secret"))
            seen.set()
            finish.wait(10)
            return "ok"
        hub=Hub(self.cfg,self.reg,worker)
        params=dict(self.key,task="demo",version=0,action="work",note="test")
        result=hub.dispatch("act",params)
        try:
            self.assertTrue(seen.wait(5),result)
            with self.assertRaises(ValueError):
                self.save(self.on)
            row=hub.dispatch("history",dict(self.key,task="demo",brief=True))["result"]["tasks"][0]
            self.assertNotIn("secret",str(row))
            activity=row["activity"]
            self.assertEqual((activity["commands"],activity["patches"]),(0,1))
            self.assertEqual(self.ui()["tasks"][0]["activity"],activity)
        finally:
            finish.set()
            for _ in range(100):
                if self.ui()["tasks"][0]["state"]!="running":
                    break
                threading.Event().wait(.02)
        self.assertNotIn("activity",self.ui()["tasks"][0])

    def request(self,method,args):
        self.assertEqual(method,"command/exec")
        self.assertFalse(args["sandboxPolicy"]["networkAccess"])
        self.assertEqual(args["command"][1:5],["-I","-S","-B","-c"])
        env=dict(os.environ,JAVA_HOME="",PATH="",ProgramFiles=str(self.base),
                 ANDROID_HOME=str(self.base/"sdk"),GRADLE_USER_HOME=self.ui()["gradle_cache"])
        proc=subprocess.run(args["command"],cwd=self.root,env=env,capture_output=True,timeout=15)
        self.assertEqual(proc.returncode,0,proc.stderr)
        return dict(exitCode=0,stdout=proc.stdout.decode())

    def test_android_inventory_no_wrapper_execution(self):
        self.save(self.on)
        for file in ("gradlew","gradlew.bat","gradle/wrapper/gradle-wrapper.jar","gradle/wrapper/gradle-wrapper.properties"):
            path=self.root/file
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text("distributionUrl=https://example.invalid/gradle-9.2.1-bin.zip")
        for path in [self.base/"sdk"/"platforms"/"android-35"/"android.jar",
                     Path(self.ui()["gradle_cache"])/"caches/modules-2/files-2.1/androidx.room/room-runtime/1/abc/example.aar"]:
            path.parent.mkdir(parents=True,exist_ok=True)
            path.touch()
        with patch("native.isolated",return_value=nullcontext(self)):
            r=self.ui("android_check",folders=["app"])
            self.assertEqual(r["stage"],"inventory")
            for k in ("wrapper","cache_write","room","platform"):
                self.assertEqual(r["items"][k],"yes")
            self.assertEqual(r["items"]["compose"],"missing")
            self.assertFalse(list(self.root.rglob("gempt-*")))
            with self.assertRaises(ValueError):
                self.ui("android_check",folders=[],command="gradlew")
        status=Hub(self.cfg,self.reg).dispatch("project_status",dict(project="demo"))
        self.assertEqual(status["last_android_check"],r)
        self.assertEqual(status["counts"],{})
        self.assertIsNone(self.save(self.off)["last_android_check"])
