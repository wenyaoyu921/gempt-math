"""Fixed, no-turn Codex App Server probes. Never return raw logs, paths or command output."""
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys


WINDOWS=sys.platform=="win32"


def policy(role):
    value=dict(type="workspaceWrite" if role=="work" else "readOnly",networkAccess=False)
    if role=="work":
        value.update(writableRoots=[],excludeSlashTmp=False,excludeTmpdirEnvVar=False)
    return value


def logs():
    directory=Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")/".sandbox"
    result={}
    try:
        for path in directory.glob("sandbox*.log"):
            if not path.is_symlink() and path.is_file():
                st=path.stat()
                result[path]=(st.st_ino,st.st_size,st.st_mtime_ns)
    except OSError:
        pass
    return result


def recent(before):
    """Only inspect bounded new bytes during this check, including log rotation."""
    after=logs()
    for path in sorted(after,key=lambda p:after[p][2],reverse=True)[:3]:
        inode,size,_=after[path]
        old=before.get(path)
        offset=old[1] if old and old[0]==inode and old[1]<=size else 0
        if size>offset:
            try:
                with path.open("rb") as f:
                    f.seek(max(offset,size-65536))
                    yield f.read(65536).decode("utf-8","replace")
            except OSError:
                continue


def hints(text):
    # Emit fixed categories, never a path, filename, log excerpt or arbitrary error message.
    found=[]
    for line in text.casefold().splitlines():
        if not re.search(r"fail|denied|拒绝访问|os error|errors=\[.+\]|exception",line):
            continue
        line=line.replace(chr(92),"/")
        kind=next((label for key,label in (
            ("/.git","Git 元数据"),("/.agents","项目规则目录"),("/.codex","Codex 目录"),
            ("/windowsapps","WindowsApps"),("/temp","临时目录"),("/tmp","临时目录"),
            ("setnamedsecurityinfo","文件权限"),("ace failed","文件权限"),
            ("createprocessasuser","进程启动"),("setup refresh","沙箱初始化"),
            ("bwrap","系统隔离环境")) if key in line),None)
        code=re.search(r"(?:os error\s*|failed[:= ]+|error(?: code)?[:= ]+)(\d{1,5})\b",line)
        if code or kind:
            label=kind or "系统错误"
            if code:
                label+=" ("+code[1]+")"
            if label not in found:
                found.append(label)
    return found[:5]


def failure(stage,error,before):
    summary=hints(str(error))
    for text in recent(before):
        for item in hints(text):
            if item not in summary:
                summary.append(item)
    return dict(ok=False,stage=stage,hints=summary[:6])


def ping_command(token):
    if sys.platform=="win32":
        return [str(Path(os.environ["SystemRoot"])/"System32"/"cmd.exe"),"/d","/c","echo",token]
    return ["/bin/echo",token]


PROBE = """import sys
from pathlib import Path
token=sys.argv[1]
p=Path("gempt-probe-"+token+".tmp")
with p.open("xb") as f:
    f.write(token.encode("ascii"))
if p.is_symlink() or p.read_bytes()!=token.encode("ascii"):
    raise ValueError("probe mismatch")
p.unlink()
print(token)
"""


def probe(client,write=False):
    token=secrets.token_hex(16)
    stage="file" if write else "process"
    before=logs()
    try:
        exe=Path(sys.executable)
        if exe.name.lower()=="pythonw.exe":
            exe=exe.with_name("python.exe")
        command=[str(exe),"-I","-S","-B","-c",PROBE,token] if write else ping_command(token)
        result=client.request("command/exec",dict(command=command,cwd=str(client.root),
                              sandboxPolicy=policy("work"),timeoutMs=20000))
        if result.get("exitCode")!=0 or result.get("stdout","").strip()!=token:
            return failure(stage,str(result.get("stderr",""))+"\n"+str(result.get("stdout","")),before)
        return dict(ok=True,stage=stage,hints=[])
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        return failure(stage,exc,before)


def diagnose(root,validate):
    import native
    before=logs()
    try:
        with native.isolated(root,60) as client:
            validate()
            result=probe(client)
            if not result["ok"]:
                return result
            validate()
            return probe(client,write=True)
    except (OSError,subprocess.SubprocessError,ValueError) as exc:
        return failure("connect",exc,before)


def guard(client,record):
    """Windows-only startup gate for native work. Never used for discussion or math."""
    if not WINDOWS:
        return
    result=probe(client)
    record["preflight"]=result
    if not result["ok"]:
        detail="、".join(result["hints"]) or "未取得具体错误码"
        raise ValueError("原生写入沙箱启动检查失败，未发送模型任务。请在项目总览运行写入自检。"+detail)
