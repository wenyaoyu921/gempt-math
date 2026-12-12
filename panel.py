"""Read-only local desktop viewer. No HTTP listener."""
import argparse
import tkinter as tk
from tkinter import ttk
from gempt import Project

def main():
    parser = argparse.ArgumentParser()
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--root")
    target.add_argument("--project")
    args = parser.parse_args()
    root = args.root
    if args.project:
        from projects import Registry
        root = Registry().resolve(args.project)["root"]
    p = Project(root, {})
    win = tk.Tk()
    win.title("GemPT   /   " + p.root.name)
    win.geometry("920x600")
    win.configure(bg="#102331")
    tk.Label(win,text="GemPT    /    " + p.root.name,fg="#8ce5d2",bg="#102331",
             font=("Segoe UI",16,"bold"),anchor="w",padx=20,pady=16).pack(fill="x")
    left = ttk.Treeview(win,columns=("state",),height=20,selectmode="browse")
    left.heading("#0",text="任务")
    left.heading("state",text="状态")
    left.column("#0",width=165)
    left.column("state",width=100)
    left.pack(side="left",fill="y")
    box=tk.Text(win,bg="#172f40",fg="#e3eff5",wrap="word",padx=18,pady=12,
                relief="flat",font=("Segoe UI",11),state="disabled")
    box.pack(fill="both",expand=True)
    box.tag_config("title",foreground="#89e5cd")
    previous = None
    def refresh():
        nonlocal previous
        rows = p.history()
        ids = [r["task"] for r in rows]
        for key in left.get_children():
            if key not in ids:
                left.delete(key)
        for i,row in enumerate(rows):
            key=row["task"]
            if not left.exists(key):
                left.insert("",i,iid=key,text=key)
            left.move(key,"",i)
            left.item(key,values=(row["state"],))
        if ids and not left.selection():
            left.selection_set(ids[0])
        events = p.history(left.selection()[0]) if left.selection() else []
        if previous != events:
            previous = events
            box.configure(state="normal")
            box.delete("1.0","end")
            if not events:
                box.insert("end","等待 Gemini 派发首个任务…")
            for e in reversed(events):
                box.insert("end",f"#{e['seq']}  {e['at']} UTC   /   {e['action']}   {e['model'] or ''}\n","title")
                box.insert("end",e["note"]+"\n\n")
            box.configure(state="disabled")
        win.after(1000,refresh)
    refresh()
    win.mainloop()

if __name__=="__main__":
    main()
