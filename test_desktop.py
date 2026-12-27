"""Launch and re-open without accessing the user's desktop or starting a browser."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import console
import desktop
from hub import Hub
from projects import Registry


class DesktopTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.app=self.base/"工具 & test"
        self.app.mkdir()
        (self.app/"config.toml").touch()
        self.reg=Registry(self.base/"state")
        replaced=patch("desktop.APP",self.app)
        replaced.start()
        self.addCleanup(replaced.stop)

    def test_shortcuts_paths_as_data(self):
        with patch.object(sys,"platform","win32"), patch.dict(os.environ,SystemRoot=str(self.base)), \
             patch("builtins.print"), patch("desktop.subprocess.run") as run:
            run.return_value.returncode=0
            for operation in ("install","remove"):
                self.assertTrue(desktop.shortcuts(operation))
                env=run.call_args.kwargs["env"]
                self.assertEqual(env["GEMPT_LINK_OP"],operation)
                self.assertEqual(env["GEMPT_SCRIPT"],str(self.app/"console.py"))
                command=run.call_args.args[0][-1]
                self.assertNotIn(str(self.app),command)
                self.assertIn("DesktopDirectory",command)
                self.assertIn("Programs",command)
                self.assertIn("Unmanaged shortcut",command)
                self.assertNotIn("http:",command)
                self.assertNotIn("ExecutionPolicy",command)
            run.return_value.returncode=1
            with self.assertRaises(ValueError):
                desktop.shortcuts()
            with self.assertRaises(ValueError):
                desktop.shortcuts("arbitrary")

    def test_open_tool_no_arguments_or_secret(self):
        hub=Hub({},self.reg)
        with patch.object(sys,"platform","win32"),patch("subprocess.CREATE_NO_WINDOW",1,create=True), \
             patch("desktop.subprocess.Popen") as spawn:
            spawn.return_value.wait.side_effect=subprocess.TimeoutExpired("pythonw",0.6)
            for args in (dict(url="other"),dict(project="test"),dict(command="other")):
                with self.assertRaises(ValueError):
                    hub.dispatch("open_console",args)
            spawn.assert_not_called()
            result=hub.dispatch("open_console",{})
            self.assertEqual(result["status"],"requested")
            self.assertNotIn("http",json.dumps(result))
            self.assertEqual(spawn.call_args.args[0][1:],["-E","-s",str(self.app/"console.py"),"--desktop"])
            for pipe in ("stdin","stdout","stderr"):
                self.assertEqual(spawn.call_args.kwargs[pipe],subprocess.DEVNULL)
            self.assertFalse(self.reg.rows())
            spawn.return_value.wait.side_effect=None
            spawn.return_value.wait.return_value=1
            with self.assertRaises(ValueError):
                hub.dispatch("open_console",{})

    def test_upgrade_releases_event_before_waiting_for_exit(self):
        with patch.object(sys,"platform","win32"), patch("desktop.WindowsEvent") as make, \
             patch("desktop.ctypes.windll",create=True) as dll:
            event=make.return_value
            event.existing=True
            def retry(*args):
                event.close.assert_called_once()
                event.existing=False
                return 4
            dll.user32.MessageBoxW.side_effect=retry
            desktop.ensure_console_closed()
            self.assertEqual(make.call_count,2)
            event.signal.assert_called_once()
            self.assertEqual(event.close.call_count,2)

    def test_upgrade_cancel_does_not_force_exit(self):
        with patch.object(sys,"platform","win32"), patch("desktop.WindowsEvent") as make, \
             patch("desktop.ctypes.windll",create=True) as dll:
            make.return_value.existing=True
            dll.user32.MessageBoxW.return_value=2
            with self.assertRaisesRegex(ValueError,"Console still open"):
                desktop.ensure_console_closed()
            make.return_value.close.assert_called_once()

    def test_repeated_open_does_not_start_a_server(self):
        with patch.object(sys,"platform","win32"), patch("desktop.WindowsEvent") as make, \
             patch("console.server") as serve, patch("console.APP",self.app):
            event=make.return_value
            event.existing=True
            console.main(background=True)
            serve.assert_not_called()
            event.signal.assert_called_once()
            event.close.assert_called_once()

    def test_owner_reopens_identical_url(self):
        with patch.object(sys,"platform","win32"),patch("desktop.WindowsEvent") as make, \
             patch("console.APP",self.app),patch("console.Registry",return_value=self.reg), \
             patch("console.show") as show,patch("console.load_config",return_value={}), \
             patch("console.server") as serve,patch("builtins.print") as log:
            event=make.return_value
            event.existing=False
            event.pending.side_effect=[False,True,False]
            srv=serve.return_value.__enter__.return_value
            srv.local="127.0.0.1:1234"
            srv.key="sample"
            def loop(**kwargs):
                for _ in range(3):
                    srv.service_actions()
            srv.serve_forever.side_effect=loop
            console.main(background=True)
            self.assertEqual([c.args for c in show.call_args_list],[("http://127.0.0.1:1234/#sample",)]*2)
            event.close.assert_called_once()
            log.assert_not_called()

    def test_exit_needs_authentication(self):
        with console.server(self.reg,{}) as srv:
            thread=threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            def request(key,payload=None):
                conn=HTTPConnection(srv.local,timeout=5)
                try:
                    if payload is None:
                        conn.request("GET","/gempt.ico")
                    else:
                        headers={"Content-Type":"application/json","X-GemPT":key,"Origin":"http://"+srv.local}
                        conn.request("POST","/api",json.dumps(payload),headers)
                    resp=conn.getresponse()
                    return resp.status,resp.read()
                finally:
                    conn.close()
            try:
                payload={"action":"exit_console"}
                self.assertEqual(request("wrong",payload)[0],403)
                self.assertEqual(request(srv.key,dict(payload,project="other"))[0],400)
                self.assertTrue(thread.is_alive())
                self.assertEqual(request(srv.key)[1][:4],bytes([0,0,1,0]))
                status,data=request(srv.key,payload)
                self.assertEqual((status,json.loads(data)),(200,dict(stopped=True)))
                thread.join(3)
                self.assertFalse(thread.is_alive())
            finally:
                srv.shutdown()
                thread.join(3)

    if sys.platform=="win32":
        def test_windows_kernel_notification(self):
            with desktop.instance() as pending:
                self.assertFalse(pending())
                with desktop.instance() as second:
                    self.assertIsNone(second)
                self.assertTrue(pending())
                self.assertFalse(pending())
            with desktop.instance() as pending:
                self.assertFalse(pending())
