"""Fixed, no-turn Codex App Server probes. Never return raw logs, paths or command output."""
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

from evidence import helper_exit_nonzero, helper_launch_canceled


WINDOWS=sys.platform=="win32"


def policy(role,grant=None):
    value=dict(type="workspaceWrite" if role=="work" else "readOnly",networkAccess=False)
    if role=="work":
        value.update(writableRoots=[],excludeSlashTmp=False,excludeTmpdirEnvVar=False)
        if grant:
            value.update(networkAccess=grant["network"],writableRoots=grant["roots"])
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
    if helper_launch_canceled(text):
        found.append("沙箱设置助手启动已取消 (1223)")
    if helper_exit_nonzero(text):
        found.append("沙箱设置助手异常退出")
    for line in text.casefold().splitlines():
        if not re.search(r"fail|denied|拒绝访问|setup refresh had errors|os error|errors=\[.+\]|exception",line):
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


def folders(value):
    if not isinstance(value,list) or len(value)>6:
        raise ValueError("最多输入 6 个项目内的子目录")
    selected=["."]
    for raw in value:
        if not isinstance(raw,str) or not 1<=len(raw)<=200 or not raw.isprintable():
            raise ValueError("请输入有效的相对目录")
        path=raw.replace(chr(92),"/")
        for part in path.split("/"):
            if (not part or part.startswith(".") or part.endswith((" ",".")) or
                    any(c in part for c in ':*?<>|"~') or
                    re.fullmatch(r"(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])",
                                 part.split(".")[0].rstrip(),re.I)):
                raise ValueError("仅允许项目内的普通相对目录，不能包含隐藏目录、保留名或上级路径")
        if path not in selected:
            selected.append(path)
    return selected


PROBE = """import sys, stat
from pathlib import Path
root,folder,token=sys.argv[1:]
stage="path"
try:
    base=Path.cwd().resolve(strict=True)
    if base!=Path(root).resolve(strict=True):
        raise ValueError()
    target=base
    for part in Path(folder).parts:
        target=target/part
        info=target.lstat()
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or
                getattr(info,"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT or
                not target.resolve(strict=True).is_relative_to(base)):
            raise ValueError()
        try:
            (target/".git").lstat()
        except FileNotFoundError:
            pass
        else:
            raise ValueError()
    p=target/("gempt-probe-"+token+".tmp")
    stage="create"
    f=p.open("xb")
    try:
        stage="verify"
        with f:
            f.write(token.encode("ascii"))
        if p.is_symlink() or p.read_bytes()!=token.encode("ascii"):
            raise ValueError()
    finally:
        try:
            p.unlink()
        except OSError:
            stage="cleanup"
            raise
    d=p.with_suffix(".tmp-dir")
    stage="mkdir"
    d.mkdir()
    stage="cleanup"
    d.rmdir()
except (ValueError,OSError) as exc:
    code=getattr(exc,"winerror",None) or getattr(exc,"errno",0)
    print("GEMPT:"+stage+":"+str(code))
    sys.exit(1)
print(token)
"""


def probe(client,write=False,folder=".",*,read=False):
    if read and (write or folder!="."):
        raise ValueError("Read-only probe only supports a fixed startup command")
    if write and folder!=".":
        folder=folders([folder])[1]
    token=secrets.token_hex(16)
    stage="file" if write else "process"
    before=logs()
    try:
        exe=Path(sys.executable)
        if exe.name.lower()=="pythonw.exe":
            exe=exe.with_name("python.exe")
        command=[str(exe),"-I","-S","-B","-c",PROBE,str(client.root),folder,token] if write else ping_command(token)
        result=client.request("command/exec",dict(command=command,cwd=str(client.root),
                              sandboxPolicy=policy("discuss" if read else "work",getattr(client,"grant",None)),timeoutMs=20000))
        if result.get("exitCode")!=0 or result.get("stdout","").strip()!=token:
            marker=re.fullmatch(r"GEMPT:(path|create|verify|mkdir|cleanup):(\d{1,5})",
                                result.get("stdout","").strip())
            if write and marker:
                label={"path":"目录不存在、不可访问或不允许检查","create":"创建文件",
                       "verify":"读写核对","mkdir":"创建子目录","cleanup":"清理临时项"}[marker[1]]
                if marker[2]!="0":
                    label+=" ("+marker[2]+")"
                return dict(ok=False,stage=stage,hints=[label])
            return failure(stage,str(result.get("stderr",""))+"\n"+str(result.get("stdout","")),before)
        return dict(ok=True,stage=stage,hints=[])
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        return failure(stage,exc,before)


def diagnose(root,validate,selected=(".",),*,mxc=False,read=False):
    import native
    before=logs()
    try:
        with native.isolated(root,60,mxc=mxc) as client:
            validate()
            result=probe(client,read=read)
            if read or not result["ok"]:
                return result
            checks=[]
            for folder in selected:
                validate()
                item=probe(client,write=True,folder=folder)
                checks.append(dict(folder=folder,ok=item["ok"],hints=item["hints"]))
            reasons=list(dict.fromkeys(h for item in checks for h in item["hints"]))
            return dict(ok=all(c["ok"] for c in checks),stage="file",hints=reasons[:6],checks=checks)
    except (OSError,subprocess.SubprocessError,ValueError) as exc:
        return failure("connect",exc,before)


def guard(client,record,*,read=False):
    """Use the same policy as the upcoming native turn."""
    if not WINDOWS:
        return
    result=probe(client,read=read)
    record["preflight"]=result
    if not result["ok"]:
        detail="、".join(result["hints"]) or "未取得具体错误码"
        kind="只读" if read else "写入"
        raise ValueError(f"原生{kind}沙箱启动检查失败，未发送模型任务。请在项目总览运行{kind}自检。"+detail)
