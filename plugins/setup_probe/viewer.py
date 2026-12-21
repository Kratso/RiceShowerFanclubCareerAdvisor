"""Standalone viewer. Polls only the plugin's local snapshot."""
import json
import os
from pathlib import Path
import sqlite3
import time
import tkinter as tk
from tkinter import ttk
if __package__:
    from . import agenda
else:
    import agenda

HOME = Path(os.environ["LOCALAPPDATA"]) / "RiceSetupProbe"
MASTER = Path.home() / "AppData/LocalLow/Cygames/Umamusume/master/master.mdb"
KEYS = ["trainee", "first", "second", "preview", "deck", *range(5), "friend"]


def catalog():
    try:
        db = sqlite3.connect(MASTER.as_uri() + "?mode=ro", uri=True)
        try:
            return {(category, i): text for category, i, text in db.execute(
                'select category, "index", text from text_data where category in (4,75)')}
        finally:
            db.close()
    except sqlite3.Error:
        return {}


def describe(data, names):
    def card(i, category=4):
        if i is None:
            return "—"
        if i <= 0:
            return "Empty"
        return f"{names.get((category,i),'Unknown card')}  ·  {i}"

    def parent(p):
        if not p:
            return "Empty"
        tag = "Guest" if p["rental"] else "Owned"
        return f'{card(p["card"])}\n{tag}  ·  veteran #{p["id"]}  ·  {p["rank"]:,} pts'

    if data["status"] != "Live":
        return {key: "—" for key in KEYS}
    preview = data.get("preview")
    deck = data.get("deck")
    result = {
        "trainee": card(data.get("trainee")),
        "first": parent(data.get("first")),
        "second": parent(data.get("second")),
        "preview": f'Slot {preview["slot"]}  ·  {parent(preview["parent"])}' if preview else "—",
        "deck": f'#{deck["id"]}  ·  {deck["source"]}' if deck else "Open Support Formation",
        "friend": card(data.get("friend"),75),
    }
    ids = (deck or {}).get("cards") or []
    if deck and deck.get("cards") is not None and len(ids)<5:
        result["deck"] += f"  ·  {len(ids)}/5  ·  " + ("list order only" if ids else "empty")
    for i in range(5):
        result[i] = card(ids[i],75) if i < len(ids) else "—"
    for key in KEYS:
        if data.get(f"{key}Error"):
            result[key] = "Read failed · " + data[f"{key}Error"]
    return result


def current():
    path = HOME / "live.json"
    try:
        if time.time() - path.stat().st_mtime > 3:
            return {"status": "No recent signal · check game and plugin"}
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "Waiting for plugin · launch game after installation"}


def main():
    HOME.mkdir(parents=True, exist_ok=True)
    names = catalog()
    root = tk.Tk()
    root.title("Rice  /  Career setup diagnostic")
    root.configure(bg="#101620")
    root.minsize(540, 550)
    root.geometry("590x660")
    root.columnconfigure(1, weight=1)
    def label(text, color, size=10, bold=False):
        return tk.Label(root,text=text,fg=color,bg="#101620",anchor="w",justify="left",
                        font=("Segoe UI",size,"bold" if bold else "normal"))
    label("Career setup", "#f7faff", 17, True).grid(row=0,column=0,columnspan=2,sticky="w",padx=16,pady=(12,0))
    pin = tk.BooleanVar(value=True)
    root.attributes("-topmost", True)
    tk.Checkbutton(root,text="Stay on top",variable=pin,command=lambda:root.attributes("-topmost",pin.get()),
                   bg="#101620",fg="#b2c5e0",selectcolor="#26364a").grid(row=0,column=1,sticky="e",padx=16)
    status = label("", "#67dfb2", 10, True)
    status.grid(row=1,column=0,columnspan=2,sticky="ew",padx=16,pady=(4,9))
    rows = {}
    labels = ["Trainee", "Legacy 1", "Legacy 2", "Preview only", "Support deck",
              *[f"Support {i}" for i in range(1,6)], "Friend"]
    captions = {}
    for row,(key,name) in enumerate(zip(KEYS,labels),2):
        root.rowconfigure(row,weight=1)
        color = "#7ecfff" if key=="first" else "#ff95bc" if key=="second" else "#acbcd3"
        captions[key] = label(name,color,10,True)
        captions[key].grid(row=row,column=0,padx=(16,12),sticky="w")
        rows[key] = label("—","#f1f5ff")
        rows[key].grid(row=row,column=1,sticky="ew",padx=(0,10))
    label("Local only   ·   Close this window to pause sampling", "#91a5bd",9).grid(
        row=14,columnspan=2,padx=16,pady=10,sticky="w")

    panel = tk.Frame(root,bg="#101620")
    panel.columnconfigure(0,weight=1)
    panel.rowconfigure(1,weight=1)
    summary = tk.Label(panel,fg="#67dfb2",bg="#101620",anchor="w",justify="left",
                       font=("Segoe UI",10,"bold"),wraplength=490)
    summary.grid(row=0,columnspan=2,sticky="ew",pady=6)
    table = ttk.Treeview(panel,columns=("race","p1","p2","plan"),show="headings",height=9)
    for col,name,w in zip(table["columns"],["G1 race","P1 won","P2 won","Agenda"],[260,75,75,85]):
        table.heading(col,text=name)
        table.column(col,width=w,anchor="w" if col=="race" else "center",stretch=col=="race")
    bar = ttk.Scrollbar(panel,orient="vertical",command=table.yview)
    table.configure(yscrollcommand=bar.set)
    table.tag_configure("missing",background="#ffeed2",foreground="#703908")
    table.tag_configure("both",background="#d9f5ee",foreground="#11563c")
    table.grid(row=1,column=0,sticky="nsew")
    bar.grid(row=1,column=1,sticky="ns")
    programs = {}
    pools = None
    previous = None

    def show_agenda(data):
        nonlocal pools,previous,programs
        if data.get("step")!="Support deck":
            pools = None
        if not data.get("agenda"):
            panel.grid_remove()
            previous = None
            if data.get("agendaError"):
                status.configure(text="Agenda unavailable · "+data["agendaError"])
            return
        key = (data.get("first"),data.get("second"),data["agenda"])
        if previous==key:
            return
        if not programs:
            programs=agenda.schedule(MASTER)
        if pools is None:
            pools=agenda.roster()
        text,entries = agenda.overlap(data,programs,pools)
        summary.configure(text=text+"\nMissing G1s won by both parents appear first.")
        table.delete(*table.get_children())
        for title,left,right,planned in entries:
            tag="missing" if not planned else "both" if left and right else "other"
            table.insert("", "end",values=(title,"Yes" if left else "—","Yes" if right else "—",
                         "Planned" if planned else "Missing"),tags=(tag,))
        panel.grid(row=6,column=0,columnspan=2,rowspan=8,sticky="nsew",padx=14,pady=3)
        panel.tkraise()
        previous=key

    def refresh():
        try:
            (HOME / "viewer.active").touch()
            data = current()
            values = describe(data,names)
            cards = (data.get("deck") or {}).get("cards") or []
            for i in range(5):
                caption = f"Support {i+1}"
                if 0 < len(cards) < 5:
                    caption = f"Listed {i+1}" if i < len(cards) else ""
                captions[i].configure(text=caption)
            status.configure(text=data.get("step", data["status"])+"   ·   "+time.strftime("%H:%M:%S"))
            for key,widget in rows.items():
                widget.configure(text=values[key],wraplength=max(320,root.winfo_width()-154))
            show_agenda(data)
        except (OSError, KeyError, TypeError, ValueError, sqlite3.Error):
            panel.grid_remove()
            status.configure(text="Unable to read snapshot")
            for widget in rows.values():
                widget.configure(text="—")
        root.after(300,refresh)
    refresh()
    root.mainloop()


if __name__ == "__main__":
    main()
