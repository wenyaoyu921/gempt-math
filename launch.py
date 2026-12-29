"""One pass for the Windows preview. Never registers, authorizes or launches a model."""
from pathlib import Path
import argparse
import os
import shutil
import sqlite3
import subprocess
import sys

APP=Path(__file__).resolve().parent
BRANCH="preview/native-sessions"
UPSTREAM={
    "https://github.com/wenyaoyu921/gempt-math",
    "git@github.com:wenyaoyu921/gempt-math",
    "ssh://git@github.com/wenyaoyu921/gempt-math",
}


def check(ok,message):
    if not ok:
        raise ValueError(message)


def run(argv,timeout=60,quiet=False):
    proc=subprocess.run(argv,cwd=APP,timeout=timeout,capture_output=quiet)
    check(proc.returncode==0,"Failed: "+" ".join(argv[:3]))
    return (proc.stdout or b"").decode("utf-8","replace").strip()


def git(*args):
    return run(["git",*args],timeout=180,quiet=True)


def check_idle(home):
    # Read all GemPT states including workspaces also opened by the legacy MCP.
    import contextlib
    if home.is_dir():
        for path in home.glob("*/state.sqlite3"):
            with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                busy=db.execute("""SELECT 1 FROM events WHERE state='running' AND seq IN
                    (SELECT max(seq) FROM events GROUP BY task) LIMIT 1""").fetchone()
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='host_builds'").fetchone():
                    from workspace import building
                    check(not building(db),"Wait for the local build before updating.")
                check(not busy,"Running or interrupted task detected. Inspect history before updating.")


def update():
    check(git("branch","--show-current")==BRANCH,"Select the preview branch first.")
    check(not git("status","--porcelain"),"Local changes found. Nothing was discarded.")
    check(git("remote","get-url","origin").removesuffix(".git") in UPSTREAM,"Check origin manually")
    git("fetch","origin","refs/heads/"+BRANCH)
    old=git("rev-parse","HEAD")
    new=git("rev-parse","FETCH_HEAD")
    git("merge-base","--is-ancestor",old,new)
    git("merge","--ff-only",new)
    check(git("rev-parse","HEAD")==new,"Update did not reach the expected revision")
    print("Preview:",old[:8],"->",new[:8],flush=True)


def upgrade_limits(path):
    """Back up and edit just the original three template settings, preserving other TOML."""
    import re
    import tomllib
    from setup_antigravity import read,write
    from workspace import DEFAULT_LIMITS
    old=read(path)
    if not old:
        return
    values=tomllib.loads(old.decode("utf-8-sig"))
    legacy=dict(rounds=6,daily=20,timeout=600)
    if any(values.get(k)!=v for k,v in legacy.items()):
        return
    data=old.decode("utf-8-sig")
    for key,value in legacy.items():
        pattern=rf"(?m)^([ \t]*{key}[ \t]*=[ \t]*){value}(?=[ \t]*(?:#.*)?\r?$)"
        data,count=re.subn(pattern,lambda m:m[1]+str(DEFAULT_LIMITS[key]),data)
        if count!=1:
            return
    if tomllib.loads(data)!={**values,**DEFAULT_LIMITS}:
        return
    write(path,old,data.encode("utf-8-sig" if old.startswith(bytes.fromhex("efbbbf")) else "utf-8"))
    print("Updated legacy dispatch defaults: 50 rounds per task, 100 per UTC day, 3600s per run.")


def prepare(project,install):
    from gempt import load_config
    from setup_hub import install as install_hub, probe
    import native
    from projects import Registry
    cfg=APP/"config.toml"
    source=cfg if cfg.is_file() else APP/"config.example.toml"
    settings=load_config(source)
    for role in ("math","work","discuss"):
        if role=="discuss" and role not in settings:
            continue
        from workspace import validate_model
        validate_model(settings.get(role),settings.get(role+"_effort",""))
    check(all((APP/"web"/file).is_file() for file in ("app.js","style.css","index.html")),"Missing console assets")
    check((APP/"skills"/"gempt-deliberate"/"SKILL.md").is_file(),"Missing Gemini discussion skill")
    if project:
        meta=Registry().resolve(project)
        with native.isolated(Path(meta["root"]),25):
            print("Native handshake/config OK. No thread or model turn.",flush=True)
    else:
        print("Native handshake skipped. Supply --project ID for an authorized workspace.",flush=True)
    if install:
        if not cfg.exists():
            with cfg.open("xb") as f:
                f.write(source.read_bytes())
        install_hub(Path.home()/".gemini"/"config")
        upgrade_limits(cfg)
        if sys.platform == "win32":
            import desktop
            try:
                desktop.shortcuts()
            except (OSError, ValueError, subprocess.SubprocessError, KeyError) as exc:
                print(f"Shortcut warning: {exc} Use GemPT-Console.cmd or python desktop.py install.")
    else:
        probe({"command":sys.executable,"args":[str(APP/"hub.py"),"--config",str(source)]})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project",help="Registered ID for optional native handshake")
    parser.add_argument("--install",action="store_true",help="Install or upgrade after checks")
    parser.add_argument("--update",action="store_true",help="Fast-forward the official preview and relaunch")
    parser.add_argument("--open",action="store_true",help="Open local console after checks")
    args=parser.parse_args()
    check(sys.version_info >= (3,11),"Python 3.11+ required.")
    check(shutil.which("git") and shutil.which("codex"),"Git and Codex must be on PATH.")
    if args.update or (args.install and args.open):
        # Also runs after an older updater has fast-forwarded and restarted this script.
        import desktop
        desktop.ensure_console_closed()
    if args.install or args.update:
        check_idle(Path.home()/".gempt")
    if args.update:
        update()
        return subprocess.call([sys.executable,str(APP/"launch.py"),*[s for s in sys.argv[1:] if s!="--update"]],cwd=APP)
    print("Checking GemPT using",sys.version.split()[0],flush=True)
    run(["git","--version"])
    run(["codex","--version"])
    run([sys.executable,"-m","unittest","-q"],timeout=600)
    prepare(args.project,args.install)
    print("Checks passed. No model called. IDE and real turns still require verification.",flush=True)
    if args.open:
        if sys.platform == "win32":
            import desktop
            desktop.open_console()
        else:
            import console
            console.main()
    return 0


if __name__=="__main__":
    for key in list(os.environ):
        if key.upper().startswith("GIT_"):
            del os.environ[key]
    try:
        sys.exit(main())
    except (ValueError,OSError,sqlite3.Error,subprocess.SubprocessError,KeyError,TypeError) as exc:
        sys.exit(f"Stopped: {exc}")
