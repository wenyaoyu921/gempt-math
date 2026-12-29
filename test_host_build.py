"""No real model, network or project build. Use a disposable registered project."""
import json
from pathlib import Path
import subprocess
import threading
import time
import unittest
import zipfile
from contextlib import nullcontext
from unittest.mock import patch

import console
import gempt
import host_build as hb
from hub import Hub
import repo_check as rc
import test_development as fixture
import workspace as ws


class Builds(unittest.TestCase):
    setUp=fixture.DevelopmentTest.setUp
    ui=fixture.DevelopmentTest.ui
    save=fixture.DevelopmentTest.save

    def status(self):
        return Hub(self.cfg,self.reg).dispatch("project_status",dict(project="demo"))

    def setup_launch(self,run,consent=True):
        script=self.root/"gradlew.bat"
        script.write_text("not run")
        jdk=self.base/"trusted jbr"
        (jdk/"bin").mkdir(parents=True)
        for name in ("java.exe","javac.exe"):
            (jdk/"bin"/name).touch()
        self.enterContext(patch("host_tools.candidates",return_value=[("jdk",jdk)]))
        self.enterContext(patch("host_build.launcher",return_value=script))
        self.enterContext(patch("host_build.consent",return_value=consent))
        return self.enterContext(patch("host_build.run",side_effect=run))

    def finish(self):
        for _ in range(500):
            with hb.LOCK:
                if not hb.ACTIVE:
                    return self.ui()["last_host_build"]
            time.sleep(.02)
        self.fail("worker did not finish")

    def test_explicit_opt_in(self):
        with self.assertRaises(ValueError):
            self.ui("host_build",command="other")
        with self.assertRaises(ValueError):
            self.ui("host_build",script="other")
        run=self.setup_launch(None,False)
        with self.assertRaises(ValueError):
            self.ui("host_build")
        self.reg.change("demo","read-only")
        self.key["binding"]=self.reg.resolve("demo")["binding"]
        with self.assertRaises(ValueError):
            self.ui("host_build")
        run.assert_not_called()
        self.assertIsNone(self.status()["last_host_build"])

    def test_stop_and_lock(self):
        def run(root,script,cache,stop,log,tools):
            self.assertFalse(cache.is_relative_to(self.root))
            stop.wait(15)
            return "cancelled",None
        self.setup_launch(run)
        self.ui("host_build")
        a=self.status()["last_host_build"]
        try:
            self.assertEqual(a["state"],"running")
            with self.assertRaises(ValueError):
                self.ui("host_build")
            with self.assertRaises(ValueError):
                self.ui("host_cancel",id=a["id"]+1)
            with self.assertRaises(ValueError):
                self.save(self.on)
            with self.assertRaises(ValueError):
                self.ui("access",access="read-only")
            with self.assertRaises(ValueError):
                gempt.Project(self.root,self.cfg,home=self.reg.home).act("check",0,"math","stop")
        finally:
            self.ui("host_cancel",id=a["id"])
            result=self.finish()
        self.assertEqual(result["state"],"cancelled")
        self.assertEqual(self.status()["counts"],{})

    def test_build_and_old_artifact(self):
        def run(root,script,cache,stop,log,tools):
            path=root/hb.APK
            if not path.exists():
                path.parent.mkdir(parents=True)
                with zipfile.ZipFile(path,"w") as z:
                    z.writestr("classes.dex","fake")
                    z.writestr("AndroidManifest.xml","fake")
            return "completed",0
        self.setup_launch(run)
        self.ui("host_build")
        a=self.finish()
        self.assertEqual(a["state"],"built")
        self.assertEqual(len(a["apk"]["sha256"]),64)
        self.ui("host_build")
        b=self.finish()
        self.assertEqual(b["state"],"unchanged")
        self.assertEqual(a["apk"],b["apk"])
        self.assertNotEqual(a["id"],b["id"])
        self.assertNotIn("error_excerpt",self.status()["last_host_build"])
        subprocess.run(["git","symbolic-ref","HEAD","refs/heads/new"],cwd=self.root,check=True)
        self.assertIsNone(self.status()["last_host_build"])
        with self.assertRaises(ValueError):
            self.ui("host_build")

    def test_missing_or_bad_apk_is_unverified(self):
        self.setup_launch(lambda *args:("completed",0))
        self.ui("host_build")
        self.assertEqual(self.finish()["state"],"unverified")
        path=self.root/hb.APK
        path.parent.mkdir(parents=True)
        path.write_bytes(b"not an archive")
        self.ui("host_build")
        self.assertEqual(self.finish()["state"],"unverified")

    def test_failed_and_share_revocation(self):
        def fail(root,script,cache,stop,log,tools):
            log.write(b"FAILURE: error\nhttps://example.org/path\ntoken=private\n")
            return "failed",1
        self.setup_launch(fail)
        self.ui("host_build")
        b=self.finish()
        self.assertEqual(b["state"],"failed")
        self.assertNotIn("private",b["error_excerpt"])
        self.assertNotIn("example.org",b["error_excerpt"])
        self.assertNotIn("error_excerpt",self.status()["last_host_build"])
        with self.assertRaises(ValueError):
            self.ui("host_share",share=True,id=b["id"]+1)
        self.ui("host_share",share=True,id=b["id"])
        self.assertIn("FAILURE",self.status()["last_host_build"]["error_excerpt"])
        self.ui("host_share",share=False,id=b["id"])
        self.assertNotIn("error_excerpt",self.status()["last_host_build"])

    def test_interrupted(self):
        with gempt.Project(self.root,self.cfg,home=self.reg.home).db() as db:
            db.execute("INSERT INTO host_builds(binding,state,summary) VALUES(?,'running','{}')",(self.key["binding"],))
        self.assertEqual(self.status()["last_host_build"]["state"],"interrupted")

    def test_fixed_repository_probe(self):
        calls=[]
        class Client:
            def request(self,method,args):
                calls.append(args)
                return dict(exitCode=0,stdout=json.dumps(dict(zip(rc.HOSTS,["302","dns","tls","403"]))))
        with patch("native.isolated",return_value=nullcontext(Client())):
            with self.assertRaises(ValueError):
                self.ui("repo_check")
            self.save(self.on)
            with self.assertRaises(ValueError):
                self.ui("repo_check",host="other")
            self.assertFalse(calls)
            report=self.ui("repo_check")
            self.assertTrue(calls[0]["sandboxPolicy"]["networkAccess"])
            self.assertEqual(calls[0]["command"][-4:],list(rc.HOSTS))
            self.assertEqual(self.status()["last_repo_check"],report)
            self.assertEqual(report["hosts"][rc.HOSTS[1]],"dns")
            self.assertIsNone(self.save(self.off)["last_repo_check"])

    def test_bad_network_result(self):
        class Bad:
            def request(self,*a):
                return dict(exitCode=0,stdout='{"other":"do not forward"}')
        self.save(self.on)
        with patch("native.isolated",return_value=nullcontext(Bad())):
            report=self.ui("repo_check")
        self.assertEqual(report["stage"],"probe")
        self.assertEqual(report["hosts"],{})
    def insert_build(self,shared=False):
        with gempt.Project(self.root,self.cfg,home=self.reg.home).db() as db:
            return db.execute("""INSERT INTO host_builds(binding,state,summary,detail,shared)
                VALUES(?,'failed','{"task":":app:assembleDebug","exit_code":1}','test issue',?)""",
                (self.key["binding"],shared)).lastrowid

    def test_read_shared_error_and_revoke(self):
        hub=Hub(self.cfg,self.reg)
        def read(**extra):
            return hub.dispatch("build_status",dict(self.key,**extra))
        self.assertEqual(read()["sharing"],"no_build")
        ident=self.insert_build()
        self.assertEqual(read()["sharing"],"not_shared")
        self.assertNotIn("test issue",json.dumps(read()))
        self.ui("host_share",id=ident,share=True)
        self.assertIsNone(self.ui()["last_host_build"]["hub_read"])
        reply=read(build_id=ident)
        self.assertEqual(reply["hub_version"],gempt.VERSION)
        self.assertIs(reply["restart_required"],False)
        self.assertEqual(reply["sharing"],"shared")
        self.assertEqual(reply["last_host_build"]["error_excerpt"],"test issue")
        self.assertEqual(self.ui()["last_host_build"]["hub_read"]["tool"],"build_status")
        self.ui("host_share",id=ident,share=False)
        self.assertNotIn("test issue",json.dumps(read()))
        self.ui("host_share",id=ident,share=True)
        self.assertIsNone(self.ui()["last_host_build"]["hub_read"])
        self.assertEqual(self.status()["last_host_build"]["error_excerpt"],"test issue")
        self.assertEqual(self.ui()["last_host_build"]["hub_read"]["tool"],"project_status")
        self.assertFalse(self.status()["counts"])

    def test_build_mismatch_and_project_boundary(self):
        hub=Hub(self.cfg,self.reg)
        ident=self.insert_build(True)
        self.insert_build(True)
        result=hub.dispatch("build_status",dict(self.key,build_id=ident))
        self.assertEqual(result["sharing"],"different_build")
        self.assertIsNone(result["last_host_build"])
        self.assertIsNone(self.ui()["last_host_build"]["hub_read"])
        for bad in (None,True,0,"2"):
            with self.assertRaises(ValueError):
                hub.dispatch("build_status",dict(self.key,build_id=bad))
        with self.assertRaises(ValueError):
            hub.dispatch("build_status",dict(self.key,project="other"))
        with self.assertRaises(ValueError):
            hub.dispatch("build_status",dict(self.key,share=True))
        subprocess.run(["git","symbolic-ref","HEAD","refs/heads/new"],cwd=self.root,check=True)
        with self.assertRaises(ValueError):
            hub.dispatch("build_status",self.key)
        new=dict(self.key,binding=self.reg.resolve("demo")["binding"])
        self.assertEqual(hub.dispatch("build_status",new)["sharing"],"no_build")

    def test_stale_process_reports_version_and_no_excerpt(self):
        ident=self.insert_build()
        with gempt.Project(self.root,self.cfg,home=self.reg.home).db() as db:
            db.execute("UPDATE host_builds SET detail='' WHERE id=?",(ident,))
        with patch("hub.VERSION","0.0.1"):
            response=self.status()
        self.assertIs(response["restart_required"],True)
        self.assertEqual(response["installed_version"],gempt.VERSION)
        self.assertEqual(response["sharing"],"no_excerpt")
        self.assertNotIn("error_excerpt",response["last_host_build"])
