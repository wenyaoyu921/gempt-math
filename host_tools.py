"""Windows build paths. Read-only discovery, never run a candidate to identify it."""
import json
import os
from pathlib import Path
from itertools import islice

from development import local_dir
from workspace import check

KEYS=("jdk","sdk","gradle")


def settings(db,binding):
    row=db.execute("SELECT paths FROM host_tools WHERE binding=?",(binding,)).fetchone()
    return json.loads(row[0]) if row else dict.fromkeys(KEYS,"")


def persist(db,binding,values):
    db.execute("INSERT OR REPLACE INTO host_tools(binding,paths) VALUES(?,?)",
               (binding,json.dumps(values)))


def studio_locations():
    if os.name!="nt":
        return
    import winreg
    for base in (winreg.HKEY_LOCAL_MACHINE,winreg.HKEY_CURRENT_USER):
        for key,value in ((r"SOFTWARE\Android Studio","Path"),
                          (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Android Studio","InstallLocation"),
                          (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\studio64.exe","")):
            try:
                with winreg.OpenKey(base,key) as entry:
                    raw=winreg.QueryValueEx(entry,value)[0]
                if isinstance(raw,str) and raw:
                    path=Path(raw.strip('"'))
                    yield (path.parent.parent if not value else path)/"jbr"
            except OSError:
                continue


def candidates():
    for var in ("JAVA_HOME","STUDIO_JDK"):
        if os.getenv(var):
            yield "jdk",Path(os.environ[var])
    yield "jdk",Path(os.getenv("ProgramFiles") or r"C:\Program Files")/"Android"/"Android Studio"/"jbr"
    for path in studio_locations():
        yield "jdk",path
    for folder in os.getenv("PATH","").split(os.pathsep):
        path=Path(folder.strip('"'))
        if path.is_absolute() and path.name.lower()=="bin":
            yield "jdk",path.parent
    for var in ("ANDROID_HOME","ANDROID_SDK_ROOT"):
        if os.getenv(var):
            yield "sdk",Path(os.environ[var])
    yield "sdk",Path(os.getenv("LOCALAPPDATA") or Path.home()/"AppData"/"Local")/"Android"/"Sdk"
    if os.getenv("GRADLE_HOME"):
        yield "gradle",Path(os.environ["GRADLE_HOME"])/"bin"/"gradle.bat"
    # Suggestions only. Never silently choose a cached distribution.
    try:
        dists=local_dir(Path.home().resolve()/".gradle"/"wrapper"/"dists")
        for path in islice(dists.glob("gradle-*/*/gradle-*/bin/gradle.bat"),32):
            yield "gradle",path
    except (OSError,RuntimeError,ValueError):
        pass


def checked(kind,path,projects):
    check(path.is_absolute() and str(path).isprintable()
          and not any(c in str(path) for c in '"%;!^&|<>\r\n')
          and not any(path.is_relative_to(root) for root in projects),
          "请使用项目外的可信安装路径，不要加引号或命令参数")
    try:
        if kind=="gradle":
            check(path.name.lower()=="gradle.bat" and path.parent.name.lower()=="bin"
                  and not any(c in str(path) for c in "()"),"请选择 bin 下的 gradle.bat 文件")
            local_dir(path.parent)
            check(path.is_file() and not path.is_symlink() and path.resolve()==path,"找不到 gradle.bat")
        elif kind=="jdk":
            local_dir(path/"bin")
            for name in ("java.exe","javac.exe"):
                file=path/"bin"/name
                check(file.is_file() and not file.is_symlink() and file.resolve()==file,
                      "JDK 目录缺少 bin/"+name+"，请选择 jbr 或 JDK 根目录")
        else:
            local_dir(path/"platforms")
    except (OSError,RuntimeError):
        raise ValueError(dict(jdk="请检查 JDK 根目录和 bin 子目录",sdk="请检查 Android SDK 根目录和 platforms 子目录",
                              gradle="请检查 Gradle 安装目录中的 bin/gradle.bat")[kind]) from None
    return str(path)


def discover(projects):
    found={key:[] for key in KEYS}
    for key,path in candidates():
        try:
            raw=checked(key,path,projects)
            if raw not in found[key]:
                found[key].append(raw)
        except (OSError,ValueError,RuntimeError):
            continue
    return found


def validate(values,projects):
    check(isinstance(values,dict) and set(values)==set(KEYS)
          and all(type(s) is str and len(s)<=500 and s==s.strip() for s in values.values()),
          "本机工具路径格式有误")
    return {k:checked(k,Path(v),projects) if v else "" for k,v in values.items()}


def resolve(saved,projects):
    paths=validate(saved,projects)
    if not paths["jdk"] or not paths["sdk"]:
        # Stop as soon as both are known, without choosing a Gradle version.
        for kind,candidate in candidates():
            if kind=="gradle":
                break
            if not paths[kind]:
                try:
                    paths[kind]=checked(kind,candidate,projects)
                except (OSError,ValueError,RuntimeError):
                    continue
            if paths["jdk"] and paths["sdk"]:
                break
    check(paths["jdk"],"没有找到 JDK，请先在「构建环境」填写 Android Studio 的 jbr 目录")
    return paths


def environment(cache,tools):
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(("GEMPT","CODEX","OPENAI","GITHUB_","GH_"))}
    env["GRADLE_USER_HOME"]=str(cache)
    env["JAVA_HOME"]=tools["jdk"]
    env["PATH"]=str(Path(tools["jdk"])/"bin")+os.pathsep+env.get("PATH","")
    if tools["sdk"]:
        env["ANDROID_HOME"]=tools["sdk"]
        if "ANDROID_SDK_ROOT" in env:
            env["ANDROID_SDK_ROOT"]=tools["sdk"]
    return env
