"""Small Codex app-server stdio client. One subprocess per turn, explicit saved IDs."""
import json
import contextlib
import re
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
import uuid

import evidence
import development
import sandbox_check


def require(ok, message):
    if not ok:
        raise ValueError(message)


def thread_id(value):
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise ValueError("Expected an exact Codex thread UUID") from None


def same_root(value, root):
    return bool(value and Path(value).is_absolute() and Path(value).resolve()==root)


def check_thread(thread, root, expected=None):
    ident=thread_id(thread.get("id"))
    require(not expected or expected==ident, "Codex returned a different thread")
    require(same_root(thread.get("cwd"),root), "Codex thread belongs to a different workspace")
    require(thread.get("ephemeral") is False, "Codex thread is not persistent")
    require(thread.get("modelProvider")=="openai", "Different model provider")
    return ident


class Client:
    def __init__(self,root,timeout,blocked=(),*,mxc=False,grant=None):
        self.grant=grant
        self.mxc=mxc
        self.root=root
        self.blocked=blocked
        self.seq=0
        self.events=queue.Queue(maxsize=128)
        self.stop=threading.Event()
        self.deadline=time.monotonic()+timeout

    def __enter__(self):
        exe=shutil.which("codex")
        require(exe,"Missing Codex executable")
        require(not self.mxc or sandbox_check.WINDOWS,"MXC requires Windows")
        overrides=["-c",'windows.sandbox="mxc"'] if self.mxc else []
        for name in self.blocked:
            require(re.fullmatch("[A-Za-z0-9_-]+",name), "Unsupported MCP server name in Codex config")
            overrides.extend(["-c",f"mcp_servers.{name}.enabled=false"])
        self.proc=subprocess.Popen([exe,"app-server","--stdio",*overrides,
            "-c",'approval_policy="never"',"-c",'sandbox_mode="read-only"',
            "-c","features.multi_agent=false","-c","features.apps=false"],
            cwd=self.root,env=development.environment(self.grant),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        self.reader=threading.Thread(target=self._read,daemon=True)
        self.reader.start()
        # A blocked stdin write must also respect the turn deadline.
        self.timer=threading.Timer(max(0,self.deadline-time.monotonic()),self._expire)
        self.timer.daemon=True
        self.timer.start()
        try:
            self.request("initialize",dict(clientInfo=dict(name="gempt",version="0.7.3"),capabilities={}))
            self.send(dict(method="initialized",params={}))
            return self
        except BaseException:
            self.__exit__(None,None,None)
            raise

    def _expire(self):
        if self.proc.poll() is None:
            self.proc.kill()

    def __exit__(self,*args):
        self.timer.cancel()
        self.stop.set()
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._expire()
            self.proc.wait(timeout=4)
        self.reader.join(2)
        if not self.reader.is_alive():
            self.proc.stdout.close()

    def _read(self):
        while not self.stop.is_set():
            line=self.proc.stdout.readline(16*1024*1024+1)
            while not self.stop.is_set():
                try:
                    self.events.put(line,timeout=.15)
                    break
                except queue.Full:
                    pass
            if not line:
                break

    def send(self,msg):
        self.proc.stdin.write(json.dumps(msg,ensure_ascii=False).encode("utf8")+b"\n")
        self.proc.stdin.flush()

    def recv(self):
        try:
            line=self.events.get(timeout=max(0,self.deadline-time.monotonic()))
        except queue.Empty:
            raise TimeoutError("Codex app-server timed out") from None
        if not line and time.monotonic() >= self.deadline:
            raise TimeoutError("Codex app-server timed out")
        require(line and line.endswith(b"\n"),"Codex app-server closed or sent an oversized frame")
        obj=json.loads(line)
        require(isinstance(obj,dict),"Invalid app-server event")
        if "id" in obj and "method" in obj:
            self.send(dict(id=obj["id"],error=dict(code=-32601,message="No approvals or client tools")))
            raise ValueError("Unexpected server request. No permission granted.")
        return obj

    def request(self,method,params):
        self.seq+=1
        self.send(dict(method=method,id=self.seq,params=params))
        while True:
            obj=self.recv()
            if obj.get("id")==self.seq:
                if "error" in obj:
                    msg=obj["error"].get("message","failed")
                    raise ValueError(method+": "+evidence.redact(msg,300))
                return obj["result"]

    def enabled_servers(self):
        cfg=self.request("config/read",{"cwd":str(self.root)})["config"]
        return [k for k,v in (cfg.get("mcp_servers") or {}).items() if v.get("enabled",True)]

    def inspect(self,ident):
        ident=thread_id(ident)
        thread=self.request("thread/read",dict(threadId=ident,includeTurns=False))["thread"]
        check_thread(thread,self.root,ident)
        require(thread.get("status",{}).get("type")!="active","Selected Codex thread is busy")
        return thread

    def candidates(self):
        result=[]
        cursor=None
        for _ in range(5):
            page=self.request("thread/list",dict(cwd=str(self.root),currentAccountOnly=True,
                archived=False,limit=50,cursor=cursor))
            for thread in page["data"]:
                try:
                    ident=check_thread(thread,self.root)
                except ValueError:
                    continue
                result.append(dict(thread=ident,updated=thread.get("updatedAt"),model=thread.get("model")))
            cursor=page.get("nextCursor")
            if not cursor:
                break
        return result

    def open(self,mode,source,model,role):
        sandbox="workspace-write" if role=="work" else "read-only"
        common=dict(cwd=str(self.root),model=model,modelProvider="openai",
                    sandbox=sandbox,approvalPolicy="never")
        require(mode in ("start","resume","fork"),"Invalid thread operation")
        if mode!="start":
            self.inspect(source)
            common.update(threadId=source,excludeTurns=True)
        if mode!="resume":
            common["ephemeral"]=False
        reply=self.request("thread/"+mode,common)
        ident=check_thread(reply["thread"],self.root,source if mode=="resume" else None)
        if mode=="fork":
            require(ident!=source and reply["thread"].get("forkedFromId") in (None,source),
                    "Codex did not produce an independent fork")
        require(same_root(reply.get("cwd"),self.root) and reply.get("model")==model
                and reply.get("modelProvider")=="openai","Unexpected Codex cwd, model or provider")
        policy=reply.get("sandbox",{})
        expected="workspaceWrite" if role=="work" else "readOnly"
        require(reply.get("approvalPolicy")=="never" and policy.get("type")==expected
                and policy.get("networkAccess",False) is False and
                all(same_root(p,self.root) for p in policy.get("writableRoots",[])),
                "Codex returned unexpected permissions. No prompt sent.")
        return ident

    def turn(self,ident,model,role,effort,prompt,record):
        policy=sandbox_check.policy(role,self.grant)
        params=dict(threadId=ident,cwd=str(self.root),model=model,approvalPolicy="never",
                    sandboxPolicy=policy,input=[dict(type="text",text=prompt,text_elements=[])])
        if effort:
            params["effort"]=effort
        # Buffer early notifications until turn/start supplies the matching turn ID.
        self.seq+=1
        self.send(dict(method="turn/start",id=self.seq,params=params))
        early=[]
        while True:
            msg=self.recv()
            if msg.get("id")==self.seq:
                require("result" in msg,"Codex rejected turn/start. Check model and effort.")
                turn=msg["result"]["turn"]["id"]
                require(turn,"Missing turn ID")
                record["turn_id"]=turn
                break
            if msg.get("method") in ("item/started","item/completed","turn/completed","thread/tokenUsage/updated"):
                require(len(early)<128,"Too many early notifications")
                early.append(msg)
        final=""
        lines=[]
        baseline=None
        try:
            while True:
                msg=early.pop(0) if early else self.recv()
                data=msg.get("params") or {}
                if data.get("threadId")!=ident:
                    continue
                method=msg.get("method")
                if method=="thread/tokenUsage/updated" and data.get("turnId")==turn:
                    usage=data.get("tokenUsage") or {}
                    total=evidence.token_counts(usage.get("total"))
                    last=evidence.token_counts(usage.get("last"))
                    if total and last:
                        # Native totals cover the thread. Subtract the pre-turn baseline once.
                        if baseline is None and all(total[k]>=last[k] for k in total):
                            baseline={k:total[k]-last[k] for k in total}
                        if baseline is not None and all(total[k]>=baseline[k] for k in total):
                            delta={k:total[k]-baseline[k] for k in total}
                            if delta["input"]>=delta["cached"]:
                                record.update(usage=delta,usage_source="native-delta")
                    continue
                if method=="turn/completed" and data["turn"]["id"]==turn:
                    end=data["turn"]
                    if (end.get("error") or {}).get("codexErrorInfo")=="contextWindowExceeded":
                        record["context_limit"]=True
                    require(end.get("status")=="completed", "Codex turn did not complete: "+
                            evidence.redact((end.get("error") or {}).get("message"),300))
                    lines.append(b'{"type":"turn.completed"}')
                    require(final.strip(),"Empty native final answer. Check the thread and turn IDs.")
                    return final.strip()
                if (method in ("item/started","item/completed") and data.get("turnId")==turn
                        and hasattr(record,"observe")):
                    record.observe(method,data.get("item") or {})
                if method!="item/completed" or data.get("turnId")!=turn:
                    continue
                item=data["item"]
                kind=item["type"]
                if kind=="agentMessage" and item.get("phase") in (None,"final_answer"):
                    final=item["text"]
                elif kind in ("commandExecution","fileChange"):
                    event=dict(type="command_execution" if kind=="commandExecution" else "file_change",
                        status=item.get("status"),command=item.get("command"),exit_code=item.get("exitCode"),
                        aggregated_output=item.get("aggregatedOutput"))
                    lines.append(json.dumps(dict(type="item.completed",item=event)).encode())
                    lines=lines[-128:]
        finally:
            ok=bool(lines and lines[-1]==b'{"type":"turn.completed"}')
            evidence.collect(record,b"\n".join(lines),b"",0 if ok else 1)


@contextlib.contextmanager
def isolated(root,timeout,*,mxc=False,grant=None):
    deadline=time.monotonic()+timeout
    with Client(root,timeout,mxc=mxc,grant=grant) as client:
        enabled=client.enabled_servers()
        if not enabled:
            yield client
            return
    # Codex merges configuration maps. Disable each configured MCP server by name.
    with Client(root,deadline-time.monotonic(),enabled,mxc=mxc,grant=grant) as client:
        require(not client.enabled_servers(),"Nested Codex MCP servers remain enabled. No turn sent.")
        yield client


def run(root,model,role,prompt,timeout,effort,record,mode,source,*,pin=None,title=None,rename=False):
    record.update(transport="app-server",session_op=mode,effort=effort,approval="never",
                  sandbox="workspace-write" if role=="work" else "read-only")
    if mode=="resume":
        record["requested_thread"]=source
    mxc=record.get("windows_sandbox")=="mxc"
    grant=getattr(record,"grant",None) if role=="work" else None
    with isolated(root,timeout,mxc=mxc,grant=grant) as client:
        if pin and mode=="start":
            pin("","starting")
        ident=client.open(mode,source,model,role)
        record["thread_id"]=ident
        if pin:
            pin(source if mode=="resume" else "starting",ident)
            if mode=="start" or rename:
                try:
                    client.request("thread/name/set",dict(threadId=ident,name=title))
                    record["title_set"]=True
                except ValueError as error:
                    if not str(error).startswith("thread/name/set:"):
                        raise
                    record["title_unavailable"]=True
        if mode=="fork":
            record["forked_from"]=source
        # Only opt-in read sessions need a probe. Avoid triggering setup for
        # ordinary math turns that may never require a shell.
        if role=="work" or mxc:
            sandbox_check.guard(client,record,read=role!="work")
        answer=client.turn(ident,model,role,effort,prompt,record)
    record["server_exit"]=client.proc.returncode
    if client.proc.returncode:
        record["exit_code"]=client.proc.returncode
        raise ValueError("Codex server did not exit cleanly. Inspect the workspace.")
    return answer
