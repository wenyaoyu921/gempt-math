import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import gempt


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"project"
        self.root.mkdir()
        self.cfg=dict(math="reason",work="code",daily=8,rounds=6,timeout=15,chars=48000)
        self.p=gempt.Project(self.root,self.cfg,home=self.root.parent/"home")

    def cli(self,text,events):
        def run(cmd,**kwargs):
            if text is not None:
                Path(cmd[cmd.index("-o")+1]).write_text(text,encoding="utf8")
            out=b"\n".join(json.dumps(e).encode() for e in events)
            return subprocess.CompletedProcess(cmd,0,out,b"")
        with patch("gempt.shutil.which",return_value="codex"),patch("gempt.subprocess.run",side_effect=run):
            return self.p.act("example",0,"discuss","compare",False)

    def test_full_cli_recovery_after_reopen_and_page_bounds(self):
        text=("讨论 αβ 🧮\n"*3500)+"末尾"
        row=self.cli(text,[dict(type="turn.completed")])
        self.assertEqual(row["state"],"discussion")
        self.assertTrue(row["preview"])
        self.assertLessEqual(len(row["note"]),4000)
        self.assertTrue(row["note"].endswith("末尾"))
        p=gempt.Project(self.root,self.cfg,home=self.root.parent/"home")
        seq=row["report_seq"]
        audit=p.evidence("example",seq)
        self.assertEqual(audit["report_sha256"],hashlib.sha256(text.encode()).hexdigest())
        offset=row["next_offset"]
        parts=[]
        while offset is not None:
            page=p.history("example",seq,offset,1234)
            self.assertEqual(page["total_chars"],len(text))
            parts.append(page["text"])
            offset=page["next_offset"]
        self.assertEqual("".join(parts),text)
        for args in [("other",seq),("example",seq-1),("example",seq,-1),("example",seq,len(text)),
                     ("example",seq,0,6001),("example",seq,0,0),("example",True)]:
            with self.assertRaises(ValueError):
                p.history(*args)
        self.assertEqual(len(p.history("example")),2)

    def test_jsonl_explicit_final_only(self):
        item=dict(type="agent_message",phase="final_answer",text="final body")
        row=self.cli(None,[dict(type="item.completed",item=item),dict(type="turn.completed")])
        self.assertEqual(row["note"],"final body")
        self.assertEqual(self.p.evidence("example",row["seq"])["report_source"],"jsonl_final")

    def test_empty_result_never_promotes_interim_text(self):
        item=dict(type="agent_message",phase="commentary",text="working")
        row=self.cli("  ",[dict(type="item.completed",item=item),dict(type="turn.completed")])
        self.assertEqual(row["state"],"failed")
        self.assertIn("Empty CLI",row["note"])
        with self.assertRaises(ValueError):
            self.p.report_text("example",row["seq"])

    def test_followup_keeps_decision_and_request(self):
        text="begin"+"x"*5000+"center"+"x"*5000+"end"
        row=self.cli(text,[])
        self.p.act("example",row["seq"],"decide","我的选择",False)
        with patch.object(self.p,"run",return_value="ok") as run:
            self.p.act("example",3,"math","继续",False)
            self.assertIn("center",run.call_args.args[3])
            self.cfg["chars"]=1000
            self.p.act("example",5,"math","再核查",False)
            prompt=run.call_args.args[3]
            self.assertLessEqual(len(prompt),1000)
            for word in ("我的选择","再核查","begin","end"):
                self.assertIn(word,prompt)
