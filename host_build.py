"""One explicitly confirmed Windows debug build. Never exposed as a model tool."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

import development
import host_tools
from evidence import redact
import sessions
import workspace as ws
from workspace import check

TASK=":app:assembleDebug"
FLAGS=TASK+" --no-daemon --console=plain"
TIMEOUT=1800
APK="app/build/outputs/apk/debug/app-debug.apk"
LOCK=threading.Lock()
ACTIVE={}


def launcher(root,tools):
    """Only use the project wrapper or a Gradle installation selected locally."""
    check(os.name=="nt","本机构建当前仅支持 Windows")
    check((root/"app").is_dir() and any((root/f).is_file() for f in
          ("settings.gradle","settings.gradle.kts")),"未找到 Android 项目根目录及 app 模块")
    script=root/"gradlew.bat"
    if not script.exists() and tools["gradle"]:
        script=Path(tools["gradle"])
    if not script.exists() and not tools["gradle"]:
        # Never search the working directory or PATH for a fallback executable.
        try:
            import tkinter as tk
            from tkinter import filedialog
            window=tk.Tk()
            try:
                window.withdraw()
                window.attributes("-topmost",True)
                choice=filedialog.askopenfilename(parent=window,title="缺少 Wrapper · 请选择可信 Gradle 安装目录中的 bin/gradle.bat",
                                                   filetypes=[("Gradle","gradle.bat")])
            finally:
                window.destroy()
        except Exception:
            raise ValueError("请在项目中提供可信的 Gradle Wrapper") from None
        check(choice,"已取消选择 Gradle，没有启动")
        script=Path(choice)
        check(script.name.lower()=="gradle.bat" and script.parent.name.lower()=="bin"
              and not script.resolve().is_relative_to(root),"请选择项目外可信安装目录中的 bin/gradle.bat")
    development.local_dir(script.parent)
    check(script.is_file() and script.resolve()==script and not script.is_symlink()
          and not any(c in str(script) for c in '%!"^&|<>\r\n()'),"启动脚本不可用或路径包含特殊字符")
    return script


def consent(meta,script,tools):
    from ctypes import wintypes as w
    shell=ctypes.WinDLL("shell32")
    check(not shell.IsUserAnAdmin(),"请用普通用户身份启动 GemPT 控制台")
    ask=ctypes.WinDLL("user32").MessageBoxW
    ask.argtypes=[w.HWND,w.LPCWSTR,w.LPCWSTR,w.UINT]
    ask.restype=ctypes.c_int
    message=(f"仅运行一次本机构建？\n\n目录  {meta['root']}\n分支  {meta['branch']}\n"
             f"JDK  {tools['jdk']}\nSDK  {tools['sdk'] or '由工程解析'}\n"
             f"脚本  {script}\n任务  {FLAGS}\n\n"
             "构建在 Codex 沙箱外运行。脚本、插件和依赖能以你的 Windows 权限读写文件并联网。"
             "请先审查项目和未提交的改动。仅在信任上述内容时选择“是”。")
    return ask(None,message,"GemPT · 本机授权",0x04|0x30|0x100|0x40000)==6


def apk_info(root):
    path=root/APK
    if not path.is_file():
        return None
    check(path.resolve()==path and not path.is_symlink(),"产物路径不能使用链接")
    development.local_dir(path.parent)
    stat=path.stat()
    check(stat.st_size<=1024**3,"APK 超过核查大小上限")
    with path.open("rb") as stream:
        digest=hashlib.file_digest(stream,"sha256").hexdigest()
    valid=False
    try:
        with zipfile.ZipFile(path) as z:
            valid="AndroidManifest.xml" in z.namelist() and "classes.dex" in z.namelist()
    except zipfile.BadZipFile:
        pass
    return dict(path=APK,sha256=digest,size=stat.st_size,mtime_ns=stat.st_mtime_ns,structure_ok=valid)


def excerpt(raw,root):
    text=raw.decode("utf-8","replace")
    if "\ufffd" in text:
        text=raw.decode("gb18030","replace")
    lines=[s.strip() for s in text.splitlines() if s.strip()]
    first=next((i for i,s in enumerate(lines) if re.search(
        r"(?i)^(e:|error:|failure:|\* what went wrong|exception in thread|.*?: error:)",s)),max(0,len(lines)-12))
    text="\n".join(lines[first:first+20])
    text=re.sub(r"(?i)https?://[^\s]+","[URL]",text)
    for path,repl in ((root,"[PROJECT]"),(Path.home(),"[HOME]")):
        text=re.sub(re.escape(str(path)),repl,text,flags=re.I)
    return redact(text,1600)


# Wait for the parent to bind this process to a kill-on-close Job before starting cmd.
_GATE='''import os, subprocess, sys
if sys.stdin.buffer.read(1)!=b"1":
    sys.exit(125)
cmd,script=sys.argv[1:]
command='"'+cmd+'" /d /v:off /s /c ""'+script+'" '+''' + repr(FLAGS) + '''+'"'
sys.exit(subprocess.call(command, executable=cmd, stdin=subprocess.DEVNULL))
'''


def job_handle():
    from ctypes import wintypes as w
    class Basic(ctypes.Structure):
        _fields_=[("process",ctypes.c_int64),("job",ctypes.c_int64),("flags",w.DWORD),
                  ("minimum",ctypes.c_size_t),("maximum",ctypes.c_size_t),("limit",w.DWORD),
                  ("affinity",ctypes.c_size_t),("priority",w.DWORD),("scheduling",w.DWORD)]
    class Extended(ctypes.Structure):
        _fields_=[("basic",Basic),("io",ctypes.c_uint64*6),("memory",ctypes.c_size_t*4)]
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    for name,args,ret in [
        ("CreateJobObjectW",[w.LPVOID,w.LPCWSTR],w.HANDLE),
        ("SetInformationJobObject",[w.HANDLE,ctypes.c_int,w.LPVOID,w.DWORD],w.BOOL),
        ("AssignProcessToJobObject",[w.HANDLE,w.HANDLE],w.BOOL),
        ("CloseHandle",[w.HANDLE],w.BOOL)]:
        fn=getattr(k,name)
        fn.argtypes=args
        fn.restype=ret
    job=k.CreateJobObjectW(None,None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits=Extended()
    limits.basic.flags=0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not k.SetInformationJobObject(job,9,ctypes.byref(limits),ctypes.sizeof(limits)):
        k.CloseHandle(job)
        raise OSError("Windows Job setup failed")
    return k,job


def run(root,script,cache,stop,log,tools):
    env=host_tools.environment(cache,tools)
    cmd=Path(os.environ["SystemRoot"])/"System32"/"cmd.exe"
    exe=Path(sys.executable).with_name("python.exe") if sys.executable.lower().endswith("pythonw.exe") else Path(sys.executable)
    k,job=job_handle()
    proc=None
    try:
        proc=subprocess.Popen([str(exe),"-I","-S","-c",_GATE,str(cmd),str(script)],
            stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,env=env,cwd=root,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if not k.AssignProcessToJobObject(job,int(proc._handle)):
            raise OSError("Could not bind process tree")
        if stop.is_set():
            return "cancelled",None
        proc.stdin.write(b"1")
        proc.stdin.close()
        start=time.monotonic()
        while proc.poll() is None:
            if stop.wait(.4):
                return "cancelled",None
            if time.monotonic()-start>TIMEOUT:
                return "timeout",None
            if os.fstat(log.fileno()).st_size>32*1024**2:
                return "log_limit",None
        return ("completed" if proc.returncode==0 else "failed"),proc.returncode
    finally:
        k.CloseHandle(job)
        if proc is not None:
            if not proc.stdin.closed:
                proc.stdin.close()
            proc.wait(timeout=10)


def fingerprint(script):
    with script.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def worker(p,reg,meta,script,cache,guard,ident,stop,version,tools):
    start=time.monotonic()
    status="error"
    summary=dict(task=TASK,after_seq=version[0])
    detail=""
    try:
        before=apk_info(p.root)
        check(reg.resolve(meta["project"])==meta and fingerprint(script)==version[1],"项目已变更")
        with tempfile.TemporaryFile(dir=p.path.parent) as log:
            status,code=run(p.root,script,cache,stop,log,tools)
            summary["exit_code"]=code
            if status!="completed":
                log.seek(max(0,log.seek(0,2)-65536))
                detail=excerpt(log.read(),p.root)
        if reg.resolve(meta["project"])!=meta:
            status,detail="changed",""
        if status=="completed":
            status="unverified"
            after=apk_info(p.root)
            if after:
                summary["apk"]=after
                if after["structure_ok"]:
                    status="unchanged" if before==after else "built"
    except (OSError,ValueError,RuntimeError,sqlite3.Error,subprocess.SubprocessError) as exc:
        status="error"
        summary["error_type"]=type(exc).__name__
        summary["os_error"]=getattr(exc,"winerror",None) or getattr(exc,"errno",None)
    finally:
        summary["duration_s"]=round(time.monotonic()-start,1)
        try:
            with p.db() as db:
                db.execute("UPDATE host_builds SET state=?,summary=?,detail=? WHERE id=?",
                           (status,json.dumps(summary),detail,ident))
        finally:
            guard.close()
            with LOCK:
                ACTIVE.pop(p.path,None)


def start(p,reg,meta):
    check(meta["access"]=="work","请先确认可写项目")
    with p.db() as db:
        sessions.ensure_idle(db)
        seq=db.execute("SELECT coalesce(max(seq),0) FROM events").fetchone()[0]
        saved=host_tools.settings(db,meta["binding"])
    projects=[Path(r["root"]) for r in reg.rows()]
    tools=host_tools.resolve(saved,projects)
    script=launcher(p.root,tools)
    remember=dict(saved)
    if script!=p.root/"gradlew.bat":
        remember["gradle"]=tools["gradle"]=host_tools.checked("gradle",script,projects)
    version=(seq,fingerprint(script))
    check(consent(meta,script,tools),"未获本机确认，没有启动构建")
    check(reg.resolve(meta["project"])==meta,"项目已变更，请刷新")
    # Keep the host cache separate from worker-writable caches and user-wide init scripts.
    cache=p.path.parent/"local-gradle"/meta["binding"]
    check(not any(cache.is_relative_to(Path(r["root"])) for r in reg.rows()),"本机缓存与项目重叠")
    development.local_dir(cache,create=True)
    with LOCK:
        check(p.path not in ACTIVE,"本机构建中")
        with p.db() as db:
            db.execute("BEGIN IMMEDIATE")
            sessions.ensure_idle(db)
            check(reg.resolve(meta["project"])==meta,"项目已变更，请刷新")
            check(host_tools.settings(db,meta["binding"])==saved,"构建环境已变更，请重新确认")
            host_tools.validate(tools,[Path(r["root"]) for r in reg.rows()])
            host_tools.persist(db,meta["binding"],remember)
            check(version==(db.execute("SELECT coalesce(max(seq),0) FROM events").fetchone()[0],
                            fingerprint(script)),"确认期间任务或启动脚本发生变化，请重新核对")
            db.execute("UPDATE host_builds SET state='interrupted' WHERE state='running'")
            ident=db.execute("INSERT INTO host_builds(binding,state,summary) VALUES(?,'running',?)",
                             (meta["binding"],json.dumps(dict(task=TASK,after_seq=seq)))).lastrowid
            guard=ws.build_guard(p.path)
        stop=threading.Event()
        ACTIVE[p.path]=(ident,stop)
        try:
            threading.Thread(target=worker,args=(p,reg,meta,script,cache,guard,ident,stop,version,tools),daemon=False).start()
        except BaseException:
            ACTIVE.pop(p.path)
            guard.close()
            raise


def cancel(p,ident):
    with LOCK:
        check(p.path in ACTIVE and ACTIVE[p.path][0]==ident,"构建已结束或由另一控制台启动")
        ACTIVE[p.path][1].set()
