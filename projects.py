"""Machine-local GemPT registry. New paths require the local CLI or interactive approval."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys

APP = Path(__file__).resolve().parent


def require(ok, hint):
    if not ok:
        raise ValueError(hint)


def git(root, *args):
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    proc = subprocess.run(["git", "-C", str(root), *args], env=env, timeout=8,
                          stdin=subprocess.DEVNULL, capture_output=True,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    return proc.stdout.decode("utf8").rstrip("\r\n") if proc.returncode == 0 else ""


def signature(root, home):
    require(root.is_absolute() and root.is_dir(), "Use an existing absolute directory")
    require(root.parent != root and root != Path.home().resolve(), "Select an individual repository")
    for reserved in (APP, home):
        require(not root.is_relative_to(reserved) and not reserved.is_relative_to(root),
                "Keep project, program and GemPT state separate")
    marker = root / ".git"
    require(marker.exists() and not marker.is_symlink() and marker.resolve().parent == root,
            "Expected a Git root with a local .git directory or worktree file")
    top = git(root, "rev-parse", "--show-toplevel")
    require(top and Path(top).samefile(root), "Git root mismatch or untrusted repository")
    return "|".join(f"{s.st_dev}:{s.st_ino}" for s in (root.stat(), marker.stat()))


def scan(parent):
    """Read directory names and markers only. Never register a whole parent implicitly."""
    parent = parent.resolve(strict=True)
    require(parent.is_dir() and parent != parent.parent, "Choose a project folder, not a drive")
    found = []
    for path in [parent] + sorted(parent.iterdir()):
        if path.is_symlink() or not path.is_dir() or path.resolve() != path:
            continue
        if (path / ".git").exists():
            kind = "git"
        elif any((path / f).is_file() for f in ("settings.gradle","settings.gradle.kts")):
            kind = "gradle-no-git"
        else:
            continue
        found.append(dict(root=str(path),kind=kind))
    return found


class Registry:
    def __init__(self, home=None):
        self.home = Path(home or Path.home()/".gempt").resolve()
        self.home.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.file = self.home / "projects.sqlite3"
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS projects(
              id TEXT PRIMARY KEY, name TEXT NOT NULL, root TEXT NOT NULL UNIQUE,
              identity TEXT NOT NULL, writable INTEGER NOT NULL, active INTEGER NOT NULL,
              nonce TEXT NOT NULL)""")

    @contextlib.contextmanager
    def db(self):
        with contextlib.closing(sqlite3.connect(self.file)) as db:
            db.row_factory=sqlite3.Row
            with db:
                yield db

    def rows(self):
        with self.db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM projects ORDER BY id")]

    @staticmethod
    def public(row):
        return dict(project=row["id"],name=row["name"],root=row["root"],
                    access="work" if row["writable"] else "read-only",
                    active=bool(row["active"]))

    @staticmethod
    def validate_label(project,name):
        require(isinstance(project,str) and re.fullmatch("[a-z][a-z0-9_-]{0,47}",project),
                "Use a lower-case project ID")
        require(isinstance(name,str) and name.strip() and len(name)<=80 and name.isprintable(), "Invalid label")

    @staticmethod
    def check_mapping(db,project,name,root):
        for row in db.execute("SELECT * FROM projects"):
            old = Path(row["root"])
            require(row["id"] != project, "ID in use. Existing mapping was preserved.")
            require(not root.is_relative_to(old) and not old.is_relative_to(root),
                    "Duplicate or nested repository. Select separate roots.")
            require({project,name.casefold()}.isdisjoint({row["id"],row["name"].casefold()}),
                    "Ambiguous name or ID")

    def insert(self,db,project,name,root,identity,work,stage):
        row = db.execute("SELECT * FROM projects WHERE id=?",(project,)).fetchone()
        if row:
            require(Path(row["root"]) == root and row["identity"] == identity and row["name"] == name
                    and row["writable"] == int(work) and row["active"] == int(not stage),
                    "ID in use. Existing mapping was preserved.")
            return self.public(row)
        self.check_mapping(db,project,name,root)
        db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?)",
                   (project,name,str(root),identity,int(work),int(not stage),secrets.token_hex(16)))
        return self.public(db.execute("SELECT * FROM projects WHERE id=?",(project,)).fetchone())

    def add(self, project, name, root, work=False, stage=False):
        self.validate_label(project,name)
        require(root.is_absolute(), "Use an absolute project root")
        root = root.resolve(strict=True)
        identity = signature(root,self.home)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self.insert(db,project,name,root,identity,work,stage)

    def find(self, query):
        require(isinstance(query,str) and query.strip(), "Provide ID, label or absolute workspace")
        query = query.strip()
        rows = self.rows()
        exact = [r for r in rows if query.casefold() in (r["id"],r["name"].casefold())]
        if exact:
            return exact[0]
        path = Path(query)
        if path.is_absolute():
            path = path.resolve(strict=True)
            hits = [r for r in rows if path.is_relative_to(Path(r["root"]))]
            if hits:
                top = git(path if path.is_dir() else path.parent,"rev-parse","--show-toplevel")
                require(top and Path(top).samefile(hits[0]["root"]), "Nested Git root is not registered")
        else:
            hits = [r for r in rows if Path(r["root"]).name.casefold() == query.casefold()]
        require(len(hits)==1, "Unknown or ambiguous project. Use list_projects and an exact ID.")
        return hits[0]

    def checked(self, row):
        root = Path(row["root"])
        require(root.resolve(strict=True)==root and signature(root,self.home)==row["identity"],
                "Repository changed or moved. Check the registration locally.")
        return root

    def activate(self, project):
        row = self.find(project)
        require(project==row["id"], "Use the exact staged ID")
        self.checked(row)
        with self.db() as db:
            count = db.execute("UPDATE projects SET active=1 WHERE id=? AND nonce=?",
                               (project,row["nonce"])).rowcount
            require(count==1,"Registration changed")
        return self.public(dict(row,active=True))

    @staticmethod
    def _write_access(db, project, action):
        require(action in ("work","read-only"),"Unknown project access")
        db.execute("UPDATE projects SET writable=?, nonce=? WHERE id=?",
                   (int(action=="work"),secrets.token_hex(16),project))

    def rename(self, meta, name):
        self.validate_label(meta["project"],name)
        require(name==name.strip() and len(name)<=48,"Use a concise project name")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM projects WHERE id=?",(meta["project"],)).fetchone()
            require(row and self._resolved(row)==meta,"Project changed. Select again.")
            for other in db.execute("SELECT id,name FROM projects WHERE id<>?",(meta["project"],)):
                require(name.casefold() not in (other["id"],other["name"].casefold()),"Name in use")
            db.execute("UPDATE projects SET name=? WHERE id=?",(name,meta["project"]))
        return dict(meta,name=name)

    def set_access(self, project, access, binding, *, guard=None):
        """Apply a console decision to exactly the registration and branch shown."""
        require(isinstance(binding,str) and binding, "请先刷新项目")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            def current():
                row=db.execute("SELECT * FROM projects WHERE id=?", (project,)).fetchone()
                require(row, "项目已移除，请刷新")
                return self._resolved(row)
            before=current()
            require(binding==before["binding"], "项目、分支或权限已改变，请刷新后重新确认")
            if access==before["access"]:
                return before
            if guard:
                guard(before)
            self._write_access(db,project,access)
            after=current()
            require(after["branch"]==before["branch"],"分支已切换，请刷新后重新确认")
            return after

    def change(self, project, action):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM projects WHERE id=?",(project,)).fetchone()
            require(row,"Unknown ID")
            if action=="remove":
                db.execute("DELETE FROM projects WHERE id=?",(project,))
            else:
                self.checked(row)
                self._write_access(db,project,action)
        return dict(project=project,action=action)

    def resolve(self, query):
        return self._resolved(self.find(query))

    def _resolved(self, row):
        require(row["active"],"Staged only. Call register_project first.")
        root = self.checked(row)
        branch = git(root,"symbolic-ref","--short","HEAD") or git(root,"rev-parse","--verify","HEAD")
        require(branch, "Cannot identify Git branch")
        binding = hashlib.sha256((row["nonce"]+"|"+branch).encode()).hexdigest()[:20]
        return dict(self.public(row),branch=branch,binding=binding)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    subs = cli.add_subparsers(dest="action",required=True)
    subs.add_parser("list")
    subs.add_parser("scan").add_argument("parent",type=Path)
    sub = subs.add_parser("add")
    sub.add_argument("project")
    sub.add_argument("root",type=Path)
    sub.add_argument("--name")
    sub.add_argument("--work",action="store_true")
    sub.add_argument("--stage",action="store_true")
    for action in ("remove","read-only","work","status"):
        subs.add_parser(action).add_argument("project")
    a=cli.parse_args()
    try:
        reg=Registry()
        if a.action=="scan":
            data=scan(a.parent)
        elif a.action=="list":
            data=[reg.public(r) for r in reg.rows()]
        elif a.action=="add":
            data=reg.add(a.project,a.name or a.project,a.root,a.work,a.stage)
        elif a.action=="status":
            data=reg.resolve(a.project)
        else:
            data=reg.change(a.project,a.action)
        print(json.dumps(data,ensure_ascii=False,indent=2))
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
