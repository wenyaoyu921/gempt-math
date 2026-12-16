"""Bounded local execution evidence from Codex JSONL and independent Git snapshots."""
import hashlib
import json
import os
from pathlib import Path
import re
import tomllib

from git_audit import compute_git_delta, get_git_status_map

def sandbox_override(home=None):
    """Preserve only the user's selected Windows isolation backend under --ignore-user-config."""
    if os.name != "nt" and home is None:
        return []
    directory = Path(home or os.environ.get("CODEX_HOME") or Path.home()/".codex")
    config = directory / "config.toml"
    if not config.is_file():
        return []
    try:
        mode = tomllib.loads(config.read_text(encoding="utf-8-sig")).get("windows", {}).get("sandbox")
    except (OSError, ValueError, AttributeError):
        raise ValueError("Cannot read Windows sandbox mode. Check Codex config.") from None
    if mode is None:
        return []
    if mode not in ("mxc", "elevated", "unelevated"):
        raise ValueError("Unknown Windows sandbox mode. Check Codex config.")
    return ["-c", "windows.sandbox="+json.dumps(mode)]


def redact(value, limit=2000):
    text = str(value or "")[:limit+512]
    text = re.sub(r'(?i)(bearer\s+|(?:password|secret|token|api[_-]?key|authorization|cookie)["\x27\s:=]+)[^\r\n]+',
                  r'\1[redacted]', text)
    text = re.sub(r'(?i)\b(?:sk-|ghp_|github_pat_)[\w-]{6,}', '[redacted]', text)
    return text[:limit] + ("…[truncated]" if len(text)>limit else "")


def token_counts(raw):
    if not isinstance(raw,dict):
        return None
    values=[raw.get("input_tokens",raw.get("inputTokens")),
            raw.get("cached_input_tokens",raw.get("cachedInputTokens",0)),
            raw.get("output_tokens",raw.get("outputTokens"))]
    if not all(type(v) is int and 0<=v<=10**12 for v in values) or values[1]>values[0]:
        return None
    return dict(input=values[0],cached=values[1],output=values[2],total=values[0]+values[2])


def helper_launch_canceled(text):
    """Require the setup-helper signature, not a generic exit code or cancellation."""
    return bool(re.search(r"\borchestrator_helper_launch_cancell?ed\b|"
                          r"\bshellexecuteexw failed to launch setup helper:\s*1223\b",
                          text or "", re.I))


def helper_exit_nonzero(text):
    """Match a setup helper failure, not a generic shell exit status."""
    return bool(re.search(r"\borchestrator_helper_exit_nonzero\b|"
                          r"\bsetup helper exited with status\s+Some\(-?[1-9]\d*\)",
                          text or "", re.I))


def collect(record, stdout, stderr, code):
    record.update(exit_code=code, commands=[], errors=[], turn_completed=False)
    record["stderr_tail"] = redact((stderr or b"")[-4096:].decode("utf8","replace"),4096)
    for line in (stdout or b"").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            record["invalid_json"] = True
            continue
        if not isinstance(event,dict):
            record["invalid_json"] = True
            continue
        kind = event.get("type")
        if kind == "turn.completed":
            record["turn_completed"] = True
            counts=token_counts(event.get("usage"))
            if counts is not None:
                record.update(usage=counts,usage_source="cli")
        elif kind in ("turn.failed","error"):
            record["errors"] = (record["errors"]+[redact(event.get("error") or event.get("message"),500)])[-6:]
            if kind == "turn.failed":
                record["turn_failed"] = True
        elif kind == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "command_execution":
                record["commands"].append(dict(
                    command=redact(item.get("command"),1024),
                    output=redact(item.get("aggregated_output"),3000),
                    exit_code=item.get("exit_code"), status=item.get("status")))
                cmd=record["commands"][-1]
                if cmd["status"]=="failed" or cmd["exit_code"] not in (None,0):
                    if helper_launch_canceled(cmd["output"]):
                        cmd["helper_launch_canceled"]=True
                    elif helper_exit_nonzero(cmd["output"]):
                        cmd["helper_exit_nonzero"]=True
                if len(record["commands"]) > 20:
                    record["commands"].pop(0)
                    record["earlier_commands_omitted"] = True
            elif item.get("type") == "file_change":
                for command in record["commands"]:
                    command["later_patch"] = True
                if item.get("status") == "failed":
                    record["patch_failed"] = True


def digest(root, name):
    path = root / name
    if not path.resolve().is_relative_to(root) or path.is_symlink() or not path.is_file():
        return None
    if path.stat().st_size > 32*1024*1024:
        return None
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def finish(root, before, record):
    delta = compute_git_delta(str(root),before)
    changed = delta["changed_files"]
    record["git_ok"] = delta["is_git_repo"]
    record["head_before"] = delta.get("head_before")
    record["head_after"] = delta.get("head_after")
    record["files"] = changed[:100]
    record["file_count"] = len(changed)
    for item in record["files"]:
        try:
            item["sha256"] = digest(root,item["path"])
        except (OSError, RuntimeError):
            item["sha256"] = None


def verify(root, record, index, artifact):
    if not record or not record.get("git_ok") or record.get("exit_code") != 0:
        raise ValueError("Missing audit or failed worker. Request work with verification.")
    if not record.get("turn_completed") or record.get("turn_failed") or record.get("invalid_json"):
        raise ValueError("No complete Codex turn")
    commands = record["commands"]
    if type(index) is not int or not 0 <= index < len(commands):
        raise ValueError("Select a verification command_index from evidence (zero-based)")
    cmd = commands[index]
    if cmd["status"] != "completed" or cmd["exit_code"] != 0 or not cmd["output"].strip():
        raise ValueError("Verification needs a successful command with output")
    if cmd.get("later_patch"):
        raise ValueError("Run the verification after the last patch")
    if any(c["exit_code"] != 0 or c["status"] != "completed" for c in commands[index+1:]):
        raise ValueError("Later command failed. Repeat verification.")
    item = next((x for x in record["files"] if x["path"]==artifact),None)
    if not item or not item.get("sha256") or digest(root,artifact) != item["sha256"]:
        raise ValueError("Select a changed artifact with matching SHA-256")
