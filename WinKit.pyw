# -*- coding: utf-8 -*-
"""WinKit 0.3.0 - EyeBreak + TimeTrace, one Windows dashboard."""
import ctypes as C
from ctypes import wintypes as W
import datetime as dt
import importlib.machinery
import importlib.util
import math
import os
from pathlib import Path
import sqlite3
import time
import tkinter as tk
from tkinter import ttk, messagebox
import traceback

VERSION = "0.3.0"
ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".winkit"
WIN = os.name == "nt"
BG, PANEL, FG, MUTED, ACCENT = "#11151d", "#1b2230", "#e4e9f0", "#99a6b9", "#91b6a5"

def load_eye():
    loader = importlib.machinery.SourceFileLoader("winkit_eye", str(ROOT/"EyeBreak"/"EyeBreak.pyw"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod

def format_time(seconds):
    seconds = int(seconds)
    return f"{seconds//3600:02d}:{seconds//60%60:02d}:{seconds%60:02d}"

def foreground():
    if not WIN:
        return None
    u = C.WinDLL("user32", use_last_error=True)
    k = C.WinDLL("kernel32", use_last_error=True)
    class LASTINPUT(C.Structure):
        _fields_ = [("cbSize", W.UINT), ("dwTime", W.DWORD)]
    li = LASTINPUT(C.sizeof(LASTINPUT),0)
    u.GetLastInputInfo.argtypes = [C.POINTER(LASTINPUT)]
    k.GetTickCount.restype = W.DWORD
    if not u.GetLastInputInfo(C.byref(li)) or (k.GetTickCount()-li.dwTime)&0xffffffff > 180000:
        return None
    u.GetForegroundWindow.restype = W.HWND
    u.GetWindowThreadProcessId.argtypes = [W.HWND,C.POINTER(W.DWORD)]
    pid = W.DWORD()
    u.GetWindowThreadProcessId(u.GetForegroundWindow(), C.byref(pid))
    k.OpenProcess.argtypes = [W.DWORD,W.BOOL,W.DWORD]
    k.OpenProcess.restype = W.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD)]
    k.CloseHandle.argtypes = [W.HANDLE]
    h = k.OpenProcess(0x1000,False,pid.value)
    if not h:
        return None
    try:
        buf = C.create_unicode_buffer(32768)
        n = W.DWORD(len(buf))
        if k.QueryFullProcessImageNameW(h,0,buf,C.byref(n)):
            return Path(buf.value).name
    finally:
        k.CloseHandle(h)
    return None

class App:
    def __init__(self, root, eye_module):
        self.root = root
        self.closing = False
        self.trace = True
        self.trace_segment = None
        self.trace_previous = None
        self.trace_flush = self.trace_refresh = time.monotonic()
        DATA.mkdir(exist_ok=True)
        self.db = sqlite3.connect(DATA/"time.sqlite")
        self.db.execute("CREATE TABLE IF NOT EXISTS usage(day TEXT, app TEXT, seconds REAL, PRIMARY KEY(day,app))")
        self.db.execute("CREATE TABLE IF NOT EXISTS usage_segments(id INTEGER PRIMARY KEY, day TEXT NOT NULL, app TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL, seconds REAL NOT NULL)")
        self.db.execute("CREATE INDEX IF NOT EXISTS usage_segments_day ON usage_segments(day,start)")
        self.db.commit()
        root.title("WinKit "+VERSION)
        root.geometry(f"{min(1240,root.winfo_screenwidth()-40)}x{min(790,root.winfo_screenheight()-90)}")
        root.minsize(960,620)
        root.configure(bg=BG)
        style=ttk.Style(root); style.theme_use("clam")
        style.configure(".",background=BG,foreground=FG,fieldbackground=PANEL,font=("Microsoft YaHei UI",9))
        style.configure("TButton",background=PANEL,padding=(8,4))
        style.map("TButton",background=[("active","#354559")])
        style.configure("Treeview",background=PANEL,fieldbackground=PANEL,foreground=FG,rowheight=25)
        style.configure("Treeview.Heading",background="#293345",foreground=FG)
        style.map("Treeview",background=[("selected","#364d58")])
        style.configure("TCombobox",fieldbackground=PANEL,foreground=FG)
        style.map("TCombobox",fieldbackground=[("readonly",PANEL)],foreground=[("readonly",FG)])
        header=ttk.Frame(root,padding=(14,8)); header.pack(fill="x")
        ttk.Label(header,text="WinKit",font=("Segoe UI",20,"bold")).pack(side="left")
        ttk.Label(header,text="  "+VERSION,foreground=MUTED).pack(side="left")
        self.button(header,"退出",self.close).pack(side="right")
        self.button(header,"隐藏到托盘",self.hide).pack(side="right",padx=8)
        body=ttk.Frame(root,padding=(8,0,8,8)); body.pack(fill="both",expand=True)
        body.columnconfigure(0,minsize=465)
        body.columnconfigure(1,weight=1,minsize=460)
        body.rowconfigure(0,weight=1)
        eye_panel=tk.Frame(body,bg=BG); eye_panel.grid(row=0,column=0,sticky="nsew")
        time_panel=ttk.Frame(body,padding=(12,4)); time_panel.grid(row=0,column=1,sticky="nsew")
        self.timeline(time_panel)
        self.eye_module=eye_module
        self.eye=eye_module.App(root,eye_panel,self.close)
        root.protocol("WM_DELETE_WINDOW",self.hide)
        root.after(1000,self.tick)

    def button(self,parent,text,command):
        return ttk.Button(parent,text=text,command=command)

    def hide(self):
        self.eye.hide_settings()

    @staticmethod
    def period_bounds(day,mode):
        if mode=="日": return day,day+dt.timedelta(days=1)
        if mode=="周":
            start=day-dt.timedelta(days=day.weekday())
            return start,start+dt.timedelta(days=7)
        start=day.replace(day=1)
        return start,(start.replace(day=28)+dt.timedelta(days=4)).replace(day=1)

    def timeline(self,p):
        ttk.Label(p,text="TimeTrace",font=("Segoe UI",19,"bold")).pack(anchor="w")
        self.trace_state=tk.StringVar(value="记录中 · 空闲 3 分钟后不计")
        ttk.Label(p,textvariable=self.trace_state,foreground=MUTED).pack(anchor="w",pady=(0,5))
        controls=ttk.Frame(p); controls.pack(fill="x")
        self.trace_btn=self.button(controls,"暂停统计",self.toggle_trace); self.trace_btn.pack(side="right")
        self.trace_mode=tk.StringVar(value="日")
        for mode in ("日","周","月"):
            ttk.Radiobutton(controls,text=mode,value=mode,variable=self.trace_mode,command=self.trace_view).pack(side="left",padx=3)
        dates=ttk.Frame(p); dates.pack(fill="x",pady=(6,3))
        self.trace_date=tk.StringVar(value=dt.date.today().isoformat())
        self.button(dates,"‹",lambda:self.trace_move(-1)).pack(side="left")
        entry=ttk.Entry(dates,textvariable=self.trace_date,width=12); entry.pack(side="left",padx=4)
        entry.bind("<Return>",lambda _:self.trace_view())
        self.button(dates,"›",lambda:self.trace_move(1)).pack(side="left")
        self.button(dates,"今天",self.trace_today).pack(side="left",padx=6)
        self.trace_summary=tk.StringVar()
        ttk.Label(p,textvariable=self.trace_summary,font=("Microsoft YaHei UI",13,"bold"),wraplength=470).pack(anchor="w",pady=4)
        self.trace_chart=tk.Canvas(p,bg=PANEL,highlightthickness=0,height=125)
        self.trace_chart.pack(fill="x",pady=(0,5))
        self.trace_bars=[]; self.trace_chart.bind("<Configure>",lambda _:self.draw_trace_chart())
        ttk.Label(p,text="应用排行",font=("Microsoft YaHei UI",10,"bold")).pack(anchor="w",pady=(2,2))
        self.trace_apps=self.trace_table(p,("app","current","share","prev"),("应用","时长","占比","上期"),(175,95,70,90),6)
        ttk.Label(p,text="使用时间轴 · 最近 300 段",font=("Microsoft YaHei UI",10,"bold")).pack(anchor="w",pady=(7,2))
        self.trace_times=self.trace_table(p,("start","end","app","duration"),("开始","结束","应用","时长"),(115,115,135,75),5)
        self.trace_note=tk.StringVar()
        ttk.Label(p,textvariable=self.trace_note,foreground=MUTED,wraplength=470).pack(anchor="w",pady=4)
        self.trace_view()

    def trace_table(self,p,cols,labels,widths,height):
        box=ttk.Frame(p); box.pack(fill="both",expand=True)
        tree=ttk.Treeview(box,columns=cols,show="headings",height=height)
        scrollbar=ttk.Scrollbar(box,orient="vertical",command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        for key,label,width in zip(cols,labels,widths):
            tree.heading(key,text=label); tree.column(key,width=width,minwidth=55,stretch=True)
        tree.pack(side="left",fill="both",expand=True); scrollbar.pack(side="right",fill="y")
        return tree

    def trace_today(self):
        self.trace_date.set(dt.date.today().isoformat()); self.trace_view()

    def trace_move(self,step):
        try: day=dt.date.fromisoformat(self.trace_date.get())
        except ValueError: day=dt.date.today()
        a,b=self.period_bounds(day,self.trace_mode.get())
        target=a-dt.timedelta(days=1) if step<0 else b
        self.trace_date.set(target.isoformat()); self.trace_view()

    def toggle_trace(self):
        self.trace=not self.trace
        self.trace_previous=None; self.trace_segment=None
        self.trace_btn.configure(text="暂停统计" if self.trace else "继续统计")
        self.trace_state.set("记录中 · 空闲 3 分钟后不计" if self.trace else "已暂停 · 不记录")
        self.db.commit(); self.trace_view()

    def trace_sample(self,name,mono,wall):
        # Attribute a bounded interval to the PREVIOUS observed foreground app.
        # Never bridge unknown, idle/locked, sleep, clock jump or restart gaps.
        prev=self.trace_previous
        self.trace_previous=(name,mono,wall)
        if not name or not prev or not prev[0]:
            self.trace_segment=None; return
        delta=mono-prev[1]; wall_delta=wall-prev[2]
        if not (0<delta<=2.5 and 0<wall_delta<=2.5 and abs(wall_delta-delta)<0.5):
            self.trace_segment=None; return
        self.trace_record(prev[0],wall_delta,end=wall)

    def trace_record(self,name,delta,end=None):
        if not name:
            self.trace_segment=None; return
        end=time.time() if end is None else end
        start=end-delta
        while start<end:
            day=dt.datetime.fromtimestamp(start).date()
            midnight=dt.datetime.combine(day+dt.timedelta(days=1),dt.time()).timestamp()
            stop=min(end,midnight)
            if stop<=start: self.trace_segment=None; break
            seconds=stop-start; key=day.isoformat()
            self.db.execute("INSERT INTO usage VALUES(?,?,?) ON CONFLICT(day,app) DO UPDATE SET seconds=seconds+excluded.seconds",(key,name,seconds))
            prev=self.trace_segment
            if prev and prev[1:3]==(key,name) and abs(prev[3]-start)<0.5 and stop>=prev[3]:
                self.db.execute("UPDATE usage_segments SET end=?,seconds=seconds+? WHERE id=?",(stop,seconds,prev[0]))
                ident=prev[0]
            else:
                ident=self.db.execute("INSERT INTO usage_segments(day,app,start,end,seconds) VALUES(?,?,?,?,?)",(key,name,start,stop,seconds)).lastrowid
            self.trace_segment=(ident,key,name,stop)
            start=stop

    def draw_trace_chart(self):
        cv=self.trace_chart; cv.delete("all")
        bars=self.trace_bars; w=max(1,cv.winfo_width()); h=max(1,cv.winfo_height())
        if not bars or w<80 or h<70: return
        peak=max(1,max(max(v,p or 0) for _,v,p in bars)); plot_h=max(1,h-58); dx=(w-34)/len(bars)
        cv.create_text(12,10,anchor="nw",fill=ACCENT,text="■ 本期")
        cv.create_text(92,10,anchor="nw",fill="#8094b0",text="■ 上期全量")
        cv.create_text(w-12,10,anchor="ne",fill=MUTED,text="最高 "+format_time(peak))
        cv.create_line(16,h-28,w-12,h-28,fill=MUTED)
        for i,(label,value,previous) in enumerate(bars):
            x=18+i*dx; base=h-29
            for j,(v,color) in enumerate(((value,ACCENT),(previous,"#8094b0"))):
                if v is None or v<=0: continue
                y=base-plot_h*v/peak; left=x+1+j*(dx/2)
                cv.create_rectangle(left,y,left+max(1,dx/2-2),base,fill=color,outline="")
            if len(bars)<=10 or i%max(1,math.ceil(len(bars)/10))==0:
                cv.create_text(x+dx/2,h-15,fill=FG,text=label,font=("Segoe UI",8))
        if not any(v or p for _,v,p in bars):
            cv.create_text(w/2,h/2,fill=MUTED,text="无时间片记录")

    def trace_hours(self,day):
        hours=[0.0]*24
        for s,e,duration in self.db.execute("SELECT start,end,seconds FROM usage_segments WHERE day=?", (day.isoformat(),)):
            if e<=s: continue
            while s<e:
                local=dt.datetime.fromtimestamp(s)
                # Use epoch progress to remain monotonic through clock changes.
                stop=min(e,s+(3600-local.minute*60-local.second-local.microsecond/1000000))
                if stop<=s: break
                hours[local.hour]+=min(duration,stop-s); duration=max(0,duration-(stop-s)); s=stop
        return hours

    def trace_view(self):
        try: day=dt.date.fromisoformat(self.trace_date.get())
        except ValueError:
            self.trace_summary.set("日期格式：YYYY-MM-DD"); return
        mode=self.trace_mode.get(); a,b=self.period_bounds(day,mode)
        pa,pb=self.period_bounds(a-dt.timedelta(days=1),mode)
        bounds=(a.isoformat(),b.isoformat()); previous=(pa.isoformat(),pb.isoformat())
        sql="SELECT app,SUM(seconds) FROM usage WHERE day>=? AND day<? GROUP BY app"
        current=dict(self.db.execute(sql,bounds)); past=dict(self.db.execute(sql,previous))
        total=sum(current.values()); prior=sum(past.values())
        today=dt.date.today()
        past_text=format_time(prior) if past else "无记录"
        comparison=f" · 环比 {(total-prior)/prior:+.1%}" if current and past and prior>0 and b<=today else ""
        self.trace_summary.set(f"{a} ~ {b-dt.timedelta(days=1)}\n本期 {format_time(total) if current else '无记录'}   上期 {past_text}{comparison}")
        rows=[(app,format_time(sec),f"{sec/total:.1%}" if total else "—",format_time(past[app]) if app in past else "—") for app,sec in sorted(current.items(),key=lambda x:(-x[1],x[0]))]
        self.replace_rows(self.trace_apps,rows)
        segments=self.db.execute("SELECT start,end,app,seconds FROM usage_segments WHERE day>=? AND day<? ORDER BY start DESC LIMIT 300",bounds).fetchall()
        rows=[(dt.datetime.fromtimestamp(s).strftime("%m-%d %H:%M:%S"),dt.datetime.fromtimestamp(e).strftime("%m-%d %H:%M:%S"),app,format_time(sec)) for s,e,app,sec in segments]
        self.replace_rows(self.trace_times,rows)
        if mode=="日":
            hours=self.trace_hours(a); prior_hours=self.trace_hours(pa)
            self.trace_bars=[(str(h),v,prior_hours[h]) for h,v in enumerate(hours)]
        else:
            daily=dict(self.db.execute("SELECT day,SUM(seconds) FROM usage WHERE day>=? AND day<? GROUP BY day",bounds))
            prior_days=dict(self.db.execute("SELECT day,SUM(seconds) FROM usage WHERE day>=? AND day<? GROUP BY day",previous))
            self.trace_bars=[(str(i+1) if mode=="月" else "一二三四五六日"[i],daily.get((a+dt.timedelta(days=i)).isoformat(),0) if i<(b-a).days else 0,prior_days.get((pa+dt.timedelta(days=i)).isoformat(),0) if i<(pb-pa).days else None) for i in range(max((b-a).days,(pb-pa).days))]
        self.draw_trace_chart()
        coverage=self.db.execute("SELECT COALESCE(SUM(seconds),0) FROM usage_segments WHERE day>=? AND day<?",bounds).fetchone()[0]
        note="前台活跃时长（非物理屏幕亮屏时长）"
        if total-coverage>1: note+=" · 旧记录仅有日汇总，缺少时间戳"
        if a<=today<b: note+=" · 本期未结束，上期为全量"
        self.trace_note.set(note)

    @staticmethod
    def replace_rows(tree,rows):
        offset=tree.yview()[0] if tree.get_children() else 0
        tree.delete(*tree.get_children())
        for values in rows: tree.insert("","end",values=values)
        tree.yview_moveto(offset)

    def tick(self):
        if self.closing:return
        now=time.monotonic()
        try:
            if self.trace:
                name=foreground() if self.eye_module.desktop_available() else None
                self.trace_sample(name,now,time.time())
                if now-self.trace_flush>=5:
                    self.db.commit(); self.trace_flush=now
                if now-self.trace_refresh>=10:
                    if self.root.state() not in ("withdrawn","iconic"): self.trace_view()
                    self.trace_refresh=now
        except Exception:
            self.trace_previous=None; self.trace_segment=None
            self.trace_state.set("统计异常 · 详见 .winkit/error.log")
            with (DATA/"error.log").open("a",encoding="utf-8") as f: f.write(traceback.format_exc()+"\n")
        finally:
            if not self.closing:self.root.after(1000,self.tick)

    def close(self):
        if self.closing:return
        self.closing=True
        try:
            self.eye.shutdown()
        finally:
            try:
                self.db.commit(); self.db.close()
            finally: self.root.destroy()

def main():
    if not WIN:
        raise SystemExit("WinKit requires Windows")
    k=C.WinDLL("kernel32",use_last_error=True)
    k.CreateMutexW.argtypes=[C.c_void_p,W.BOOL,W.LPCWSTR]; k.CreateMutexW.restype=W.HANDLE
    k.CloseHandle.argtypes=[W.HANDLE]
    mutex=k.CreateMutexW(None,False,"Local\\WinKitUnified")
    error=C.get_last_error()
    if not mutex: raise C.WinError(error)
    try:
        if error==183:
            C.windll.user32.MessageBoxW(None,"WinKit 已运行，请从任务栏或托盘打开。","WinKit",0x40)
            return
        eye=load_eye()
        root=tk.Tk()
        App(root,eye)
        root.mainloop()
    finally: k.CloseHandle(mutex)

if __name__=="__main__":
    main()
