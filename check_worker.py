"""One offline workspace-write check using Codex's native sandbox. No model calls."""
import argparse
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from evidence import sandbox_override, redact


def check(root):
    root = root.resolve(strict=True)
    if not (root/".git").is_dir() or root.name.lower() != "gempt-test":
        raise ValueError("Use the dedicated gempt-test Git workspace")
    exe = shutil.which("codex")
    if not exe:
        raise ValueError("Missing codex on PATH")
    token = secrets.token_hex(12)
    target = root / ("gempt-probe-"+token+".txt")
    script = ("import sys; from pathlib import Path; p=Path(sys.argv[1]); "
              "f=p.open('x',encoding='ascii'); f.write(sys.argv[2]); f.close(); "
              "assert p.read_text()==sys.argv[2]; print('PROBE_OK',sys.argv[2])")
    cmd = [exe,"sandbox",*sandbox_override(),"-c",'sandbox_mode="workspace-write"',
           "-c",'approval_policy="never"', "--",sys.executable,"-I","-B","-c",script,target.name,token]
    try:
        proc = subprocess.run(cmd,cwd=root,stdin=subprocess.DEVNULL,capture_output=True,timeout=60)
        if (proc.returncode or token.encode() not in proc.stdout or target.is_symlink()
                or not target.is_file() or target.read_bytes()!=token.encode()):
            print("Probe failed, exit",proc.returncode, file=sys.stderr)
            print(redact(proc.stderr.decode("utf8","replace"),1200),file=sys.stderr)
            return 1
        print("SANDBOX_OK: Python started, created a new file and verified contents.")
        return 0
    finally:
        if not target.is_symlink() and target.is_file() and target.read_bytes()==token.encode():
            target.unlink()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--root",required=True,type=Path)
    try:
        sys.exit(check(parser.parse_args().root))
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        sys.exit(f"Probe stopped: {type(exc).__name__}. Check location, Codex and sandbox setup.")
