"""Local opt-ins. Only the authenticated console can change them."""
import json
import os
from pathlib import Path
import stat

from workspace import check


def settings(db, binding):
    row=db.execute("SELECT options FROM development WHERE binding=?", (binding,)).fetchone()
    return json.loads(row[0]) if row else dict(network=False, gradle=False, roots=[])


def summary(options):
    return dict(network=options["network"],gradle=options["gradle"],extra_count=len(options["roots"]))


def cache_dir(binding):
    return Path.home().resolve()/".gempt-gradle"/binding


def local_dir(path, create=False):
    check(path.is_absolute() and len(path.parts)>(1 if os.name=='nt' else 2) and ".." not in path.parts
          and not str(path).startswith(("//","\\\\")), "请指定具体的本机绝对目录")
    if os.name=="nt":
        import ctypes
        check(ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor))==3 and
              all(not p.endswith((".", " ")) and not any(c in p for c in ':*?<>|"~')
                  and not (os.path.isreserved(p) if hasattr(os.path,"isreserved") else Path(p).is_reserved()) for p in path.parts[1:]),"仅支持本机固定磁盘上的普通目录")
    current=Path(path.anchor)
    for part in path.parts[1:]:
        current=current/part
        if create:
            current.mkdir(exist_ok=True, mode=0o700)
        info=current.lstat()
        check(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
              and not getattr(info,"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT,
              "目录及父目录不能包含链接或联接点")
    check(path.resolve(strict=True)==path,"请使用实际目录路径")
    return path


def validate(options, meta, reg, *, create=False):
    check(meta["access"]=="work","请先将项目设为可写")
    check(type(options) is dict and set(options)=={"network","roots","gradle"}
          and type(options["network"]) is bool and type(options["gradle"]) is bool
          and type(options["roots"]) is list and len(options["roots"])<=4,"无效开发权限")
    if not options["gradle"] and not options["roots"]:
        return dict(network=options["network"],roots=[],gradle_home=None)
    home=Path.home().resolve()
    reserved=[Path(__file__).resolve().parent,reg.home,home/".gempt-gradle",
              home/".gemini",home/".codex",home/".ssh",home/".gnupg",home/".aws",
              home/".config",home/".gradle"/"init.d",home/".android",
              Path(os.environ.get("CODEX_HOME") or home/".codex").resolve()]
    if os.name=="nt":
        check(all(Path(raw) != home/"AppData" for raw in options["roots"] if isinstance(raw,str)),
              "请指定具体的缓存目录")
        reserved.extend(Path(os.environ[k]).resolve() for k in
                        ("SystemRoot","ProgramFiles","ProgramFiles(x86)","ProgramData") if os.getenv(k))
    else:
        reserved.extend(map(Path,("/etc","/usr","/bin","/boot","/dev","/proc","/sys","/root")))
    projects=[Path(r["root"]) for r in reg.rows()]
    roots=[]
    try:
        for raw in options["roots"]:
            check(isinstance(raw,str) and 0<len(raw)<=400 and raw.isprintable() and raw==raw.strip(),
                  "每行填写一个已有目录")
            path=Path(raw)
            check(home!=path and not home.is_relative_to(path) and
                  not any(part.casefold() in (".git",".agents",".codex",".ssh") for part in path.parts)
                  and all(not path.is_relative_to(p) and not p.is_relative_to(path)
                          for p in reserved+projects+roots),"不能授权主目录、受保护目录、已登记项目或重叠目录")
            roots.append(local_dir(path))
        if options["gradle"]:
            cache=cache_dir(meta["binding"])
            check(all(not cache.is_relative_to(p) and not p.is_relative_to(cache) for p in projects),
                  "缓存位置与登记项目冲突")
            roots.append(local_dir(cache,create=create))
    except (OSError,RuntimeError):
        raise ValueError("目录不可用，请检查路径或在开发权限中取消该授权") from None
    return dict(network=options["network"],roots=list(map(str,roots)),
                gradle_home=str(cache) if options["gradle"] else None)


def save(db, reg, meta, options, previous):
    check(previous==settings(db,meta["binding"]),"开发权限已变更，请刷新")
    validate(options,meta,reg,create=True)
    db.execute("INSERT OR REPLACE INTO development VALUES(?,?)",(meta["binding"],json.dumps(options)))
    db.execute("DELETE FROM repo_checks WHERE binding=?",(meta["binding"],))
    db.execute("DELETE FROM android_checks WHERE binding=?",(meta["binding"],))


def environment(grant):
    if grant and grant["gradle_home"]:
        return dict(os.environ,GRADLE_USER_HOME=grant["gradle_home"])
    return None
