"""No installed Android tools required. No toolchain binary runs here."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import host_build as hb
import host_tools as ht
from hub import Hub
import test_development as fixture


class HostPaths(unittest.TestCase):
    ui=fixture.DevelopmentTest.ui

    def setUp(self):
        fixture.DevelopmentTest.setUp(self)
        self.enterContext(patch("sandbox_check.WINDOWS",True))
        self.jdk=self.base/"开发 tools"/"jbr"
        self.sdk=self.base/"sdk"
        self.bat=self.home/".gradle/wrapper/dists/gradle-9-bin/abc/gradle-9/bin/gradle.bat"
        (self.sdk/"platforms").mkdir(parents=True)
        for file in (self.jdk/"bin/java.exe",self.jdk/"bin/javac.exe",self.bat):
            file.parent.mkdir(parents=True,exist_ok=True)
            file.touch()
        self.paths=dict(jdk=str(self.jdk),sdk=str(self.sdk),gradle=str(self.bat))
        self.blank=dict.fromkeys(ht.KEYS,"")
        self.enterContext(patch("host_tools.studio_locations",return_value=[self.jdk]))

    def save(self,values):
        self.ui("save_host_paths",paths=values,previous=self.blank)

    def test_invalid_home_recovery_and_environment(self):
        with patch.dict(os.environ,JAVA_HOME=str(self.base/"missing"),PATH="initial",
                        ANDROID_HOME=str(self.sdk),ANDROID_SDK_ROOT="old"):
            with patch.dict(os.environ,ProgramFiles=str(self.base)):
                auto=ht.resolve(self.blank,[])
            self.assertEqual(auto,dict(self.paths,gradle=""))
            env=ht.environment(self.cache,auto)
            self.assertEqual(env["JAVA_HOME"],str(self.jdk))
            self.assertEqual(env["ANDROID_HOME"],str(self.sdk))
            self.assertEqual(env["ANDROID_SDK_ROOT"],str(self.sdk))
            self.assertEqual(env["PATH"].split(os.pathsep)[0],str(self.jdk/"bin"))
            self.assertEqual(os.environ["PATH"],"initial")
            self.assertEqual(os.environ["ANDROID_SDK_ROOT"],"old")
            self.assertNotEqual(os.environ["JAVA_HOME"],env["JAVA_HOME"])

    def test_suggestions_isolation_stale_and_privacy(self):
        info=self.ui("host_paths")
        self.assertIn(str(self.bat),info["found"]["gradle"])
        self.assertIn(str(self.jdk),info["found"]["jdk"])
        self.assertEqual(info["saved"],self.blank)
        self.save(self.paths)
        self.assertEqual(self.ui("host_paths")["saved"],self.paths)
        with self.assertRaises(ValueError):
            self.save(self.blank)
        status=Hub(self.cfg,self.reg).dispatch("project_status",dict(project="demo"))
        self.assertNotIn("jbr",json.dumps(status))
        subprocess.run(["git","symbolic-ref","HEAD","refs/heads/other"],cwd=self.root,check=True)
        self.key["binding"]=self.reg.resolve("demo")["binding"]
        self.assertEqual(self.ui("host_paths")["saved"],self.blank)

    def test_invalid_rejected_before_approval(self):
        for k,v in (("gradle",self.jdk/"bin/java.exe"),("sdk",self.jdk),
                    ("jdk",self.root),("jdk",self.jdk/"bin"),("jdk",self.base/"missing"),
                    ("gradle",str(self.bat)+" & extra")):
            with self.subTest(k=k),self.assertRaises(ValueError):
                self.save(dict(self.paths,**{k:str(v)}))
        self.save(self.paths)
        (self.jdk/"bin/java.exe").unlink()
        with patch("host_build.consent") as ask,self.assertRaises(ValueError):
            self.ui("host_build")
        ask.assert_not_called()

    def test_missing_jdk_blocks_before_file_dialog(self):
        with patch("host_tools.candidates",return_value=[]),patch("host_build.launcher") as launcher:
            with self.assertRaisesRegex(ValueError,"JDK"):
                self.ui("host_build")
            launcher.assert_not_called()

    def test_file_choice_persisted_only_after_confirmation(self):
        self.save(dict(self.paths,gradle=""))
        with patch("host_build.launcher",return_value=self.bat),patch("host_build.consent",return_value=False):
            with self.assertRaises(ValueError):
                self.ui("host_build")
        self.assertFalse(self.ui("host_paths")["saved"]["gradle"])
        with patch("host_build.launcher",return_value=self.bat),patch("host_build.consent",return_value=True),patch(
                "host_build.run",return_value=("failed",9009)) as run:
            self.ui("host_build")
            import time
            for _ in range(500):
                with hb.LOCK:
                    if not hb.ACTIVE:
                        break
                time.sleep(.02)
            self.assertEqual(run.call_args.args[-1],self.paths)
        self.assertEqual(self.ui("host_paths")["saved"],self.paths)
