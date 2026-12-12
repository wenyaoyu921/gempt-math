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
from projects import Registry


def bindings(p,branch,task=None):
    """Derive bindings from committed reports: no second source of truth on crash."""
    params=[branch]
    where="json_extract(payload, '$.transport')='app-server' AND json_extract(payload,'$.branch')=?"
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
    slots=bindings(p,branch,task)
    slot=next((s for s in slots if s["role"]==role),None)
    if mode=="temporary" or (not slots and not mode):
        return None
    if mode=="fork":
        require(source, "Specify a source UUID explicitly")
        source=native.thread_id(source)
        require(any(x["thread_id"]==source and x["role"]==role and x["completed"]
                    for x in bindings(p,branch)) or permitted(p,branch,task,role,source),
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
