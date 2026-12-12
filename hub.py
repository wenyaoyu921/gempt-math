"""GemPT multi-project MCP. Never use a process-global 'last project'."""
import argparse
import os
from pathlib import Path

from gempt import Project, STR, TOOLS, call_local, execute, load_config, require, serve, tool
from projects import Registry


def routed_tool(original):
    schema = original["inputSchema"]
    props = dict(schema["properties"], project=STR, binding=STR)
    return tool(original["name"], "Use exact project ID and binding from select_project. "
                +original["description"],props,["project","binding",*schema["required"]])


class Hub:
    server_name="gempt_hub"
    tools=[
        tool("list_projects","List registered projects and staged IDs. Do not infer authorization from names.",{},[]),
        tool("register_project","Activate only a locally pre-approved staged ID. Cannot add paths or enable writes.",
             {"project":STR},["project"]),
        tool("select_project","Resolve exact ID, label, unique folder name or absolute workspace path. "
             "Check returned root. No mutable default. Pass project and binding to each call.",
             {"query":STR},["query"]),
        tool("project_status","Return path, Git branch, model settings and task counts for an exact project ID.",
             {"project":STR},["project"]),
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
            require(args["action"] in ("math","decide","retry","cancel","recover"),
                    "Read-only registration: no work or acceptance")
        def guarded_worker(root,model,role,prompt,timeout,effort,record):
            require(reg.resolve(project)==meta,"Registration or branch changed before launch")
            record["branch"] = meta["branch"]
            return self.run(root,model,role,prompt,timeout,effort,record)

        p=Project(Path(meta["root"]),dict(self.cfg,allow_work=writable),guarded_worker,reg.home)
        if name=="act" and args.get("action")=="accept":
            record=p.evidence(args["task"],args["version"])
            require(record.get("branch",meta["branch"])==meta["branch"],
                    "Report generated on a different branch")
        if name=="project_status":
            with p.db() as db:
                counts=dict(db.execute("""SELECT state,count(*) FROM events WHERE seq IN
                    (SELECT max(seq) FROM events GROUP BY task) GROUP BY state"""))
            return dict(meta,counts=counts,models={k:self.cfg.get(k) for k in
                        ("math","work","math_effort","work_effort")})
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
