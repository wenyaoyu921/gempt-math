"""Install GemPT in a dedicated Antigravity IDE test workspace, offline."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

APP = Path(__file__).resolve().parent


def check(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "Duplicate JSON keys, refusing to merge")
    return obj


def read(path):
    check(not path.is_symlink(), f"Refusing symlink: {path}")
    return path.read_bytes() if path.exists() else None


def merge(old, entry):
    obj = {} if old is None else json.loads(old, object_pairs_hook=unique)
    check(isinstance(obj, dict), "Expected JSON object")
    servers = obj.setdefault("mcpServers", {})
    check(isinstance(servers, dict), "Invalid mcpServers")
    if "gempt" in servers:
        check(servers["gempt"] == entry, "Different gempt entry found, left unchanged")
        return old
    servers["gempt"] = entry
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+"\n").encode()


def write(path, before, after):
    if before == after:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    check(read(path) == before, f"Changed during setup: {path}")
    if before is not None:
        backup = path.with_name(path.name + ".gempt-" + str(time.time_ns()) + ".bak")
        with backup.open("xb") as f:
            f.write(before)
        print("Backup:", backup)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(after)
    try:
        check(read(path) == before, "Concurrent change detected, rerun setup")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    print("Updated:", path)


def probe(entry):
    messages = [
        {"id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18",
          "capabilities":{},"clientInfo":{"name":"gempt-setup","version":"1"}}},
        {"method":"notifications/initialized"},
        {"id":2,"method":"tools/list"},
        {"id":3,"method":"tools/call","params":{"name":"history","arguments":{}}}]
    wire = "".join(json.dumps(dict(m,jsonrpc="2.0"))+"\n" for m in messages)
    proc = subprocess.run([entry["command"], *entry["args"]], input=wire.encode(),
                          capture_output=True, timeout=20)
    check(proc.returncode == 0, "MCP startup failed. Check Python, TOML and workspace access.")
    replies = {m["id"]:m["result"] for m in map(json.loads,proc.stdout.splitlines())}
    check(replies[1]["serverInfo"]["name"] == "gempt", "Unexpected MCP server")
    check({"history","act","evidence"} <= {t["name"] for t in replies[2]["tools"]}, "Missing tools")
    check(not replies[3].get("isError") and
          isinstance(json.loads(replies[3]["content"][0]["text"]), list), "history failed")
    print("Local MCP OK: initialize, tools/list, history. No model called.")


def setup(root, app=APP):
    root = root.absolute()
    check(root.name.lower() == "gempt-test", "Use a dedicated gempt-test folder")
    check(not root.is_symlink(), "Workspace cannot be a symlink")
    root = root.resolve()
    check(not root.is_relative_to(app) and not app.is_relative_to(root),
          "Keep the workspace separate from GemPT")
    check(shutil.which("codex"), "Codex missing from PATH")
    check(shutil.which("git"), "Git missing from PATH")
    for part in (root/".agents",root/".git"):
        check(not part.is_symlink() and part.resolve().parent == root,
              "Unexpected directory link")
    if root.exists() and not (root/".git").is_dir():
        check(not any(root.iterdir()), "Non-empty folder without its own Git repository")
    cfg = app/"config.toml"
    original = read(cfg)
    data = original if original is not None else (app/"config.example.toml").read_bytes()
    values = tomllib.loads(data.decode("utf-8-sig"))
    defaults = (app/"config.example.toml").read_bytes()
    baseline = tomllib.loads(defaults.decode("utf-8-sig"))
    legacy = {key:value for key,value in baseline.items() if not key.endswith("_effort")}
    # Historical empty model template used the original dispatch limits.
    legacy.update(math="", work="",daily=20,rounds=6,timeout=600)
    if values == legacy and not any(line.strip().startswith("#") and
            not line.startswith("# Fill exact model IDs") for line in data.decode("utf-8-sig").splitlines()):
        data, values = defaults, baseline
    for role in ("math","work"):
        check(isinstance(values.get(role),str) and values[role].strip(),
              f"Set {role} in config.toml first. Existing file preserved.")
        print(role, "effort:", values.get(role+"_effort") or "CLI default")
    mcp = root/".agents"/"mcp_config.json"
    entry = {"command":sys.executable,"args":[str(app/"gempt.py"),"--config",str(cfg),
                                             "--root",str(root)]}
    old = read(mcp)
    updated = merge(old,entry)
    rules = root/"GEMINI.md"
    prior = read(rules)
    template = (app/"GEMINI.md").read_bytes()
    if prior is None:
        instructions = template
    elif any(template.decode().split(marker,1)[0].strip().splitlines() ==
             prior.decode("utf-8-sig").strip().splitlines()
             for marker in ("<!-- gempt:evidence-v1 -->","<!-- gempt:deliberate-v1 -->","<!-- gempt:brief-v1 -->")):
        instructions = template
    elif template.decode().splitlines() == prior.decode("utf-8-sig").splitlines():
        instructions = prior
    else:
        marker = b"<!-- gempt:begin -->"
        if marker in prior:
            check(b"<!-- gempt:end -->" in prior, "Incomplete GemPT rule block")
            instructions = prior
            for revision in (b"<!-- gempt:evidence-v1 -->",b"<!-- gempt:deliberate-v1 -->",b"<!-- gempt:brief-v1 -->"):
                if revision not in instructions:
                    instructions += b"\n" + template[template.index(revision):]
        else:
            instructions = prior + b"\n\n" + marker + b"\n" + template + b"\n<!-- gempt:end -->\n"
    root.mkdir(parents=True,exist_ok=True)
    if not (root/".git").exists():
        subprocess.run(["git","init","-q",str(root)],check=True)
    check(subprocess.run(["git","-C",str(root),"rev-parse","--show-toplevel"],
                         capture_output=True).returncode == 0, "Invalid Git workspace")
    write(cfg,original,data)
    probe(entry)
    ignore = root/".gitignore"
    before = read(ignore)
    lines = (before or b"").splitlines()
    additions = [x for x in (b"/.agents/mcp_config.json",b"*.gempt-*.bak")
                 if x not in lines]
    if additions:
        write(ignore,before,(before or b"")+ (b"\n" if before else b"") +
              b"\n".join(additions)+b"\n")
    write(rules,prior,instructions)
    write(mcp,old,updated)
    print("Ready for IDE verification:",root)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--root",type=Path,default=APP.parent/"gempt-test")
    try:
        setup(parser.parse_args().root)
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError) as exc:
        sys.exit(f"Setup stopped: {exc}")
