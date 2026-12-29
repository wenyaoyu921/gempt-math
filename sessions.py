"""Project-local session lookup and explicit opt-in to import one native conversation."""
import argparse
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

from gempt import Project, require
import native
import workspace as ws
from evidence import redact
from projects import Registry


def choices(db,branch):
    """Only offer threads already used successfully by GemPT on this branch."""
    rows=db.execute("""SELECT a.task,a.report_seq,e.at,
        json_extract(a.payload,'$.thread_id') AS tid,
        json_extract(a.payload,'$.role') AS role
        FROM audits a JOIN events e ON a.report_seq=e.seq AND a.task=e.task
        WHERE json_extract(a.payload,'$.transport')='app-server'
        AND json_extract(a.payload,'$.branch')=?
        AND json_extract(a.payload,'$.turn_completed')=1
        AND json_extract(a.payload,'$.thread_id') IS NOT NULL
        ORDER BY a.report_seq DESC""",(branch,))
    found={}
    for row in rows:
        try:
            ident=native.thread_id(row["tid"])
        except ValueError:
            continue
        if ident not in found:
            found[ident]=dict(task=row["task"],seq=row["report_seq"],at=row["at"],role=row["role"])
    return found


def ensure_idle(db):
    require(not ws.building(db),"本机构建中，请稍后重试")
    require(not db.execute("""SELECT 1 FROM events WHERE state='running' AND seq IN
        (SELECT max(seq) FROM events GROUP BY task) LIMIT 1""").fetchone(),"请在本项目空闲时切换对话")


def select_main(db,meta,selection,previous):
    binding=meta["binding"]
    require(previous==ws.project_thread(db,binding),"对话设置已变动，请刷新")
    ensure_idle(db)
    db.executemany("DELETE FROM handoffs WHERE binding=?",
                   [(binding,)]+[(binding+":"+role,) for role in ws.ROLES])
    db.executemany("DELETE FROM project_threads WHERE binding=?",
                   [(binding+":"+role,) for role in ws.ROLES])
    if selection=="off":
        db.execute("DELETE FROM project_threads WHERE binding=?",(binding,))
        return
    if selection=="roles":
        db.executemany("INSERT INTO project_threads(binding,thread_id) VALUES(?,'')",
                       [(binding+":"+role,) for role in ws.ROLES])
        ident="roles"
    elif selection=="new":
        ident=""
    else:
        require(isinstance(selection,str) and selection in choices(db,meta["branch"]),
                "请选择本项目当前分支的已有 GemPT 对话")
        ident=selection
    db.execute("INSERT OR REPLACE INTO project_threads(binding,thread_id) VALUES(?,?)",(binding,ident))


def handoff(db,meta,source_seq,reason,summary):
    """Stage context for one replacement, without launching any turns."""
    require(type(source_seq) is int and 0<source_seq<2**63,"Provide the latest report sequence")
    require(reason in ("user_request","context_limit","context_loss"),"Invalid handoff reason")
    require(isinstance(summary,str) and 0<len(summary.strip())<=1400 and redact(summary)==summary,
            "Use 1–1400 characters without credentials")
    row=db.execute("""SELECT a.payload FROM audits a JOIN events e ON e.seq=a.report_seq
                      AND e.task=a.task WHERE a.report_seq=?""",(source_seq,)).fetchone()
    require(row,"No source report")
    record=json.loads(row["payload"])
    role=record.get("role")
    require(record.get("branch")==meta["branch"] and role in ws.ROLES and
            record.get("transport")=="app-server","Wrong branch or source")
    key=meta["binding"]
    main=ws.project_thread(db,key)
    if main["mode"]=="roles":
        key+=":"+role
        main=main["roles"][role]
    ident=record.get("thread_id") or record.get("requested_thread")
    require(main["mode"]=="resume" and main["thread_id"]==ident and not main["handoff_seq"],
            "Select the active project conversation and check pending handoff")
    last=db.execute("""SELECT max(report_seq) FROM audits WHERE
        coalesce(json_extract(payload,'$.thread_id'),json_extract(payload,'$.requested_thread'))=?""",
        (ident,)).fetchone()[0]
    require(last==source_seq,"Read the latest report before handoff")
    if reason!="user_request":
        require(not record.get("helper_exit_nonzero") and not record.get("helper_launch_canceled")
                and not record.get("patch_failed") and (not record.get("counted_as_failure")
                or (reason=="context_limit" and record.get("context_limit"))),
                "Resolve execution failures without switching threads")
        if reason=="context_loss":
            require(record.get("turn_completed"),"Verify the context loss against a completed turn")
        else:
            require(record.get("context_limit"),"No confirmed context limit")
    db.execute("INSERT INTO handoffs VALUES(?,?,?,?)",(key,source_seq,reason,summary.strip()))
    db.execute("UPDATE project_threads SET thread_id='' WHERE binding=?",(key,))
    return dict(staged=True,source_seq=source_seq,role=role,dispatched=False)


def mark_main(p,binding,expected,ident):
    with p.db() as db:
        db.execute("BEGIN IMMEDIATE")
        changed=db.execute("UPDATE project_threads SET thread_id=?,rename=0 WHERE binding=? AND thread_id=?",
                           (ident,binding,expected)).rowcount
        require(changed==1,"主对话已变更，请核查控制台")
        if ident!="starting":
            db.execute("INSERT OR IGNORE INTO shared_threads VALUES(?)",(ident,))


def bindings(p,branch,task=None,*,private=False):
    """Derive bindings from committed reports: no second source of truth on crash."""
    params=[branch]
    where="json_extract(payload, '$.transport')='app-server' AND json_extract(payload,'$.branch')=?"
    if private:
        # Don't bleed a shared conversation into per-task routing after opt-out.
        where+=""" AND json_extract(payload,'$.project_thread') IS NOT 1
                   AND NOT EXISTS (SELECT 1 FROM shared_threads s
                       WHERE s.thread_id=coalesce(json_extract(payload,'$.thread_id'),
                                                  json_extract(payload,'$.requested_thread')))"""
    if task is not None:
        where+=" AND task=?"
        params.append(task)
    query=f"""SELECT task, report_seq, json_extract(payload,'$.role') role,
                  coalesce(json_extract(payload,'$.thread_id'),
                           json_extract(payload,'$.requested_thread')) thread_id,
                  json_extract(payload,'$.session_op') operation,
                  json_extract(payload,'$.model') model,
                  json_extract(payload,'$.turn_completed') completed
              FROM audits WHERE {where} ORDER BY report_seq DESC"""
    slots={}
    with p.db() as db:
        for row in db.execute(query,params):
            key=(row["task"],row["role"])
            if key not in slots:
                slots[key]=dict(row)
    return list(slots.values())


def choose(p,branch,task,role,mode,source):
    slots=bindings(p,branch,task,private=True)
    slot=next((s for s in slots if s["role"]==role),None)
    if mode=="temporary" or (not slots and not mode):
        return None
    if mode=="fork":
        require(source, "Specify a source UUID explicitly")
        source=native.thread_id(source)
        require(any(x["thread_id"]==source and x["role"]==role and x["completed"]
                    for x in bindings(p,branch,private=True)) or permitted(p,branch,task,role,source),
                "External conversation needs explicit local approval for this task and role")
        return "fork",source
    if mode=="fresh" or slot is None:
        return "start",None
    require(slot["thread_id"],"No recoverable thread ID. Use fresh explicitly after checking the failure.")
    return "resume",slot["thread_id"]


def permits_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS fork_permission(
        branch TEXT, task TEXT, role TEXT, source TEXT, expires INTEGER,
        PRIMARY KEY(branch,task,role))""")


def permitted(p,branch,task,role,source):
    with p.db() as db:
        permits_table(db)
        cur=db.execute("""DELETE FROM fork_permission WHERE branch=? AND task=? AND role=?
                          AND source=? AND expires>unixepoch()""",(branch,task,role,source))
        return cur.rowcount==1


def permit(p,branch,task,role,source):
    require(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",task),"Invalid task")
    require(role in ("discuss","math","work"),"Invalid role")
    source=native.thread_id(source)
    with native.isolated(p.root,25) as client:
        client.inspect(source)
    with p.db() as db:
        permits_table(db)
        db.execute("INSERT OR REPLACE INTO fork_permission VALUES(?,?,?,?,unixepoch()+900)",
                   (branch,task,role,source))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    subs=parser.add_subparsers(dest="action",required=True)
    subs.add_parser("candidates").add_argument("project")
    subs.add_parser("check").add_argument("project")
    auth=subs.add_parser("allow-fork")
    auth.add_argument("project")
    auth.add_argument("task")
    auth.add_argument("role",choices=("discuss","math","work"))
    auth.add_argument("thread")
    opts=parser.parse_args()
    try:
        reg=Registry()
        meta=reg.resolve(opts.project)
        root=Path(meta["root"])
        if opts.action=="check":
            with native.isolated(root,25):
                print("Native handshake/config OK. No thread opened or model turn sent.")
        elif opts.action=="candidates":
            with native.isolated(root,25) as cli:
                print(json.dumps(cli.candidates(),indent=2))
        else:
            require(opts.role!="work" or meta["access"]=="work","Read-only project")
            permit(Project(root,{},home=reg.home),meta["branch"],opts.task,opts.role,opts.thread)
            print("One fork allowed for 15 minutes. No model turn sent.")
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
