"""GemPT console. Local, token-protected, with no model launch or arbitrary command endpoint."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import secrets
import sqlite3
import webbrowser
import sys
import os

import desktop
import development
import android_check
import repo_check
import host_build
import host_tools
import sandbox_check
import sessions
import threading
import time

from evidence import redact
from gempt import VERSION, Project, load_config, require
from projects import Registry
import workspace as ws

MAX_POST_BYTES=16000
PROBE_LOCK=threading.Lock()
APP=Path(__file__).resolve().parent
ASSETS={"/gempt.ico":("gempt.ico","image/x-icon"),"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}


def snapshot(p,meta,task):
    with p.db() as db:
        db.execute("BEGIN")
        models,overrides=ws.models(db,p.cfg)
        jobs=ws.queued(db,meta["binding"])
        notes=ws.memories(db,include_pending=True)
        tasks=[dict(r) for r in db.execute("""SELECT e.seq,e.task,e.state,e.at,e.model,
            (SELECT substr(first.note,1,110) FROM events first WHERE first.task=e.task
            ORDER BY first.seq LIMIT 1) AS title,
            (SELECT count(*) FROM events c WHERE c.task=e.task AND c.state='running') AS turns
            FROM events e WHERE seq IN (SELECT max(seq) FROM events GROUP BY task)
            ORDER BY e.seq DESC""")]
        for t in tasks:
            if t["state"]=="running":
                t["activity"]=ws.live(db,t["seq"])
            t["title"]=redact(t["title"],110)
        if task is None and tasks:
            task=tasks[0]["task"]
        timeline=[]
        if task:
            for r in db.execute("""SELECT e.*,a.payload FROM events e LEFT JOIN audits a
                                  ON e.seq=a.report_seq WHERE e.task=? ORDER BY e.seq DESC""",(task,)):
                item=dict(r)
                audit=json.loads(item.pop("payload") or "{}")
                item["note"]=redact(item["note"],16000)
                if audit:
                    item["audit"]={k:audit.get(k) for k in (
                        "development","report_chars","paged","entrypoint","transport","windows_sandbox","helper_launch_canceled","helper_exit_nonzero","patch_failed","git_ok","file_count","role","effort","duration_ms","usage","usage_source","exit_code","turn_completed",
                        "session_op","thread_scope","thread_id","turn_id","memory_ids","sandbox","estimated_usd","branch")}
                    item["audit"]["commands"]=[{k:c.get(k) for k in ("command","exit_code","status","later_patch")}
                                               for c in audit.get("commands",[])]
                    item["audit"]["files"]=[{k:f.get(k) for k in ("path","sha256")} for f in audit.get("files",[])]
                timeline.append(item)
        limits=ws.limits(db,p.cfg)
        return dict(console_version=VERSION,meta=meta,models=models,overrides=overrides,queue=jobs,**ws.dispatch_status(db),notes=notes,
                    limits=limits,base_limits={k:p.cfg[k] for k in ws.DEFAULT_LIMITS},
                    development=development.settings(db,meta["binding"]),
                    gradle_cache=str(development.cache_dir(meta["binding"])),
                    last_host_build=ws.host_result(db,meta["binding"],local=True),
                    last_repo_check=ws.repo_result(db,meta["binding"]),
                    last_android_check=ws.android_result(db,meta["binding"]),
                    project_thread=ws.project_thread(db,meta["binding"]),
                    windows=sandbox_check.WINDOWS,mxc=ws.use_mxc(db,meta["binding"]),
                    read_mxc=ws.use_mxc(db,meta["binding"],read=True),
                    last_read_check=ws.last_read_check(db,meta["binding"]),
                    last_write_check=ws.last_write_check(db,meta["binding"]),
                    usage=ws.usage(db,p.cfg),tasks=tasks,task=task,timeline=timeline,rounds=limits["rounds"])


def api(reg,cfg,args):
    require(isinstance(args,dict),"Expected an object")
    action=args.get("action")
    if action=="projects":
        return [reg.public(r) for r in reg.rows() if r["active"]]
    key=args.get("project")
    require(isinstance(key,str) and any(r["id"]==key for r in reg.rows()),"Select a registered project")
    task=args.get("task")
    require(task is None or isinstance(task,str),"Invalid task")
    if action=="access":
        require(set(args)<={"action","project","binding","access","task"} and
                args.get("access") in ("read-only","work"), "请选择只读或可写")
        def permission_guard(old):
            with Project(Path(old["root"]),cfg,home=reg.home).db() as db:
                require(not ws.building(db),"请等待本机构建结束")
        # The registry transaction serializes competing permission changes.
        # Only a concurrent check or native confirmation should reject this action.
        require(not PROBE_LOCK.locked(),"已有检查或授权进行中，请稍后重新确认")
        meta=reg.set_access(key,args["access"],args.get("binding"),guard=permission_guard)
    else:
        meta=reg.resolve(key)
    p=Project(Path(meta["root"]),cfg,home=reg.home)
    if action=="thread_choices":
        require(meta["binding"]==args.get("binding"),"项目或分支已变更，请刷新")
        with p.db() as db:
            return sessions.choices(db,meta["branch"])
    if action=="report":
        require(meta["binding"]==args.get("binding"),"项目或分支已变更，请刷新")
        text=p.report_text(task,args.get("report_seq"))
        return dict(text=redact(text,len(text)),chars=len(text))
    if action in ("host_paths","save_host_paths"):
        binding=meta["binding"]
        require(sandbox_check.WINDOWS and meta["access"]=="work" and binding==args.get("binding"),
                "请核对 Windows 项目和写入权限")
        extra={"previous","paths"} if action=="save_host_paths" else set()
        require(set(args)=={"project","binding","action"}|extra,"无效的工具路径请求")
        projects=[Path(row["root"]) for row in reg.rows()]
        if action=="host_paths":
            with p.db() as db:
                saved=host_tools.settings(db,binding)
            return dict(saved=saved,found=host_tools.discover(projects),wrapper=(p.root/"gradlew.bat").is_file())
        paths=host_tools.validate(args["paths"],projects)
        with p.db() as db:
            db.execute("BEGIN IMMEDIATE")
            sessions.ensure_idle(db)
            require(reg.resolve(key)==meta and args["previous"]==host_tools.settings(db,binding),
                    "工具路径或项目已变更，请重新打开构建环境")
            host_tools.persist(db,binding,paths)
        return {"ok":True}
    if action in ("host_build","host_cancel","host_share","repo_check"):
        binding=meta["binding"]
        require(meta["access"]=="work" and binding==args.get("binding"),"项目权限或分支已变更")
        extra={"host_cancel":{"id"},"host_share":{"id","share"}}.get(action,set())
        require(set(args)=={"action","project","binding"}|extra,"无效请求")
        if action in ("host_cancel","host_share"):
            with p.db() as db:
                db.execute("BEGIN IMMEDIATE")
                last=ws.host_result(db,binding,local=True)
                require(last and type(args["id"]) is int and last["id"]==args["id"],"请核对最新构建")
                if action=="host_share":
                    require(last["error_excerpt"] and type(args["share"]) is bool,"没有可共享的摘要")
                    if last["shared"]!=args["share"]:
                        db.execute("DELETE FROM build_reads WHERE build_id=?",(args["id"],))
                    db.execute("UPDATE host_builds SET shared=? WHERE id=?",(args["share"],args["id"]))
                else:
                    require(last["state"]=="running","构建已结束")
            if action=="host_cancel":
                host_build.cancel(p,args["id"])
            return {"ok":True}
        require(PROBE_LOCK.acquire(blocking=False),"已有检查或授权进行中")
        try:
            if action=="host_build":
                host_build.start(p,reg,meta)
                return {"ok":True}
            with p.db() as db:
                sessions.ensure_idle(db)
                options=development.settings(db,binding)
                mxc=ws.use_mxc(db,binding)
            require(options["network"],"请先允许工程命令联网")
            grant=development.validate(options,meta,reg)
            def same(db):
                sessions.ensure_idle(db)
                require(reg.resolve(key)==meta and options==development.settings(db,binding)
                        and mxc==ws.use_mxc(db,binding),"项目或设置已变更，请重新测试")
            def validate_network():
                with p.db() as db:
                    same(db)
            result=repo_check.diagnose(p.root,validate_network,grant,mxc)
            with p.db() as db:
                db.execute("BEGIN IMMEDIATE")
                same(db)
                db.execute("INSERT OR REPLACE INTO repo_checks(binding,summary) VALUES(?,?)",
                           (binding,json.dumps(result)))
                return ws.repo_result(db,binding)
        finally:
            PROBE_LOCK.release()
    if action=="android_check":
        require(set(args)=={"action","project","binding","folders"} and args["binding"]==meta["binding"],
                "项目或分支已变更，请刷新")
        folders=sandbox_check.folders(args["folders"])
        require(PROBE_LOCK.acquire(blocking=False),"已有自检运行中")
        try:
            with p.db() as db:
                sessions.ensure_idle(db)
                options=development.settings(db,meta["binding"])
                mxc=ws.use_mxc(db,meta["binding"])
            grant=development.validate(options,meta,reg)
            def validate_android():
                require(reg.resolve(key)==meta,"项目已变更，请刷新")
                with p.db() as db:
                    sessions.ensure_idle(db)
                    require(options==development.settings(db,meta["binding"]) and
                            mxc==ws.use_mxc(db,meta["binding"]),"请重新自检")
            result=android_check.diagnose(p.root,validate_android,grant,folders,mxc)
            validate_android()
            with p.db() as db:
                db.execute("BEGIN IMMEDIATE")
                sessions.ensure_idle(db)
                require(options==development.settings(db,meta["binding"]) and
                        mxc==ws.use_mxc(db,meta["binding"]),"设置已变更，请重新自检")
                db.execute("INSERT OR REPLACE INTO android_checks(binding,summary) VALUES(?,?)",
                           (meta["binding"],json.dumps(result)))
                return ws.android_result(db,meta["binding"])
        finally:
            PROBE_LOCK.release()
    if action in ("sandbox_check","read_check"):
        read=action=="read_check"
        require(not read or "folders" not in args,"只读自检不接受目录参数")
        require(set(args)-{"folders","mode"}=={"action","project","binding"},"无效的自检参数")
        mode=args.get("mode","current")
        require(mode=="current" or (sandbox_check.WINDOWS and mode in ("mxc","default")),
                "无效的 Windows 沙箱选择")
        selected=sandbox_check.folders(args.get("folders",[]))
        require(args["binding"]==meta["binding"],"项目或分支已变更，请刷新")
        require(read or meta["access"]=="work","需要可写项目，请刷新权限")
        def idle(db):
            require(not ws.building(db),"本机构建中，请稍后重试")
            busy=db.execute("""SELECT 1 FROM events WHERE state='running' AND seq IN
                (SELECT max(seq) FROM events GROUP BY task) LIMIT 1""").fetchone()
            require(not busy,"请等运行中的任务结束再自检")
        def validate():
            require(reg.resolve(key)==meta,"项目已变更")
            with p.db() as db:
                idle(db)
        require(PROBE_LOCK.acquire(blocking=False),"已有自检运行中")
        try:
            validate()
            with p.db() as db:
                original=ws.use_mxc(db,meta["binding"],read=read)
                after_seq=db.execute("SELECT coalesce(max(seq),0) FROM events").fetchone()[0]
            target=original if mode=="current" else mode=="mxc"
            result=sandbox_check.diagnose(p.root,validate,selected,mxc=target,read=read)
            validate()
            # Explicit opt-in requires all probes to pass. Always permit removing
            # the override, even if the user's configured backend cannot write.
            change=mode=="default" or (mode=="mxc" and result["ok"])
            with p.db() as db:
                db.execute("BEGIN IMMEDIATE")
                idle(db)
                require(ws.use_mxc(db,meta["binding"],read=read)==original,"沙箱设置已变更，请刷新")
                if change:
                    ws.select_mxc(db,meta["binding"],target,read=read)
                    if not read and original!=target:
                        db.execute("DELETE FROM repo_checks WHERE binding=?",(meta["binding"],))
                        db.execute("DELETE FROM android_checks WHERE binding=?",(meta["binding"],))
                result.update(mxc=ws.use_mxc(db,meta["binding"],read=read),tested_mxc=target)
                if read:
                    ws.save_read_check(db,meta["binding"],after_seq,result)
                    result["last_read_check"]=ws.last_read_check(db,meta["binding"])
                else:
                    ws.save_write_check(db,meta["binding"],after_seq,selected,result)
                    result["last_write_check"]=ws.last_write_check(db,meta["binding"])
            return result
        finally:
            PROBE_LOCK.release()
    if action not in ("snapshot","access"):
        require(meta["binding"]==args.get("binding"),"项目或分支已变更，请刷新")
        with p.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if action=="development":
                require(set(args)<={"action","project","binding","task","previous","options"}
                        and reg.resolve(key)==meta,"请刷新后重新核对项目")
                sessions.ensure_idle(db)
                development.save(db,reg,meta,args.get("options"),args.get("previous"))
            elif action=="project_thread":
                require(reg.resolve(key)==meta,"项目已变更，请刷新")
                sessions.select_main(db,meta,args.get("selection"),args.get("previous"))
            elif action=="limits":
                require("limits" in args and set(args)<={"action","project","binding","task","limits","previous"},
                        "请提供当前项目的派发设置")
                if "previous" in args:
                    require(args["previous"]==ws.limits(db,cfg),"限额已变动，请刷新后重新设置")
                ws.set_limits(db,args["limits"])
            elif action=="route":
                require("model" in args,"Missing model")
                ws.set_route(db,args.get("role"),args["model"],args.get("effort",""))
            elif action=="add":
                ws.add_memory(db,args.get("kind"),args.get("body"),confirmed=True)
            elif action in ("approve","delete"):
                ws.review_memory(db,args.get("id"),action)
            elif action=="dispatch_pause":
                ws.pause(db,args.get("paused"))
            elif action=="job":
                ws.control_job(db,args.get("id"),args.get("op"),meta["binding"])
            else:
                raise ValueError("当前后台不支持此操作。请点右上角「退出控制台」，确认退出后重新打开 GemPT。")
    return snapshot(p,meta,task)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self,status,raw,kind="text/plain"):
        self.send_response(status)
        self.send_header("Content-Type",kind if kind.startswith("image/") else kind+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get("Host")!=self.server.local or self.path not in ASSETS:
            return self.respond(404,b"Not found")
        path,mime=ASSETS[self.path]
        self.respond(200,(APP/"web"/path).read_bytes(),mime)

    def reject_post(self):
        # HTTP clients can send headers and body separately. Closing with unread
        # bytes can reset the connection and lose the 403 on Windows (RFC 9112 §9.6).
        # Never parse or dispatch rejected data, or wait for an unbounded upload.
        self.close_connection=True
        lengths=self.headers.get_all("Content-Length",[])
        if len(lengths)==1 and "Transfer-Encoding" not in self.headers and "Expect" not in self.headers:
            original_timeout=self.connection.gettimeout()
            try:
                remaining=int(lengths[0])
                deadline=time.monotonic()+1.0
                while 0<remaining<=MAX_POST_BYTES:
                    timeout=deadline-time.monotonic()
                    if timeout<=0:
                        break
                    self.connection.settimeout(timeout)
                    chunk=self.rfile.read1(remaining)
                    if not chunk:
                        break
                    remaining-=len(chunk)
            except (ValueError,OSError):
                pass
            finally:
                self.connection.settimeout(original_timeout)
        self.respond(403,b"Forbidden")

    def do_POST(self):
        if (self.path!="/api" or self.headers.get("Host")!=self.server.local
                or self.headers.get("Origin")!="http://"+self.server.local
                or self.headers.get_content_type()!="application/json"
                or not secrets.compare_digest(self.headers.get("X-GemPT","").encode(),self.server.key.encode())):
            return self.reject_post()
        try:
            size=int(self.headers.get("Content-Length",0))
            require(0<size<=MAX_POST_BYTES,"Invalid request size")
            args=json.loads(self.rfile.read(size))
            if args=={"action":"exit_console"}:
                require(not PROBE_LOCK.locked() and not host_build.ACTIVE,"请先等待检查和本机构建结束，或先停止构建")
                # ThreadingHTTPServer runs each request outside the serving thread.
                self.respond(200,b'{"stopped":true}',"application/json")
                self.server.shutdown()
                return
            data=api(self.server.reg,self.server.cfg,args)
            self.respond(200,json.dumps(data,ensure_ascii=False).encode(),"application/json")
        except (ValueError,TypeError,KeyError,sqlite3.Error,OSError) as exc:
            self.respond(400,redact(str(exc),220).encode())


def server(reg,cfg):
    srv=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    srv.local="127.0.0.1:"+str(srv.server_port)
    srv.key=secrets.token_urlsafe(32)
    srv.reg,srv.cfg=reg,cfg
    return srv


def show(url):
    if sys.platform=="win32":
        os.startfile(url)
    else:
        webbrowser.open(url)


def main(background=False):
    cfg=APP/"config.toml"
    if not cfg.is_file():
        raise ValueError("Run GemPT-Setup.cmd first.")
    with desktop.instance() as pending:
        if pending is None:
            return
        with server(Registry(),load_config(cfg)) as srv:
            url="http://"+srv.local+"/#"+srv.key
            if not background:
                print("GemPT / private local URL. Do not share. Ctrl+C to exit.",flush=True)
                print(url,flush=True)

            def reopen():
                if pending():
                    show(url)

            srv.service_actions=reopen
            show(url)
            try:
                srv.serve_forever(poll_interval=0.25)
            except KeyboardInterrupt:
                pass


if __name__=="__main__":
    background="--desktop" in sys.argv
    try:
        main(background)
    except Exception as exc:
        if background and sys.platform=="win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,
                "控制台未能打开。请运行 GemPT-Console.cmd 检查配置及默认浏览器。",
                "GemPT",0x10010)
            sys.exit(1)
        raise SystemExit(str(exc)) from None
