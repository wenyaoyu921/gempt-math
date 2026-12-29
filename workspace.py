"""Local project controls. All durable state lives beside the task log."""
import contextlib
import sqlite3
from pathlib import Path
import json
import math
import re

from evidence import redact

ROLES = ("discuss", "math", "work")
KINDS = ("constraint", "preference", "finding", "lesson")
MAX_CONTEXT = 4000


def check(ok, message):
    if not ok:
        raise ValueError(message)


DEFAULT_LIMITS = dict(rounds=50,daily=100,timeout=3600)
FAILURE_LIMIT = 3


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS build_reads(
        build_id INTEGER PRIMARY KEY, tool TEXT NOT NULL, version TEXT NOT NULL,
        at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("CREATE TABLE IF NOT EXISTS host_tools(binding TEXT PRIMARY KEY, paths TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS repo_checks(binding TEXT PRIMARY KEY, summary TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP)")
    db.execute("""CREATE TABLE IF NOT EXISTS host_builds(
        id INTEGER PRIMARY KEY, binding TEXT NOT NULL, state TEXT NOT NULL, summary TEXT NOT NULL,
        detail TEXT DEFAULT '', shared INTEGER DEFAULT 0, at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("CREATE TABLE IF NOT EXISTS development(binding TEXT PRIMARY KEY, options TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS android_checks(binding TEXT PRIMARY KEY, summary TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP)")
    db.execute("CREATE TABLE IF NOT EXISTS activity(run_seq INTEGER PRIMARY KEY, label TEXT, commands INTEGER, patches INTEGER, at TEXT DEFAULT CURRENT_TIMESTAMP)")
    # Additive upgrades: existing events and audit rows are never rewritten.
    db.execute("""CREATE TABLE IF NOT EXISTS memories(
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, body TEXT NOT NULL,
        task TEXT, seq INTEGER, active INTEGER NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(kind,body))""")
    db.execute("""CREATE TABLE IF NOT EXISTS routes(
        role TEXT PRIMARY KEY, model TEXT NOT NULL, effort TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS pending(
        id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT UNIQUE NOT NULL, version INTEGER,
        role TEXT, note TEXT, session TEXT, binding TEXT, model TEXT, effort TEXT,
        paused INTEGER DEFAULT 0, at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE IF NOT EXISTS controls(
        key TEXT PRIMARY KEY, value INTEGER NOT NULL)""")
    # Recovery must use the timeout in force at dispatch.
    db.execute("""CREATE TABLE IF NOT EXISTS run_timeouts(
        run_seq INTEGER PRIMARY KEY, seconds INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS project_threads(
        binding TEXT PRIMARY KEY, thread_id TEXT NOT NULL, rename INTEGER DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS handoffs(
        binding TEXT PRIMARY KEY, source_seq INTEGER, reason TEXT, summary TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS shared_threads(thread_id TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS read_checks(
        binding TEXT PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP, summary TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS write_checks(
        binding TEXT PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP, summary TEXT NOT NULL)""")


def live(db,seq):
    row=db.execute("SELECT label,commands,patches,at AS at_utc FROM activity WHERE run_seq=?",(seq,)).fetchone()
    return dict(row) if row else None


def repo_result(db,binding):
    row=db.execute("SELECT at,summary FROM repo_checks WHERE binding=?",(binding,)).fetchone()
    return dict(at_utc=row[0],**json.loads(row[1])) if row else None


def build_guard(path):
    # The OS drops this independent transaction on crash. The task DB stays responsive.
    db=sqlite3.connect(Path(path).with_name("building.sqlite3"),timeout=0,check_same_thread=False)
    try:
        db.execute("BEGIN IMMEDIATE")
        return db
    except BaseException:
        db.close()
        raise


def building(db):
    if not db.execute("SELECT 1 FROM host_builds WHERE state='running' LIMIT 1").fetchone():
        return False
    path=db.execute("PRAGMA database_list").fetchone()[2]
    try:
        with contextlib.closing(build_guard(path)):
            return False
    except sqlite3.OperationalError:
        return True


def host_result(db,binding,*,local=False):
    row=db.execute("SELECT * FROM host_builds WHERE binding=? ORDER BY id DESC LIMIT 1",(binding,)).fetchone()
    if not row:
        return None
    state=row["state"]
    if state=="running" and not building(db):
        state="interrupted"
    data=dict(id=row["id"],at_utc=row["at"],state=state,shared=bool(row["shared"]),**json.loads(row["summary"]))
    if local and row["shared"]:
        read=db.execute("SELECT tool,version,at AS at_utc FROM build_reads WHERE build_id=?",
                        (row["id"],)).fetchone()
        data["hub_read"]=dict(read) if read else None
    if local or row["shared"]:
        data["error_excerpt"]=row["detail"]
    return data


def hub_build(db,binding,tool,version,expected=None):
    # The console and Hub use separate processes. Serialize the status read and
    # its receipt with share/revoke. No log text is copied into build_reads.
    build=host_result(db,binding)
    if expected is not None and build and build["id"]!=expected:
        return "different_build",None
    if not build:
        return "no_build",None
    if build.get("error_excerpt") and build["shared"]:
        db.execute("INSERT OR REPLACE INTO build_reads(build_id,tool,version) VALUES(?,?,?)",
                   (build["id"],tool,version))
        return "shared",build
    build.pop("error_excerpt",None)
    return ("not_shared" if db.execute("SELECT length(detail)>0 FROM host_builds WHERE id=?",
                                       (build["id"],)).fetchone()[0] else "no_excerpt"),build


def android_result(db,binding):
    row=db.execute("SELECT at,summary FROM android_checks WHERE binding=?",(binding,)).fetchone()
    return dict(at_utc=row[0],**json.loads(row[1])) if row else None


def thread_slot(db,binding):
    # No row = task routing. Empty = create once. A start interrupted before
    # the server returned an ID must not silently spawn another conversation.
    row=db.execute("SELECT thread_id,rename FROM project_threads WHERE binding=?",(binding,)).fetchone()
    value=row[0] if row else None
    mode={None:"off","":"new","starting":"starting","roles":"roles"}.get(value,"resume")
    pending=db.execute("SELECT source_seq FROM handoffs WHERE binding=?",(binding,)).fetchone()
    return dict(mode=mode,thread_id=value if mode=="resume" else None,
                handoff_seq=pending[0] if pending else None,rename_pending=bool(row and row[1]))


def project_thread(db,binding):
    result=thread_slot(db,binding)
    if result["mode"]=="roles":
        result["roles"]={role:thread_slot(db,binding+":"+role) for role in ROLES}
    return result


def limits(db,cfg):
    saved=dict(db.execute("SELECT key,value FROM controls WHERE key IN ('rounds','daily','timeout')"))
    return {k:saved.get(k,cfg.get(k,default)) for k,default in DEFAULT_LIMITS.items()}


def set_limits(db,values):
    if values is None:
        db.execute("DELETE FROM controls WHERE key IN ('rounds','daily','timeout')")
        return
    check(isinstance(values,dict) and values.keys()==DEFAULT_LIMITS.keys() and
          all(type(x) is int and 1<=x<=2147483647 for x in values.values()),
          "三个上限均须为正整数，超时以秒计，最大值为 2147483647")
    db.executemany("INSERT OR REPLACE INTO controls VALUES(?,?)",values.items())


def failures(db):
    row=db.execute("SELECT value FROM controls WHERE key='failures'").fetchone()
    return row[0] if row else 0


def dispatch_status(db):
    count=failures(db)
    stopped=paused(db)
    return dict(paused=stopped,consecutive_failures=count,failure_limit=FAILURE_LIMIT,
                pause_reason=("failures" if count>=FAILURE_LIMIT else "manual") if stopped else None)


def finish_dispatch(db,failed):
    # Caller holds the same transaction as the terminal event. No replay at startup.
    count=failures(db)+1 if failed else 0
    db.execute("INSERT OR REPLACE INTO controls VALUES('failures',?)",(count,))
    if count>=FAILURE_LIMIT:
        pause(db,True)
    return count


def save_write_check(db,binding,after_seq,selected,result):
    # Keep only the latest check per binding and only relative, validated folder names.
    summary=dict(after_seq=after_seq,ok=result["ok"],stage=result["stage"],
                 tested_override="mxc" if result["tested_mxc"] else None,
                 work_sandbox_override="mxc" if result["mxc"] else None,
                 requested_folders=list(selected),hints=list(result["hints"]),
                 checks=[dict(folder=r["folder"],ok=r["ok"]) for r in result.get("checks",[])])
    db.execute("INSERT OR REPLACE INTO write_checks(binding,summary) VALUES(?,?)",
               (binding,json.dumps(summary,ensure_ascii=False)))


def last_write_check(db,binding):
    row=db.execute("SELECT at,summary FROM write_checks WHERE binding=?",(binding,)).fetchone()
    return dict(at_utc=row[0],**json.loads(row[1])) if row else None


def save_read_check(db,binding,after_seq,result):
    summary=dict(after_seq=after_seq,ok=result["ok"],stage=result["stage"],
                 tested_override="mxc" if result["tested_mxc"] else None,
                 read_sandbox_override="mxc" if result["mxc"] else None,
                 hints=list(result["hints"]))
    db.execute("INSERT OR REPLACE INTO read_checks(binding,summary) VALUES(?,?)",
               (binding,json.dumps(summary,ensure_ascii=False)))


def last_read_check(db,binding):
    row=db.execute("SELECT at,summary FROM read_checks WHERE binding=?",(binding,)).fetchone()
    return dict(at_utc=row[0],**json.loads(row[1])) if row else None


def backend_key(binding,read):
    return ("windows_read_mxc:" if read else "windows_mxc:")+binding


def use_mxc(db,binding,*,read=False):
    return bool(db.execute("SELECT 1 FROM controls WHERE key=? AND value=1",
                           (backend_key(binding,read),)).fetchone())


def select_mxc(db,binding,enabled,*,read=False):
    key=backend_key(binding,read)
    if enabled:
        db.execute("INSERT OR REPLACE INTO controls VALUES(?,1)",(key,))
    else:
        db.execute("DELETE FROM controls WHERE key=?",(key,))


def paused(db):
    return bool(db.execute("SELECT 1 FROM controls WHERE key='paused' AND value=1").fetchone())


def pause(db, value):
    check(type(value) is bool, "Use true or false")
    if not value and paused(db):
        db.execute("DELETE FROM controls WHERE key='failures'")
    db.execute("INSERT OR REPLACE INTO controls VALUES('paused',?)", (int(value),))


def validate_model(model, effort):
    check(isinstance(model,str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,127}",model),
          "Invalid model ID")
    check(isinstance(effort,str) and re.fullmatch(r"[a-z0-9_-]{0,32}",effort),
          "Invalid reasoning effort")


def set_route(db, role, model=None, effort=""):
    check(role in ROLES, "Unknown role")
    if model is None:
        db.execute("DELETE FROM routes WHERE role=?", (role,))
        return
    validate_model(model,effort)
    db.execute("INSERT OR REPLACE INTO routes VALUES(?,?,?)", (role,model,effort))


def models(db,cfg):
    effective=dict(cfg)
    overrides=set()
    for role,model,effort in db.execute("SELECT role,model,effort FROM routes"):
        overrides.add(role)
        effective[role]=model
        effective[role+"_effort"]=effort
    out={}
    for role in ROLES:
        source="math" if role=="discuss" and role not in effective else role
        out[role]=effective.get(source)
        out[role+"_effort"]=effective.get(role+"_effort",effective.get(source+"_effort",""))
    return out,sorted(overrides)


def add_memory(db,kind,body,task=None,seq=None,*,confirmed=False):
    check(kind in KINDS, "Invalid memory kind")
    check(isinstance(body,str) and 0<len(body.strip())<=600,"Use 1–600 characters")
    body=body.strip()
    check(redact(body)==body, "Remove credentials before saving a note")
    if not confirmed:
        check(type(seq) is int and db.execute(
            "SELECT 1 FROM events WHERE task=? AND seq=? AND state!='running'", (task,seq)
        ).fetchone(), "Choose an existing non-running source event in this project")
    same=db.execute("SELECT id,active FROM memories WHERE kind=? AND body=?", (kind,body)).fetchone()
    if same:
        if confirmed and not same["active"]:
            db.execute("UPDATE memories SET active=1 WHERE id=?", (same["id"],))
        return same["id"]
    check(db.execute("SELECT count(*) FROM memories").fetchone()[0]<200,"Memory full. Remove obsolete entries.")
    return db.execute("INSERT INTO memories(kind,body,task,seq,active) VALUES(?,?,?,?,?)",
                      (kind,body,task,seq,int(confirmed))).lastrowid


def review_memory(db,ident,op):
    check(type(ident) is int and op in ("approve","delete"),"Invalid memory action")
    sql="UPDATE memories SET active=1 WHERE id=?" if op=="approve" else "DELETE FROM memories WHERE id=?"
    check(db.execute(sql,(ident,)).rowcount==1, "Memory no longer exists")


def memories(db,query="",include_pending=False):
    check(isinstance(query,str) and len(query)<=200, "Invalid search text")
    return [dict(r) for r in db.execute("""SELECT * FROM memories WHERE (active=1 OR ?)
        AND instr(lower(body),lower(?))>0 ORDER BY active,id DESC""", (int(include_pending),query))]


def context(db,role):
    selected=[]
    size=0
    for row in db.execute("""SELECT id,kind,body FROM memories WHERE active=1
        ORDER BY (kind='constraint') DESC,id DESC"""):
        if role=="discuss" and row["kind"]!="constraint":
            continue
        if size+len(row["body"])>MAX_CONTEXT:
            check(row["kind"]!="constraint","Confirmed constraints exceed context limit. Consolidate them first.")
            continue
        selected.append(dict(row))
        size+=len(row["body"])
    return selected


def queued(db,binding):
    return [dict(id=r["id"],task=r["task"],version=r["version"],role=r["role"],model=r["model"],
                 effort=r["effort"],session=r["session"],at=r["at"],paused=bool(r["paused"]),
                 stale=r["binding"]!=binding,summary=redact(r["note"],180))
            for r in db.execute("SELECT * FROM pending ORDER BY id")]


def enqueue(db,meta,task,version,role,note,session,model,effort):
    validate_model(model,effort)
    check(session in (None,"native","temporary"),"Only native or temporary can be queued")
    check(not db.execute("SELECT 1 FROM pending WHERE task=?", (task,)).fetchone(),"Task already queued")
    check(db.execute("SELECT count(*) FROM pending").fetchone()[0]<100, "Queue full")
    return db.execute("""INSERT INTO pending(task,version,role,note,session,binding,model,effort)
                VALUES(?,?,?,?,?,?,?,?)""",
                (task,version,role,note,session,meta["binding"],model,effort)).lastrowid


def ticket(db,ident,binding):
    check(type(ident) is int, "Use an integer queue ID")
    job=db.execute("SELECT * FROM pending WHERE id=?", (ident,)).fetchone()
    check(job,"Unknown queue ID")
    check(job["binding"]==binding,"Project binding changed. Cancel and requeue explicitly.")
    return dict(job)


def control_job(db,ident,op,binding):
    check(type(ident) is int and op in ("cancel","pause","resume"),"Invalid queue operation")
    if op=="cancel":
        check(db.execute("DELETE FROM pending WHERE id=?", (ident,)).rowcount==1, "Job already left queue")
    else:
        ticket(db,ident,binding)
        db.execute("UPDATE pending SET paused=? WHERE id=?", (int(op=="pause"),ident))


def claim(db,job,model,effort):
    # Same BEGIN IMMEDIATE as writing the running event. A rejected dispatch keeps its ticket.
    current=ticket(db,job["id"],job["binding"])
    check(current==job and not current["paused"], "Queued item changed or paused")
    check((model,effort)==(job["model"],job["effort"]), "Model changed. Reconfirm by requeueing.")
    first=db.execute("SELECT min(id) FROM pending WHERE paused=0").fetchone()[0]
    check(job["id"]==first,"Launch the first ready item or pause it first")
    db.execute("DELETE FROM pending WHERE id=?", (job["id"],))


def cost(cfg,model,usage):
    """Optional per-million USD rates supplied by the operator, never subscription billing."""
    rates=cfg.get("prices",{}).get(model) if isinstance(cfg.get("prices"),dict) else None
    if not isinstance(rates,dict) or not usage:
        return None
    keys=("input","cached","output")
    if not all(type(rates.get(k)) in (int,float) and 0<=rates[k]<=1e8 and math.isfinite(rates[k]) for k in keys):
        return None
    return ((usage["input"]-usage["cached"])*rates["input"]+usage["cached"]*rates["cached"]
            +usage["output"]*rates["output"])/1_000_000


def usage(db,cfg):
    today=db.execute("SELECT date('now')").fetchone()[0]
    rows=db.execute("""SELECT e.model,e.action,count(*) AS calls,
        count(json_extract(a.payload,'$.usage.total')) AS measured,
        sum(json_extract(a.payload,'$.usage.total')) AS tokens,
        sum(json_extract(a.payload,'$.estimated_usd')) AS usd,
        count(json_extract(a.payload,'$.estimated_usd')) AS priced
        FROM events e LEFT JOIN audits a ON json_extract(a.payload,'$.run_seq')=e.seq
        WHERE e.state='running' AND date(e.at)=? GROUP BY e.model,e.action""",(today,))
    groups=[dict(r) for r in rows]
    used=sum(g["calls"] for g in groups)
    trend=[dict(r) for r in db.execute("""WITH RECURSIVE dates(day) AS
        (SELECT date(?,'-6 days') UNION ALL SELECT date(day,'+1 day') FROM dates WHERE day<?)
        SELECT day,count(e.seq) AS calls FROM dates LEFT JOIN events e
        ON date(e.at)=dates.day AND e.state='running' GROUP BY day ORDER BY day""",(today,today))]
    daily=limits(db,cfg)["daily"]
    return dict(day=today,limit=daily,calls=used,remaining=max(0,daily-used),groups=groups,
                tokens=sum(g["tokens"] or 0 for g in groups),measured=sum(g["measured"] for g in groups),
                estimated_usd=sum(g["usd"] or 0 for g in groups) if any(g["priced"] for g in groups) else None,
                priced=sum(g["priced"] for g in groups),trend=trend)
