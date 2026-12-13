"""One local decision per request. No approval token, shell, model or project content in MCP."""
from pathlib import Path
import os
import re
import stat
import subprocess
import sys

from projects import APP, require, signature
from gempt import state_path

LIMIT = 8
ACTIONS = {
    "scan": "仅列出本目录及直属子目录中的项目路径和类型，返回给 Gemini。不会登记。",
    "link": "只读接入下列已有 Git 项目。不会改动仓库。",
    "create": "新建一个目录，初始化本地 Git 仓库并只读接入。",
    "init": "在已有文件夹中新增 .git 并只读接入。不会暂存或提交文件。",
}
ENTRY = dict(type="object", required=["root","project","name"], additionalProperties=False,
             properties={k:{"type":"string"} for k in ("root","project","name")})
SCHEMA = dict(op={"type":"string","enum":list(ACTIONS)}, parent={"type":"string"},
              items={"type":"array","minItems":1,"maxItems":LIMIT,"items":ENTRY})


def ask(message):
    # Isolate the UI so a closed IDE or unattended prompt cannot block stdio indefinitely.
    code = """
import sys
message = sys.stdin.buffer.read().decode("utf-8")
if sys.platform == "win32":
    import ctypes
    # Yes/No, information, default No, foreground, topmost.
    ok = ctypes.windll.user32.MessageBoxW(None, message, "GemPT · 本机确认", 0x50144) == 6
else:
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    root.withdraw()
    ok = messagebox.askyesno("GemPT · 本机确认", message, default="no", parent=root)
if ok:
    sys.stdout.buffer.write(b"yes")
"""
    try:
        result = subprocess.run([sys.executable, "-I", "-S", "-c", code], input=message.encode(),
                                capture_output=True, timeout=45, cwd=APP)
    except subprocess.TimeoutExpired:
        raise ValueError("本机确认已超时，未执行。请先核对项目列表。") from None
    require(result.returncode == 0, "无法显示本机确认框。请在交互桌面运行 Hub 或使用本机 projects.py。")
    return result.stdout == b"yes"


def local_path(raw):
    # Lexical checks only before consent. Never look up a network share to display a prompt.
    require(isinstance(raw,str) and raw.isprintable() and len(raw)<=400 and raw==raw.strip(),
            "Use a printable absolute path")
    path = Path(raw)
    require(path.is_absolute() and path.parent!=path and not raw.startswith(("//","\\\\"))
            and ".." not in path.parts and all(not part.startswith(".") for part in path.parts[1:]),
            "Choose a local non-hidden project path, not a drive or parent reference")
    if os.name == "nt":
        require(re.fullmatch("[a-zA-Z]:",path.drive) and all(
            not re.search(r'[<>:"|?*]',part) and not part.endswith((" ",".")) and
            not (os.path.isreserved(part) if hasattr(os.path,"isreserved") else Path(part).is_reserved()) for part in path.parts[1:]), "Invalid Windows path")
    return path


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def safe_dir(root, reg, creating=False, scanning=False):
    if os.name=="nt":
        import ctypes
        require(ctypes.windll.kernel32.GetDriveTypeW(root.anchor) in (2,3), "Use a local disk")
    check = root.parent if creating else root
    for part in [*reversed(check.parents),check]:
        require(not linked(part), "Links and junctions are not supported")
    require(check.is_dir() and check.resolve(strict=True)==check,"Expected an existing local directory")
    home = Path.home().resolve()
    require(root != home and not home.is_relative_to(root), "Choose a dedicated project directory")
    for reserved in (APP,reg.home):
        require(not root.is_relative_to(reserved) and (scanning or not reserved.is_relative_to(root)),
                "Keep GemPT code and state separate from projects")
    if creating:
        require(not os.path.lexists(root),"目录已存在。已有仓库请用 link，普通目录须另行确认 init。")


def discover(parent, reg):
    safe_dir(parent, reg, scanning=True)
    known = {Path(r["root"]):r["id"] for r in reg.rows()}
    result = []
    skipped = 0
    markers = ("settings.gradle","settings.gradle.kts","pyproject.toml","package.json","pom.xml","Cargo.toml")
    for folder in [parent, *sorted(parent.iterdir())]:
        if folder.name.startswith(".") or folder in (APP,reg.home):
            continue
        try:
            local_path(str(folder))
            if linked(folder) or not folder.is_dir():
                continue
            if os.path.lexists(folder/".git") and not linked(folder/".git"):
                kind = "git" if (folder/".git").is_dir() else "gitfile"
            elif any(os.path.lexists(folder/f) for f in markers):
                kind = "no-git"
            else:
                continue
        except (ValueError,OSError):
            skipped += 1
            continue
        result.append(dict(root=str(folder),kind=kind,registered=known.get(folder)))
    return dict(candidates=result,skipped=skipped)


def initialize(root):
    # mkdir is exclusive. Never reinitialize a repository, copy templates or touch tracked files.
    require(not os.path.lexists(root/".git"),"Already has a .git marker")
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)
    try:
        proc = subprocess.run(["git","-C",str(root),"init","--quiet","--template=","--initial-branch=main"],
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        require(proc.returncode==0,"Git init failed")
    except (OSError, subprocess.SubprocessError,ValueError) as exc:
        raise ValueError("Git 初始化未完成。请检查本机目录及 .git，未自动清理或重试。") from exc


def onboard(reg, args):
    op = args.get("op")
    require(isinstance(op,str) and op in ACTIONS,"Invalid project operation")
    if op=="scan":
        require(set(args)=={"op","parent"},"scan requires parent only")
        parent = local_path(args["parent"])
        require(ask(f"{ACTIONS[op]}\n\n{parent}\n\n允许这一次扫描吗？"),"已拒绝扫描")
        return discover(parent,reg)

    items = args.get("items")
    require(set(args)=={"op","items"} and isinstance(items,list)
            and 1<=len(items)<=(LIMIT if op=="link" else 1), "link accepts 1–8 items, create/init exactly one")
    entries = []
    for item in items:
        require(isinstance(item,dict) and set(item)=={"project","name","root"},"Use project, name and root only")
        project,name = item["project"],item["name"]
        reg.validate_label(project,name)
        require(name==name.strip(),"Remove spaces around the name")
        entries.append((project,name,local_path(item["root"])))
    require(len(set(x[2] for x in entries))==len(entries),"Duplicate path")
    lines = "\n\n".join(f"{i}. {name}  [{key}]\n{root}" for i,(key,name,root) in enumerate(entries,1))
    require(len(lines)<=1000,"请拆成较小的批次，以便核对路径")
    message = (f"{ACTIONS[op]}\n\n{lines}\n\n接入后，Hub 可读取项目历史，讨论时模型可读取项目内容。"
               "\n只接入可信目录。本次不运行模型，不授权 work。\n确认以上操作吗？")
    require(ask(message),"用户未批准，未执行。")
    with reg.db() as db:
        db.execute("BEGIN IMMEDIATE")
        result = []
        for project,name,root in entries:
            try:
                result.append(enroll(reg,db,op,project,name,root))
            except (ValueError,OSError,subprocess.SubprocessError) as exc:
                raise ValueError(f"{project} · 整批未登记。{exc}") from exc
    return dict(operation=op,projects=result)


def enroll(reg,db,op,project,name,root):
    safe_dir(root,reg,creating=op=="create")
    current = db.execute("SELECT * FROM projects WHERE id=?", (project,)).fetchone()
    if current is None or Path(current["root"]) != root:
        require(not state_path(root,reg.home).exists(),
                "该路径留有旧项目历史。请核对后通过本机 projects.py 处理。")
    if op=="link":
        marker = root/".git"
        require(os.path.lexists(marker) and not linked(marker) and marker.is_dir(),
                "请选择带本地 .git 目录的 Git 根目录。工作树请使用本机 projects.py。")
    else:
        reg.check_mapping(db,project,name,root)
        require(not any(os.path.lexists(p/".git") for p in root.parents),
                "不能在其他 Git 仓库内初始化项目")
        if op=="create":
            root.mkdir()
        else:
            require(not any(not linked(p) and p.is_dir() and os.path.lexists(p/".git")
                            for p in root.iterdir() if not p.is_symlink()),
                    "此目录含有子仓库，请分别接入")
        initialize(root)
    try:
        identity = signature(root,reg.home)
        return reg.insert(db,project,name,root,identity,False,False)
    except Exception as exc:
        if op!="link":
            raise ValueError(f"Git 已初始化，未完成登记。请核对后用 link 接入。{exc}") from exc
        raise
