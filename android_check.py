"""Bounded, offline Android inventory. Never run a project wrapper or a build script."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import native
import sandbox_check as sc


JAVA = """import java.io.File;
class GemptDirectoryCheck {
    public static void main(String[] args) {
        System.out.println(Runtime.version().feature());
        for (String arg : args) {
            File f = new File(arg);
            System.out.println(!f.exists() ? "missing" : !f.isDirectory() ? "not_directory"
                               : f.canWrite() ? "yes" : "no");
        }
    }
}"""

# Constant program executed with isolated Python in the actual worker sandbox.
PROBE = r'''import os, sys, json, tempfile, subprocess, shutil, re
from pathlib import Path
root=Path.cwd()
source,home,*targets=sys.argv[1:]
gradle=Path(home or os.environ.get("GRADLE_USER_HOME") or Path.home()/".gradle")
def regular(p):
    return p.is_file() and not p.is_symlink()
def text(p):
    if not regular(p):
        return ""
    with p.open("rb") as f:
        return f.read(65536).decode("utf-8","replace")
def present(folder,pattern):
    try:
        return any(x.is_file() for x in folder.glob(pattern))
    except OSError:
        return False
def flag(x):
    return "yes" if x else "missing"
def write(folder):
    if not folder.is_dir():
        return "missing"
    try:
        with tempfile.TemporaryDirectory(prefix="gempt-check-",dir=folder) as d:
            with (Path(d)/"test").open("xb") as f:
                f.write(b"ok")
        return "yes"
    except OSError:
        return "no"
out={}
win=os.name=="nt"
local=Path(os.getenv("LOCALAPPDATA") or Path.home()/"AppData"/"Local")
sdkprop=re.search(r"(?m)^\s*sdk\.dir\s*=\s*(.+)$",text(root/"local.properties"))
sdk=Path(sdkprop[1].strip().replace(r"\:",":").replace("\\\\","\\") if sdkprop else
         os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or
         (local/"Android"/"Sdk" if win else Path.home()/"Android"/"Sdk"))
out["platform"]=flag(present(sdk/"platforms","android-*/android.jar"))
out["tools"]=flag(present(sdk/"build-tools","*/aapt2"+(".exe" if win else "")))
wrapper=root/"gradle"/"wrapper"
url=text(wrapper/"gradle-wrapper.properties")
out["wrapper"]=flag(regular(root/("gradlew.bat" if win else "gradlew")) and
                    regular(wrapper/"gradle-wrapper.jar") and "distributionUrl" in url)
m=re.search(r"gradle-([0-9.]+)-(?:bin|all)\.zip",url)
out["distribution"]=flag(present(gradle/"wrapper"/"dists",
    "gradle-"+m[1]+"-*/*/gradle-"+m[1]+"/bin/gradle"+(".bat" if win else ""))) if m else "unknown"
out["cache_write"]=write(gradle)
for key,group in (("compose","androidx.compose.*"),("room","androidx.room"),("ksp","com.google.devtools.ksp")):
    folder=gradle/"caches"/"modules-2"/"files-2.1"
    out[key]=flag(any(present(folder,group+"/*/*/*/*."+ext) for ext in ("jar","aar")))
out["java"]="missing"
for i in range(len(targets)):
    out["dir"+str(i)]="unknown"
env={k:v for k,v in os.environ.items() if k.upper() not in
     ("JAVA_TOOL_OPTIONS","_JAVA_OPTIONS","JDK_JAVA_OPTIONS","CLASSPATH","JDK_JAVAC_OPTIONS")}
exe="java.exe" if win else "java"
choices=[]
if os.getenv("JAVA_HOME"):
    choices.append(Path(os.environ["JAVA_HOME"])/"bin"/exe)
if win:
    choices.append(Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"Android"/"Android Studio"/"jbr"/"bin"/exe)
found=shutil.which(exe)
if found:
    choices.append(Path(found))
for candidate in choices:
    if not candidate.is_absolute() or not candidate.is_file() or candidate.resolve().is_relative_to(root.resolve()):
        continue
    out["java"]="unavailable"
    try:
        with tempfile.TemporaryDirectory(prefix="gempt-jdk-",dir=root) as d:
            file=Path(d)/"GemptDirectoryCheck.java"
            file.write_text(source,encoding="ascii")
            p=subprocess.run([str(candidate),"-cp",d,str(file),*targets],cwd=root,env=env,timeout=20,
                             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL)
            lines=p.stdout.decode("ascii","replace").splitlines()
            if p.returncode==0 and len(lines)==1+len(targets) and lines[0].isdigit():
                out["java"]=lines[0]
                for i,x in enumerate(lines[1:]):
                    out["dir"+str(i)]=x
    except (OSError,subprocess.TimeoutExpired):
        pass
    break
print(json.dumps(out))
'''


def inspect(client, grant, folders):
    exe=Path(sys.executable)
    if exe.name.lower()=="pythonw.exe":
        exe=exe.with_name("python.exe")
    params=dict(command=[str(exe),"-I","-S","-B","-c",PROBE,JAVA,grant["gradle_home"] or "",*folders],
                cwd=str(client.root),timeoutMs=40000,
                sandboxPolicy=sc.policy("work",dict(grant,network=False)))
    result=client.request("command/exec",params)
    if result.get("exitCode")!=0:
        raise ValueError("Android probe did not complete")
    values=json.loads(result["stdout"])
    keys=["java","platform","tools","wrapper","distribution","cache_write","compose","room","ksp"]
    keys+=["dir"+str(i) for i in range(len(folders))]
    if not isinstance(values,dict) or set(keys)!=set(values):
        raise ValueError("Unexpected inventory")
    for k,v in values.items():
        if not isinstance(v,str) or not (v in ("yes","no","unknown","missing","not_directory","unavailable")
                                         or (k=="java" and re.fullmatch("[0-9]{1,3}",v))):
            raise ValueError("Unexpected marker")
    return values


def diagnose(root,validate,grant,folders,mxc):
    before=sc.logs()
    try:
        with native.isolated(root,75,mxc=mxc,grant=dict(grant,network=False)) as client:
            validate()
            data=inspect(client,grant,folders)
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
        return dict(sc.failure("android",exc,before),mxc=mxc)
    return dict(stage="inventory",folders=folders,items=data,mxc=mxc)
