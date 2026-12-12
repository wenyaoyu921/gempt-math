"""GemPT multi-project MCP. Never use a process-global 'last project'."""
import argparse
import os
from pathlib import Path

from gempt import Project, STR, TOOLS, call_local, execute, load_config, require, role_settings, serve, tool
from projects import Registry
import sessions
import native


def routed_tool(original):
    schema = original["inputSchema"]
    props = dict(schema["properties"], project=STR, binding=STR)
    if original["name"]=="act":
        props["session"]={"type":"string","enum":["native","fresh","temporary","fork"],
            "description":"Opt in with native. Same-task turns then auto-resume by branch and role. "
                          "fresh starts a new thread. temporary is one turn. fork requires fork_from."}
        props["fork_from"]={"type":"string","description":"Exact authorized source thread UUID"}
    return tool(original["name"], "Use exact project ID and binding from select_project. "
                +original["description"],props,["project","binding",*schema["required"]])


class Hub:
    server_name="gempt_hub"
    tools=[
        tool("list_projects","List registered projects and staged IDs. Do not infer authorization from names.",{},[]),
        tool("register_project","Activate only a locally pre-approved staged ID. Cannot add paths or enable writes.",
             {"project":STR},["project"]),
        tool("select_project","Resolve exact ID, label, unique folder name or absolute workspace path. "
             "Check returned root. No mutable default. Pass project and binding to each call. "
             "Think independently, propose alternatives and challenge assumptions. "
             "Use act/discuss for read-only GPT feedback. Delegate code and tests via act/work. "
             "Do not run shell commands or edit files yourself. For review-only requests, use read tools only.",
             {"query":STR},["query"]),
        tool("project_status","Return path, Git branch, model settings and task counts for an exact project ID.",
             {"project":STR},["project"]),
        tool("list_sessions","GemPT native session metadata for this project and branch. "
             "Use select_project first. No transcript or model call.",
             {"project":STR,"binding":STR,"task":STR},["project","binding"]),
        *map(routed_tool,TOOLS)
    ]

    def __init__(self,cfg,registry=None,run=execute):
        self.cfg=cfg
        self.registry=registry or Registry()
        self.run=run

    def dispatch(self,name,params):
        schema=next((t["inputSchema"] for t in self.tools if t["name"]==name),None)
        require(schema and isinstance(params,dict) and
                set(schema["required"]) <= set(params) <= set(schema["properties"]),
                "Invalid parameters. Use list_projects and select_project.")
        reg=self.registry
        if name=="list_projects":
            return [reg.public(row) for row in reg.rows()]
        if name=="register_project":
            return reg.activate(params["project"])
        if name=="select_project":
            return reg.resolve(params["query"])
        args=dict(params)
        project=args.pop("project")
        meta=reg.resolve(project)
        require(project==meta["project"],"Use exact project ID")
        if name!="project_status":
            require(args.pop("binding")==meta["binding"],"Wrong or stale project binding. Select again.")
        writable=meta["access"]=="work"
        if name=="act" and not writable:
            require(args["action"] in ("discuss","math","decide","retry","cancel","recover"),
                    "Read-only registration: no work or acceptance")
        mode=args.pop("session",None)
        source=args.pop("fork_from",None)
        if mode is not None or source is not None:
            require(name=="act" and args.get("action") in ("discuss","math","work","retry") and
                    mode in ("native","fresh","temporary","fork"),"Invalid session selection")
            require((mode=="fork")==bool(source),"Use fork_from only with fork")
            if source:
                native.thread_id(source)

        def guarded_worker(root,model,role,prompt,timeout,effort,record):
            require(reg.resolve(project)==meta,"Registration or branch changed before launch")
            record["branch"] = meta["branch"]
            if mode in ("fork","fresh","native"):
                record.update(transport="app-server",session_op="pending")
            selected=sessions.choose(p,meta["branch"],record["task"],role,mode,source)
            if selected:
                return native.run(root,model,role,prompt,timeout,effort,record,*selected)
            return self.run(root,model,role,prompt,timeout,effort,record)

        p=Project(Path(meta["root"]),dict(self.cfg,allow_work=writable),guarded_worker,reg.home)
        if name=="list_sessions":
            return dict(project=project,branch=meta["branch"],
                        sessions=sessions.bindings(p,meta["branch"],args.get("task")))
        if name=="act" and args.get("action")=="accept":
            record=p.evidence(args["task"],args["version"])
            require(record.get("branch",meta["branch"])==meta["branch"],
                    "Report generated on a different branch")
        if name=="project_status":
            with p.db() as db:
                counts=dict(db.execute("""SELECT state,count(*) FROM events WHERE seq IN
                    (SELECT max(seq) FROM events GROUP BY task) GROUP BY state"""))
            models={}
            for role in ("discuss","math","work"):
                models[role],models[role+"_effort"]=role_settings(self.cfg,role)
            return dict(meta,counts=counts,models=models)
        return dict(project=project,root=meta["root"],result=call_local(p,name,args))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",required=True)
    opts=parser.parse_args()
    # Do not inherit the launching IDE's repository overrides.
    cfg = load_config(Path(opts.config).resolve())
    os.chdir(Path(__file__).resolve().parent)
    for key in ("GIT_DIR","GIT_WORK_TREE","GIT_INDEX_FILE","GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY","GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        os.environ.pop(key,None)
    serve(Hub(cfg))
