# -*- coding: utf-8 -*-
"""WinKit 0.3.8 - EyeBreak + TimeTrace, one Windows dashboard."""
import ctypes as C
from ctypes import wintypes as W
import datetime as dt
import importlib.machinery
import importlib.util
import math
import hashlib
import colorsys
import os
from pathlib import Path
import sqlite3
import time
import tkinter as tk
from tkinter import ttk, messagebox
import traceback

VERSION = "0.3.8"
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
        self.trace_selected_app = None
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
        self.dashboard_style(root)
        header=ttk.Frame(root,padding=(14,7)); header.pack(fill="x")
        ttk.Label(header,text="WinKit",font=("Segoe UI",14,"bold")).pack(side="left")
        self.button(header,"退出",self.close).pack(side="right")
        self.button(header,"隐藏到托盘",self.hide).pack(side="right",padx=6)
        self.body=ttk.Frame(root,padding=(8,0,8,8)); self.body.pack(fill="both",expand=True)
        self.body.rowconfigure(0,weight=1)
        self.panel_visible={"eye":True,"time":True}
        self.panel_geometry=None
        self.panel_buttons={}
        panelbar=ttk.Frame(header); panelbar.pack(side="right",padx=(4,10))
        for name,label in (("eye","Eye"),("time","Time")):
            btn=self.button(panelbar,"收起 "+label,lambda name=name:self.toggle_panel(name))
            btn.pack(side="left",padx=2)
            self.panel_buttons[name]=btn
        self.panels={"eye":tk.Frame(self.body,bg=BG),"time":ttk.Frame(self.body,padding=(12,4))}
        self.panels["eye"].grid(row=0,column=0,sticky="nsew")
        self.panels["time"].grid(row=0,column=1,sticky="nsew")
        self.timeline(self.panels["time"])
        self.eye_module=eye_module
        self.eye=eye_module.App(root,self.panels["eye"],self.close)
        from keyboard_tools import KeyboardTools
        self.keyboard=KeyboardTools(self,header,DATA)
        self.eye.on_clean=lambda:self.keyboard.start_clean(60)
        self.eye.on_unlock=self.keyboard.stop_clean
        self.eye.on_boss=self.keyboard.toggle_boss
        self.layout_panels()
        root.protocol("WM_DELETE_WINDOW",self.hide)
        root.after(1000,self.tick)

    @staticmethod
    def dashboard_style(root):
        style=ttk.Style(root)
        style.theme_use("clam")
        edge="#303b4a"
        style.configure(".",background=BG,foreground=FG,fieldbackground=PANEL,
                        bordercolor=edge,lightcolor=edge,darkcolor=edge,font=("Microsoft YaHei UI",9))
        style.configure("TButton",background=PANEL,padding=(9,4),width=0,
                        borderwidth=0,relief="flat",focuscolor=ACCENT)
        style.map("TButton",background=[("pressed","#243441"),("active","#354559")])
        style.configure("Period.Toolbutton",padding=(9,4),background=PANEL,foreground=MUTED)
        style.map("Period.Toolbutton",background=[("selected","#334e49"),("active","#354559")],
                  foreground=[("selected",FG),("active",FG)],relief=[("selected","flat")])
        style.configure("Treeview",background=PANEL,fieldbackground=PANEL,foreground=FG,
                        rowheight=max(24,root.winfo_pixels("13p")+7),borderwidth=0)
        style.configure("Treeview.Heading",background="#253040",foreground=FG,relief="flat",padding=(3,3))
        style.map("Treeview.Heading",background=[("active","#303b4a")])
        style.map("Treeview",background=[("selected","#364d58")],foreground=[("selected",FG)])
        style.configure("Vertical.TScrollbar",background="#354559",troughcolor=PANEL,arrowcolor=MUTED)
        style.configure("TEntry",fieldbackground=PANEL,foreground=FG,insertcolor=FG,padding=4)
        style.configure("TCombobox",fieldbackground=PANEL,foreground=FG,arrowcolor=FG)
        style.map("TCombobox",fieldbackground=[("readonly",PANEL)],foreground=[("readonly",FG)])

    def button(self,parent,text,command):
        return ttk.Button(parent,text=text,command=command,cursor="hand2")

    def hide(self):
        self.eye.hide_settings()

    def toggle_panel(self,name):
        if hasattr(self,"keyboard"): self.keyboard.hide_page()
        previously_any=any(self.panel_visible.values())
        self.panel_visible[name]=not self.panel_visible[name]
        if previously_any and not any(self.panel_visible.values()):
            self.panel_geometry=self.root.geometry()
        self.layout_panels()
        if not previously_any and any(self.panel_visible.values()) and self.panel_geometry:
            self.root.geometry(self.panel_geometry)
            self.panel_geometry=None
        if name=="time" and self.panel_visible[name]:
            self.trace_view()

    def layout_panels(self):
        eye=self.panel_visible["eye"]; trace=self.panel_visible["time"]
        for i,(name,label,shown) in enumerate((("eye","Eye",eye),("time","Time",trace))):
            pane=self.panels[name]
            if shown: pane.grid()
            else: pane.grid_remove()
            self.panel_buttons[name].configure(text=("收起 " if shown else "展开 ")+label)
            self.body.columnconfigure(i,minsize=(465 if name=="eye" else 460) if shown else 0,
                                      weight=int(shown and (name=="time" or not trace)))
        if eye and trace: self.root.minsize(960,620)
        elif eye or trace: self.root.minsize(600,620)
        else:
            self.root.minsize(600,110)
            self.root.update_idletasks()
            self.root.geometry(f"{max(600,self.root.winfo_width())}x110")

    @staticmethod
    def period_bounds(day,mode):
        if mode=="日": return day,day+dt.timedelta(days=1)
        if mode=="周":
            start=day-dt.timedelta(days=day.weekday())
            return start,start+dt.timedelta(days=7)
        start=day.replace(day=1)
        return start,(start.replace(day=28)+dt.timedelta(days=4)).replace(day=1)

    def timeline(self,p):
        head=ttk.Frame(p); head.pack(fill="x",pady=(4,8))
        ttk.Label(head,text="TimeTrace",font=("Segoe UI",16,"bold")).pack(side="left")
        self.trace_btn=self.button(head,"暂停统计",self.toggle_trace)
        self.trace_btn.pack(side="right")
        self.trace_state=tk.StringVar(value="记录中")
        ttk.Label(head,textvariable=self.trace_state,foreground=ACCENT).pack(side="left",padx=10)

        controls=ttk.Frame(p); controls.pack(fill="x")
        self.trace_mode=tk.StringVar(value="日")
        for mode in ("日","周","月"):
            ttk.Radiobutton(controls,text=mode,value=mode,variable=self.trace_mode,
                            style="Period.Toolbutton",command=self.trace_view).pack(side="left",padx=(0,1))
        dates=ttk.Frame(controls); dates.pack(side="right")
        self.trace_date=tk.StringVar(value=dt.date.today().isoformat())
        self.button(dates,"‹",lambda:self.trace_move(-1)).pack(side="left")
        entry=ttk.Entry(dates,textvariable=self.trace_date,width=12,justify="center")
        entry.pack(side="left",padx=3)
        entry.bind("<Return>",lambda _:self.trace_view())
        self.button(dates,"›",lambda:self.trace_move(1)).pack(side="left")
        self.button(dates,"今天",self.trace_today).pack(side="left",padx=(6,0))

        summary=ttk.Frame(p); summary.pack(fill="x",pady=(9,4))
        self.trace_summary=tk.StringVar()
        self.trace_comparison=tk.StringVar()
        ttk.Label(summary,textvariable=self.trace_summary,font=("Segoe UI",15,"bold")).pack(side="left")
        ttk.Label(summary,textvariable=self.trace_comparison,foreground=MUTED).pack(side="left",padx=10)
        filters=ttk.Frame(p); filters.pack(fill="x",pady=(0,5))
        self.trace_range=tk.StringVar()
        ttk.Label(filters,textvariable=self.trace_range,foreground=MUTED).pack(side="left")
        self.trace_filter_label=tk.StringVar()
        self.clear_button=self.button(filters,"全部应用",self.trace_clear_filter)
        self.clear_button.pack(side="right")
        ttk.Label(filters,textvariable=self.trace_filter_label,foreground=ACCENT,anchor="e").pack(
            side="right",fill="x",expand=True,padx=6)
        self.trace_chart=tk.Canvas(p,bg=PANEL,highlightthickness=0,height=136)
        self.trace_chart.pack(fill="x")
        self.trace_bars=[]; self.trace_strip=[]
        self.trace_chart.bind("<Configure>",lambda _:self.draw_trace_chart())

        # Reserve both tables even on short screens. Each scrolls independently.
        self.trace_note=tk.StringVar()
        ttk.Label(p,textvariable=self.trace_note,foreground=MUTED).pack(side="bottom",anchor="w",pady=2)
        tables=ttk.Frame(p); tables.pack(fill="both",expand=True)
        tables.columnconfigure(0,weight=1)
        for i,title in enumerate(("应用排行","时间轴")):
            tables.rowconfigure(2*i+1,weight=1,uniform="history")
            ttk.Label(tables,text=title,font=("Microsoft YaHei UI",10,"bold")).grid(
                row=2*i,column=0,sticky="w",pady=(6,3))
        self.trace_apps=self.trace_table(tables,("app","current","share","prev"),
            ("应用","时长","占比","上期"),(155,90,65,90),1)
        self.trace_apps.configure(selectmode="browse")
        self.trace_apps.bind("<<TreeviewSelect>>",self.trace_select_app)
        self.trace_times=self.trace_table(tables,("start","end","app","duration"),
            ("开始","结束","应用","时长"),(115,115,105,75),3)
        self.trace_view()

    def trace_table(self,p,cols,labels,widths,row):
        box=ttk.Frame(p); box.grid(row=row,column=0,sticky="nsew")
        tree=ttk.Treeview(box,columns=cols,show="headings",height=1)
        scrollbar=ttk.Scrollbar(box,orient="vertical",command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        for key,label,width in zip(cols,labels,widths):
            align="w" if key=="app" else "center"
            tree.heading(key,text=label,anchor=align)
            tree.column(key,width=width,minwidth=55,anchor=align,stretch=True)
        tree.pack(side="left",fill="both",expand=True); scrollbar.pack(side="right",fill="y")
        return tree

    def trace_select_app(self,_event=None):
        selected=self.trace_apps.selection()
        if not selected: return
        values=self.trace_apps.item(selected[0],"values")
        if values and values[0]!=self.trace_selected_app:
            self.trace_selected_app=values[0]
            self.trace_view()

    def trace_clear_filter(self):
        self.trace_selected_app=None
        selected=self.trace_apps.selection()
        if selected: self.trace_apps.selection_remove(*selected)
        self.trace_view()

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
        self.trace_state.set("记录中" if self.trace else "已暂停")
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

    @staticmethod
    def app_color(app):
        # Stable across restarts, date ranges, and list reordering.
        hue=int.from_bytes(hashlib.sha256(app.casefold().encode("utf-8")).digest()[:4],"big")/2**32
        rgb=colorsys.hsv_to_rgb(hue,0.55,0.93)
        return "#"+"".join(f"{round(x*255):02x}" for x in rgb)

    def draw_trace_chart(self):
        cv=self.trace_chart; cv.delete("all")
        bars=self.trace_bars; w=cv.winfo_width(); h=cv.winfo_height()
        if not bars or w<100 or h<95: return
        left=30; right=w-12; span=right-left
        day_mode=self.trace_mode.get()=="日"
        top=55 if day_mode else 30; bottom=h-22
        plot_h=max(1,bottom-top)
        maximum=max(1,max(max(sum(parts.values()),prior or 0) for _,parts,prior in bars))
        dx=span/len(bars)
        cv.create_text(8,6,anchor="nw",fill=FG,text="本期按应用分色   ━ 上期")
        cv.create_text(right,6,anchor="ne",fill=MUTED,text=format_time(maximum))
        if day_mode:
            cv.create_rectangle(left,27,right,38,fill="#303b4a",outline="")
            for start,end,name in self.trace_strip:
                x1=left+span*start/86400; x2=left+span*end/86400
                cv.create_rectangle(x1,27,max(x1+1,x2),38,fill=self.app_color(name),outline="")
            cv.create_text(left,40,anchor="nw",fill=MUTED,text="00:00")
            cv.create_text(right,40,anchor="ne",fill=MUTED,text="24:00")
        for ratio in (0,0.5,1):
            y=bottom-ratio*plot_h
            cv.create_line(left,y,right,y,fill="#354050")
        for i,(label,parts,prior) in enumerate(bars):
            x=left+i*dx; y=bottom
            for name,seconds in sorted(parts.items()):
                if seconds<=0: continue
                height=plot_h*seconds/maximum
                cv.create_rectangle(x+1,y-height,x+max(2,dx-2),y,fill=self.app_color(name),outline="")
                y-=height
            if prior is not None and prior>0:
                y=bottom-plot_h*prior/maximum
                cv.create_line(x+1,y,x+max(2,dx-2),y,fill="#c2c9d4",width=2)
            if len(bars)<=10 or i%max(1,math.ceil(len(bars)/10))==0:
                cv.create_text(x+dx/2,h-10,fill=FG,text=label,font=("Segoe UI",8))
        if not any(parts or prior for _,parts,prior in bars):
            cv.create_text((left+right)/2,(top+bottom)/2,fill=MUTED,text="无该时段记录")

    def trace_segments(self,bounds,app=None,limit=None):
        sql="SELECT start,end,app,seconds FROM usage_segments WHERE day>=? AND day<?"
        args=tuple(bounds)
        if app is not None:
            sql+=" AND app=?"; args+=(app,)
        sql+=" ORDER BY start DESC"
        if limit is not None:
            sql+=" LIMIT ?"; args+=(limit,)
        return self.db.execute(sql,args).fetchall()

    def trace_hour_parts(self,day,app=None):
        hours=[{} for _ in range(24)]
        bounds=(day.isoformat(),(day+dt.timedelta(days=1)).isoformat())
        for s,e,name,duration in self.trace_segments(bounds,app):
            if e<=s: continue
            while s<e and duration>0:
                local=dt.datetime.fromtimestamp(s)
                stop=min(e,s+(3600-local.minute*60-local.second-local.microsecond/1000000))
                if stop<=s: break
                seconds=min(duration,stop-s)
                bucket=hours[local.hour]
                bucket[name]=bucket.get(name,0)+seconds
                duration-=seconds; s=stop
        return hours

    def trace_hours(self,day,app=None):
        return [sum(parts.values()) for parts in self.trace_hour_parts(day,app)]

    def trace_day_parts(self,bounds,app=None):
        sql="SELECT day,app,SUM(seconds) FROM usage WHERE day>=? AND day<?"
        args=tuple(bounds)
        if app is not None:
            sql+=" AND app=?"; args+=(app,)
        result={}
        for day,name,seconds in self.db.execute(sql+" GROUP BY day,app",args):
            result.setdefault(day,{})[name]=seconds
        return result

    def trace_coverage(self,bounds,app=None):
        sql="SELECT COALESCE(SUM(seconds),0) FROM usage_segments WHERE day>=? AND day<?"
        args=tuple(bounds)
        if app is not None:
            sql+=" AND app=?"; args+=(app,)
        return self.db.execute(sql,args).fetchone()[0]

    @staticmethod
    def trace_day_strip(day,segments):
        # Map recorded intervals to local wall-clock positions; unknown gaps stay empty.
        midnight=dt.datetime.combine(day,dt.time())
        result=[]
        for s,e,name,_duration in segments:
            start=max(0,min(86400,(dt.datetime.fromtimestamp(s)-midnight).total_seconds()))
            end=max(0,min(86400,(dt.datetime.fromtimestamp(e)-midnight).total_seconds()))
            if end>start: result.append((start,end,name))
        return result

    def trace_view(self):
        try: day=dt.date.fromisoformat(self.trace_date.get())
        except ValueError:
            self.trace_note.set("日期格式：YYYY-MM-DD"); return
        mode=self.trace_mode.get(); a,b=self.period_bounds(day,mode)
        pa,pb=self.period_bounds(a-dt.timedelta(days=1),mode)
        bounds=(a.isoformat(),b.isoformat()); previous=(pa.isoformat(),pb.isoformat())
        sql="SELECT app,SUM(seconds) FROM usage WHERE day>=? AND day<? GROUP BY app"
        current=dict(self.db.execute(sql,bounds)); past=dict(self.db.execute(sql,previous))
        app=self.trace_selected_app
        overall=sum(current.values())
        total=current.get(app,0) if app is not None else overall
        prior=past.get(app,0) if app is not None else sum(past.values())
        has_current=app in current if app is not None else bool(current)
        has_past=app in past if app is not None else bool(past)
        today=dt.date.today()
        past_text=format_time(prior) if has_past else "无记录"
        comparison=f" · 环比 {(total-prior)/prior:+.1%}" if has_current and has_past and prior>0 and b<=today else ""
        self.trace_range.set(str(a) if mode=="日" else f"{a} 至 {b-dt.timedelta(days=1)}")
        self.trace_summary.set(format_time(total) if has_current else "无记录")
        self.trace_comparison.set(f"上期 {past_text}{comparison}")
        self.trace_filter_label.set(app or "")
        self.clear_button.state(["disabled" if app is None else "!disabled"])
        names=set(current)|set(past)
        if app is not None: names.add(app)
        rows=[(name,format_time(current[name]) if name in current else "—",
               f"{current[name]/overall:.1%}" if overall and name in current else "—",
               format_time(past[name]) if name in past else "—")
              for name in sorted(names,key=lambda name:(-current.get(name,0),-past.get(name,0),name))]
        self.replace_app_rows(rows)
        segments=self.trace_segments(bounds,app,limit=None if mode=="日" else 300)
        rows=[(dt.datetime.fromtimestamp(s).strftime("%m-%d %H:%M:%S"),dt.datetime.fromtimestamp(e).strftime("%m-%d %H:%M:%S"),name,format_time(sec)) for s,e,name,sec in segments[:300]]
        self.replace_rows(self.trace_times,rows)
        for iid,row in zip(self.trace_times.get_children(),rows):
            color=self.app_color(row[2])
            self.trace_times.tag_configure(color,foreground=color)
            self.trace_times.item(iid,tags=(color,))
        self.trace_strip=[]
        if mode=="日":
            self.trace_strip=self.trace_day_strip(a,segments)
            hours=self.trace_hour_parts(a,app); prior_hours=self.trace_hour_parts(pa,app)
            self.trace_bars=[(str(h),parts,sum(prior_hours[h].values()) if prior_hours[h] else None) for h,parts in enumerate(hours)]
        else:
            daily=self.trace_day_parts(bounds,app)
            prior_days=self.trace_day_parts(previous,app)
            self.trace_bars=[]
            for i in range(max((b-a).days,(pb-pa).days)):
                key=(a+dt.timedelta(days=i)).isoformat()
                previous_key=(pa+dt.timedelta(days=i)).isoformat()
                parts=daily.get(key,{}) if i<(b-a).days else {}
                previous_parts=prior_days.get(previous_key,{}) if i<(pb-pa).days else {}
                label=str(i+1) if mode=="月" else "一二三四五六日"[i]
                self.trace_bars.append((label,parts,sum(previous_parts.values()) if previous_parts else None))
        self.draw_trace_chart()
        coverage=self.trace_coverage(bounds,app)
        notes=[]
        if total-coverage>1: notes.append("部分旧记录仅有日汇总")
        if a<=today<b: notes.append("本期未结束，上期为全量")
        self.trace_note.set(" · ".join(notes))

    def replace_app_rows(self,rows):
        tree=self.trace_apps
        wanted={"app:"+row[0] for row in rows}
        for iid in tree.get_children():
            if iid not in wanted: tree.delete(iid)
        for index,row in enumerate(rows):
            iid="app:"+row[0]; color=self.app_color(row[0])
            tree.tag_configure(color,foreground=color)
            if tree.exists(iid):
                tree.item(iid,values=row,tags=(color,))
                tree.move(iid,"",index)
            else: tree.insert("",index,iid=iid,values=row,tags=(color,))
        if self.trace_selected_app is not None:
            iid="app:"+self.trace_selected_app
            if tree.selection()!=(iid,): tree.selection_set(iid)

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
                    if self.panel_visible["time"] and self.root.state() not in ("withdrawn","iconic"): self.trace_view()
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
            try: self.keyboard.close()
            finally: self.eye.shutdown()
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
