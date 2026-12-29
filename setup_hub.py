"""Manage the gempt_hub entry, scoped rule and Gemini discussion skill."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

from setup_antigravity import APP, check, read, unique, write

SERVICE="gempt_hub"
SKILL="gempt-deliberate"
# Exact normalized 0d8ab2c rule, before independent design discussion was added.
COORDINATOR_V1="05eda71fc2cc08616968c4bc018b1f797ba0c5f8ea5d4ad9d14b25cb97bf2aa3"


def probe(entry):
    requests=[
        dict(id=1,method="initialize",params=dict(protocolVersion="2025-06-18",
             capabilities={},clientInfo=dict(name="hub-probe",version="1"))),
        dict(method="notifications/initialized"),
        dict(id=2,method="tools/list"),
        dict(id=3,method="tools/call",params=dict(name="list_projects",arguments={}))]
    wire="".join(json.dumps(dict(msg,jsonrpc="2.0"))+"\n" for msg in requests)
    proc=subprocess.run([entry["command"],*entry["args"]],input=wire.encode(),
                        capture_output=True,timeout=25)
    check(proc.returncode==0,"Hub startup failed. Check config.toml and Python.")
    replies={r["id"]:r["result"] for r in map(json.loads,proc.stdout.splitlines())}
    info=replies[1]["serverInfo"]
    check(info["name"]==SERVICE,"Wrong MCP server")
    tools={t["name"]:t for t in replies[2]["tools"]}
    check({"conversation","open_console","onboard_projects","memory","queue","list_sessions","list_projects","register_project","select_project","project_status","build_status","history","act","evidence"}
          <= tools.keys(),"Missing hub tools")
    check(set(tools["onboard_projects"]["inputSchema"]["properties"]["op"]["enum"])==
          {"scan","link","create","init"},"Incomplete project onboarding")
    check({"brief","report_seq","offset","limit"}<=tools["history"]["inputSchema"]["properties"].keys(),
          "Missing report paging")
    check(set(tools["build_status"]["inputSchema"]["required"])=={"project","binding"},
          "Incorrect build status scope")
    props=tools["act"]["inputSchema"]["properties"]
    check("native" in props.get("session",{}).get("enum",[]),
          "Missing native session option")
    check("discuss" in props["action"]["enum"],"Missing discuss action")
    check(not replies[3].get("isError") and isinstance(json.loads(replies[3]["content"][0]["text"]),list),
          "Registry unavailable")
    print(f"Hub stdio OK: {info['version']}, {len(tools)} tools, act.session, discuss, list_projects. No model called.")


def install(base, remove=False, app=APP):
    config=base/"mcp_config.json"
    rule=base/"rules"/"gempt-hub.md"
    skill=base/"skills"/SKILL/"SKILL.md"
    local=app/"config.toml"
    entry={"command":sys.executable,"args":[str(app/"hub.py"),"--config",str(local)]}
    old=read(config)
    raw=(old or b"").decode("utf-8-sig")
    obj=json.loads(raw,object_pairs_hook=unique) if raw.strip() else {}
    check(isinstance(obj,dict),"Expected JSON object")
    servers=obj.setdefault("mcpServers",{})
    check(isinstance(servers,dict),"Invalid mcpServers")
    prior=read(rule)
    template=(app/"HUB_RULES.md").read_bytes()
    prev_text=prior.decode("utf-8-sig").splitlines() if prior is not None else None
    text=template.decode()
    current=text.splitlines()
    # Recognize complete, unmodified rules from 0.3 and the first 0.4 preview.
    legacy=text.split("<!-- gempt-hub-native-v1 -->",1)[0].rstrip().splitlines()
    preview=text.split("<!-- gempt-hub-coordinator-v1 -->",1)[0].rstrip().splitlines()
    released=text.split("<!-- gempt-console-v1 -->",1)[0].rstrip().splitlines()
    # Versions before 0.6 used a CLI-only second rule. Match complete shipped texts, never prefixes.
    prior_versions = {
        COORDINATOR_V1,
        "a0abfa666175bf8b5e45d3c56dd3ca6cc6d20520400452550691840a5f6a2a98",  # 0.7.2
        "7a7248921b6e5caf6000623194933938e43df7891140cf9ae0e5924e699a7d8b",  # 0.7.1
        "3db40aaae2b9678e849ca348c18fb56bf3b5cb5f3bf88785f747589070a6b388",  # 0.7.0
        "6928445ec1a2571ed2c47a33773ca322e893d48526fa20c9dac0008c89a73423",  # 0.6.13–0.6.15
        "b5d65f7f7028b6e183ebae59b44b61182673143b8fb9742e7d03effd736c0680",  # 0.6.12
        "f7bbbe5d1b0a6bf3607dda287ab59fbbcfa4a33fb2d3ff55aad6a947c17b7796",  # 0.6.11
        "820546132da857a7bfcbd8b5f467a27a6da3e829b8f3e7879a7de2bd9ea1ae7c",  # 0.6.10
        "0751f8e8a6baa3886054e3c1ce65b76f974ccc486d9fcd5bd71d6501031b6266",  # 0.6.9
        "ea08e850fb1ce0a9c45457d4d85c7ab7c16f52fa7b5f42241a1c93005edea375",  # 0.6.8
        "e8cae8c313a3380b44aded616fafe9daf23b8f0d44e717a3a8d344ac6d5e1b2d",  # 0.6.7
        "3e06fb2e8754144fccb5b164b9c7a6b4d657104a0b0469159899cdaae6416b64",  # 0.6.6
        "47b1cc2e3ca4c891f177e26c1e31e1f0bb38c7d0d90f255dc13169dc0cc5a056",  # 0.6.4 and 0.6.5
        "63ccd0e4dbb949379f8c642d649169c206a9a4b98f19082e4b71539a817fd0e4",  # 0.6.3
        "b7a27b39eeb0d2cab1a40ac69893837d199f2d03d1e38293ec43519ce5a6534d",  # 0.6.2
        "17b55c92b53d9e850d159a94dadeeab9cd336ff6cac10e741e3b2704f0839c66",  # 0.6.1
        "6f4855d9d623614292fb40d345e7a4386413341eb7e624caee0f16e5c06c6bd8",  # 0.6.0
        "ce8452c287fe8dff3d690aa2d19617f6aabae423e8cd4fea661f2af7a1679be1",
        "f99d132fdacdf9abfb8e55506868c0d65f275d3980ea892beadfdf871dbb7673",
        "c6814143661ee47b9e5be8c2d440b6094699c8e8f3bfbe55c75dc06f20c6f20d",
        "5839e4060e99f49c09de9f5ccacbd3f86d20f544c78ad344fd713e6d38077817",
    }
    prev_hash=hashlib.sha256("\n".join(prev_text or []).encode()).hexdigest()
    check(prev_text is None or prev_text in (current,legacy,preview,released) or prev_hash in prior_versions,
          "Different gempt-hub.md found. No changes.")
    # Preflight both instruction files before touching the MCP configuration.
    check(skill.parent.resolve()==base.resolve()/"skills"/SKILL,
          "Unexpected skills directory link. No changes.")
    prior_skill=read(skill)
    skill_template=(app/"skills"/SKILL/"SKILL.md").read_bytes()
    old_lines=(prior_skill or b"").decode("utf-8-sig").splitlines()
    same_skill=old_lines==skill_template.decode("utf-8-sig").splitlines()
    shipped_skill=hashlib.sha256("\n".join(old_lines).encode()).hexdigest() in (
        "c1adb4200c8dfb64c6ed07352a3c277e770fa7839fe439c53559bd8f6ff18d23",  # through 0.6.11
        "0e1b6c8154e976844e9e9d80199d5aa748bcb2edd05118e4732616ea6ee69ff1")  # 0.6.12
    check(prior_skill is None or same_skill or shipped_skill,
          "Different gempt-deliberate skill found. No changes.")
    present=SERVICE in servers
    check(not present or servers[SERVICE]==entry,"Conflicting gempt_hub. No changes.")
    if remove:
        servers.pop(SERVICE,None)
    else:
        check(shutil.which("git") and shutil.which("codex"),"Git or Codex missing")
        check(local.is_file(),"Run the single-project setup or prepare config.toml first")
        probe(entry)
        servers[SERVICE]=entry
    if (remove and present) or (not remove and not present):
        data=(json.dumps(obj,ensure_ascii=False,allow_nan=False,indent=2)+"\n").encode()
        write(config,old,data)
    if remove and prior is not None:
        check(read(rule)==prior,"Rule changed; remove manually")
        rule.unlink()
    elif not remove and prev_text!=current:
        write(rule,prior,template)
    if remove and prior_skill is not None:
        check(read(skill)==prior_skill,"Skill changed; remove manually")
        skill.unlink()
    elif not remove and not same_skill:
        write(skill,prior_skill,skill_template)
    print("Removed gempt_hub" if remove else "Installed gempt_hub. Reload IDE and verify.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--remove",action="store_true")
    opts=parser.parse_args()
    try:
        install(Path.home()/".gemini"/"config",opts.remove)
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError) as exc:
        sys.exit(f"Hub setup stopped: {exc}")
