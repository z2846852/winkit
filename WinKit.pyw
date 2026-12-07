# -*- coding: utf-8 -*-
"""WinKit 0.2.0 - Windows desktop toolbox. Python 3.9+."""
import ctypes as C
from ctypes import wintypes as W
import datetime as dt
import importlib
import json
import math
import os
from pathlib import Path
import queue
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import urllib.request
import urllib.error

VERSION = "0.2.0"
ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".winkit"
DATA.mkdir(exist_ok=True)
DEPS = DATA / "deps"
sys.path.insert(0, str(DEPS))
WIN = os.name == "nt"
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BG, PANEL, FG, MUTED, ACCENT = "#151922", "#222a36", "#e0e6ef", "#94a3b8", "#78b6a1"

def command(args, timeout=20, cwd=None):
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=FLAGS)
    return p.returncode, (p.stdout + p.stderr).strip()

def format_time(seconds):
    seconds = int(seconds)
    return f"{seconds//3600:02d}:{seconds//60%60:02d}:{seconds%60:02d}"

def probe(host, port):
    t = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=3):
            return f"正常 · {(time.monotonic()-t)*1000:.0f} ms"
    except OSError as e:
        return f"失败 · {e}"

def https_probe(url, proxy):
    t = time.monotonic()
    try:
        handlers = [urllib.request.ProxyHandler({"https": proxy, "http": proxy})] if proxy else [urllib.request.ProxyHandler({})]
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "WinKit/0.1"})
        with opener.open(req, timeout=6) as r:
            status = r.status
        return f"HTTP {status} · {(time.monotonic()-t)*1000:.0f} ms"
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code} · 已收到服务器响应"
    except Exception as e:
        return f"失败 · {e}"

def convert(kind, text):
    s = text.strip()
    if kind == "整数 / 位解析":
        n = int(s, 0) if s.lower().startswith(("0x", "0b", "0o", "-0x", "-0b")) else int(s)
        if n < -(1<<63) or n >= 1<<64:
            raise ValueError("请输入 64 位范围内的整数")
        u = n & ((1<<64)-1)
        return f"DEC: {n}\nHEX: 0x{u:X}\nBIN: {u:064b}\n低32位: 0x{u & 0xffffffff:08X}\n置位: " + ", ".join(str(i) for i in range(64) if u & (1<<i))
    if kind == "JSON 格式化":
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    if kind == "Windows → WSL":
        m = re.fullmatch(r"([A-Za-z]):[\\/](.*)", s)
        if not m:
            raise ValueError("请输入盘符绝对路径，例如 C:\\src\\main.c")
        return "/mnt/" + m[1].lower() + "/" + m[2].replace("\\", "/")
    if kind == "WSL → Windows":
        m = re.fullmatch(r"/mnt/([A-Za-z])(?:/(.*))?", s)
        if not m:
            raise ValueError("请输入 /mnt/c/... 形式的路径")
        return m[1].upper() + ":\\" + (m[2] or "").replace("/", "\\")
    if kind == "UTF-8 → C 字节数组":
        b = text.encode("utf-8")
        return "const unsigned char data[] = {\n    " + ", ".join(f"0x{x:02X}" for x in b) + "\n};\n" + f"/* {len(b)} bytes, no NUL terminator */"
    raise ValueError("未知操作")

def git_report(path):
    rc, top = command(["git","-C",path,"rev-parse","--show-toplevel"])
    if rc:
        return top
    rc, gd = command(["git","-C",path,"rev-parse","--path-format=absolute","--git-common-dir"])
    if rc:
        return gd
    lines = [top, "\n--- git count-objects -vH ---"]
    for args in (["count-objects","-vH"], ["worktree","list"], ["status","--short","--branch"]):
        rc, out = command(["git","-C",path]+args, timeout=60)
        lines.append(out or "(无输出)")
    count = size = 0
    for base, dirs, files in os.walk(Path(gd)/"objects"):
        for name in files:
            if name.startswith("tmp_obj_"):
                try:
                    size += (Path(base)/name).stat().st_size
                    count += 1
                except OSError:
                    pass
    lines.append(f"\n临时对象 tmp_obj_*: {count} 个 / {size/1024**2:.2f} MiB\n只读扫描；不会删除任何文件。")
    return "\n".join(lines)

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
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.jobs = set()
        self.child = None
        self.tray = None
        self.closing = False
        self.trace = False
        self.trace_last = time.monotonic()
        self.trace_flush = time.monotonic()
        self.db = sqlite3.connect(DATA/"time.sqlite")
        self.db.execute("CREATE TABLE IF NOT EXISTS usage(day TEXT, app TEXT, seconds REAL, PRIMARY KEY(day,app))")
        self.db.execute("CREATE TABLE IF NOT EXISTS usage_segments(id INTEGER PRIMARY KEY, day TEXT NOT NULL, app TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL, seconds REAL NOT NULL)")
        self.db.execute("CREATE INDEX IF NOT EXISTS usage_segments_day ON usage_segments(day,start)")
        self.db.commit()
        self.trace_segment=None
        self.noise_stream = None
        self.noise_queue = queue.Queue(maxsize=2)
        self.noise_generation = 0
        self.net_auto = False
        self.net_due = 0
        self.remote_auto = False
        self.remote_due = 0
        self.sentences = ["Could you show me how this works?", "I need a little more time to finish it.", "What would happen if we changed this setting?"]
        self.sentence_i = 0
        self.root.title("WinKit "+VERSION)
        self.root.geometry("850x610")
        self.root.minsize(740,510)
        self.root.configure(bg=BG)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, font=("Segoe UI",10))
        style.configure("TButton", background=PANEL, padding=(10,6))
        style.map("TButton", background=[("active","#354559"),("disabled",BG)], foreground=[("disabled",MUTED)])
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(10,8), background=PANEL)
        style.map("TNotebook.Tab", background=[("selected","#354559")])
        style.configure("TEntry", fieldbackground=PANEL, foreground=FG, insertcolor=FG)
        style.configure("TCombobox", fieldbackground=PANEL, foreground=FG)
        style.map("TCombobox", fieldbackground=[("readonly",PANEL)], foreground=[("readonly",FG)])
        head = ttk.Frame(root,padding=(16,12))
        head.pack(fill="x")
        ttk.Label(head,text="WinKit",font=("Segoe UI",23,"bold")).pack(side="left")
        ttk.Label(head,text="  "+VERSION+"   /   Windows 工具箱",foreground=MUTED).pack(side="left")
        ttk.Button(head,text="隐藏到托盘",command=self.hide).pack(side="right")
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both",expand=True,padx=12,pady=(0,8))
        self.status = tk.StringVar(value="就绪 · 本地优先 · 后台监控默认关闭")
        ttk.Label(root,textvariable=self.status,foreground=ACCENT,padding=(14,6)).pack(fill="x")
        self.home()
        self.timeline()
        self.text_tools()
        self.file_tools()
        self.folder_tools()
        before=set(self.tabs.tabs())
        self.clip()
        self.net()
        self.remote()
        self.git()
        self.english()
        self.noise()
        self.legacy_tabs=[t for t in self.tabs.tabs() if t not in before]
        for t in self.legacy_tabs: self.tabs.hide(t)
        self.tabs.bind("<<NotebookTabChanged>>",lambda e:self.trace_view() if self.tabs.select()==str(self.trace_page) else None)
        self.root.protocol("WM_DELETE_WINDOW",self.close)
        self.root.after(150,self.tick)
    def page(self,title):
        p=ttk.Frame(self.tabs,padding=14)
        self.tabs.add(p,text=title)
        return p
    def label(self,p,text):
        ttk.Label(p,text=text,foreground=MUTED,wraplength=720).pack(anchor="w",pady=(0,10))
    def bar(self,p):
        b=ttk.Frame(p)
        b.pack(fill="x",pady=5)
        return b
    def button(self,p,text,fn):
        ttk.Button(p,text=text,command=fn).pack(side="left",padx=(0,8))
    def entry(self,p,value=""):
        v=tk.StringVar(value=value)
        e=ttk.Entry(p,textvariable=v)
        e.pack(side="left",fill="x",expand=True,padx=(0,8))
        return v
    def output(self,p,height=12):
        t=tk.Text(p,height=height,bg=PANEL,fg=FG,insertbackground=FG,relief="flat",padx=10,pady=8,wrap="word",font=("Consolas",11))
        t.pack(fill="both",expand=True,pady=6)
        return t
    def put(self,t,text):
        t.delete("1.0","end")
        t.insert("1.0",str(text))
    def task(self,key,fn,done):
        if key in self.jobs:
            return
        self.jobs.add(key)
        def worker():
            try:
                result = fn()
            except Exception as e:
                result = f"错误: {type(e).__name__}: {e}"
            self.events.put(("job",key,done,result))
        threading.Thread(target=worker,daemon=True).start()
    def home(self):
        p=self.page("总览")
        self.label(p,"EyeBreak 保留独立进程；其他工具在管理器内运行。关闭监控后不再采样。")
        self.eye_status=tk.StringVar(value="EyeBreak：未由本管理器启动")
        ttk.Label(p,textvariable=self.eye_status,font=("Segoe UI",14,"bold")).pack(anchor="w",pady=8)
        b=self.bar(p)
        self.button(b,"启动 EyeBreak",self.start_eye)
        self.button(b,"打开 EyeBreak 目录",lambda:os.startfile(str(ROOT/"EyeBreak")))
        self.label(p,"EyeBreak 使用自身托盘和退出逻辑；从外部启动的实例不由 WinKit 管理。")
        self.button(self.bar(p),"安装可选依赖（托盘 / 麦克风）",self.install)
        self.button(self.bar(p),"检查 Git 更新",self.check_update)
        self.button(self.bar(p),"应用 Git 快进更新",self.apply_update)
        self.button(self.bar(p),"打开本地数据目录",lambda:os.startfile(str(DATA)))
        self.legacy_visible=tk.BooleanVar(value=False)
        ttk.Checkbutton(p,text="显示旧工具（保留原功能）",variable=self.legacy_visible,command=self.toggle_legacy).pack(anchor="w",pady=4)
        self.home_out=self.output(p,8)
        self.put(self.home_out,"主力工具：EyeBreak、TimeTrace；试用：文本整理、文件校验、目录体积。旧工具默认隐藏。\n可选 pip 包：pystray、Pillow、numpy、sounddevice\n更新需要本机 Git、已认证的私有仓库工作副本。\n不会自动安装依赖、上传数据或启动麦克风。")
    def start_eye(self):
        if self.child and self.child.poll() is None:
            return
        path=ROOT/"EyeBreak"/"EyeBreak.pyw"
        if not path.exists():
            messagebox.showerror("EyeBreak","缺少 EyeBreak/EyeBreak.pyw，请下载完整仓库。")
            return
        try:
            self.child=subprocess.Popen([sys.executable,str(path)],cwd=path.parent,creationflags=FLAGS)
        except OSError as e:
            messagebox.showerror("EyeBreak",str(e))
    def install(self):
        if not messagebox.askyesno("依赖安装","将使用 pip 从配置的包索引下载可选依赖到 .winkit/deps。确认？"):
            return
        self.put(self.home_out,"安装中……")
        self.task("pip",lambda:command([sys.executable,"-m","pip","install","--disable-pip-version-check","--target",str(DEPS),"pystray","Pillow","numpy","sounddevice"],timeout=300),lambda r:self.put(self.home_out,str(r)+"\n安装成功后建议重启 WinKit。"))
    def check_update(self):
        def work():
            rc,out=command(["git","-C",str(ROOT),"fetch","origin","main"],timeout=60)
            if rc: return out
            rc,out=command(["git","-C",str(ROOT),"rev-list","--left-right","--count","HEAD...origin/main"])
            return "本地领先 / 远端领先提交数："+out
        self.task("git_update",work,lambda r:self.put(self.home_out,r))
    def apply_update(self):
        if not messagebox.askyesno("更新","仅允许 main 分支、无已跟踪文件修改、快进更新。更新后请退出并重启全部工具。继续？"):
            return
        if self.child and self.child.poll() is None:
            messagebox.showwarning("更新","请先从 EyeBreak 自身托盘退出。")
            return
        def work():
            rc,b=command(["git","-C",str(ROOT),"branch","--show-current"])
            if rc or b!="main": return "请切换到 main 分支："+b
            rc,s=command(["git","-C",str(ROOT),"status","--porcelain","--untracked-files=no"])
            if rc or s: return "工作区不干净，未更新："+s
            rc,s=command(["git","-C",str(ROOT),"pull","--ff-only","origin","main"],timeout=90)
            return s+"\n"+("请重启 WinKit。" if rc==0 else "更新失败。")
        self.task("git_update",work,lambda r:self.put(self.home_out,r))
    def clip(self):
        p=self.page("DevClip")
        self.label(p,"开发文本转换 · 不监听或记录系统剪贴板")
        b=self.bar(p)
        self.kind=tk.StringVar(value="整数 / 位解析")
        ttk.Combobox(b,textvariable=self.kind,state="readonly",width=24,values=["整数 / 位解析","JSON 格式化","Windows → WSL","WSL → Windows","UTF-8 → C 字节数组"]).pack(side="left",padx=(0,8))
        self.button(b,"粘贴",lambda:self.paste())
        self.button(b,"转换",self.do_convert)
        self.button(b,"复制结果",lambda:self.copy(self.clip_out.get("1.0","end-1c")))
        self.clip_in=self.output(p,6)
        self.clip_out=self.output(p,9)
    def paste(self):
        try:self.put(self.clip_in,self.root.clipboard_get())
        except tk.TclError:pass
    def copy(self,text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status.set("已复制")
    def do_convert(self):
        try:self.put(self.clip_out,convert(self.kind.get(),self.clip_in.get("1.0","end-1c")))
        except Exception as e:self.put(self.clip_out,e)
    def net(self):
        p=self.page("NetWatch")
        self.label(p,"区分 TCP、DNS、直连 HTTPS 与代理 HTTPS。HTTP 403 仅表示收到响应，不表示服务可用。")
        b=self.bar(p)
        ttk.Label(b,text="代理 URL").pack(side="left",padx=(0,6))
        self.proxy=self.entry(b,"http://127.0.0.1:8080")
        b=self.bar(p)
        self.button(b,"立即检查",self.net_check)
        self.net_button=ttk.Button(b,text="启动每60秒检查",command=self.toggle_net)
        self.net_button.pack(side="left")
        self.net_out=self.output(p)
    def toggle_net(self):
        self.net_auto=not self.net_auto
        self.net_button.configure(text="停止自动检查" if self.net_auto else "启动每60秒检查")
        if self.net_auto:self.net_due=0
    def net_check(self):
        proxy=self.proxy.get().strip()
        def work():
            from urllib.parse import urlsplit
            out=[]
            if proxy:
                u=urlsplit(proxy)
                if u.hostname and u.port:
                    out.append("代理 TCP: "+probe(u.hostname,u.port))
            for host in ("github.com","chatgpt.com"):
                try:
                    ips=sorted({x[4][0] for x in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)})
                    out.append(host+" DNS: "+", ".join(ips[:4]))
                except OSError as e:out.append(host+" DNS: "+str(e))
                out.append(host+" TCP 443: "+probe(host,443))
                out.append(host+" HTTPS 直连: "+https_probe("https://"+host,""))
                if proxy:out.append(host+" HTTPS 代理: "+https_probe("https://"+host,proxy))
            return dt.datetime.now().strftime("%H:%M:%S")+"\n\n"+"\n".join(out)
        self.task("net",work,lambda r:self.put(self.net_out,r))
    def toggle_legacy(self):
        for t in self.legacy_tabs:
            if self.legacy_visible.get(): self.tabs.add(t)
            else: self.tabs.hide(t)
        if not self.legacy_visible.get():
            if self.net_auto: self.toggle_net()
            if self.remote_auto: self.toggle_remote()
            self.stop_noise()

    @staticmethod
    def period_bounds(day,mode):
        if mode=="日": return day,day+dt.timedelta(days=1)
        if mode=="周":
            start=day-dt.timedelta(days=day.weekday())
            return start,start+dt.timedelta(days=7)
        start=day.replace(day=1)
        return start,(start.replace(day=28)+dt.timedelta(days=4)).replace(day=1)

    def timeline(self):
        p=self.trace_page=self.page("TimeTrace")
        self.label(p,"前台进程使用时长 · 空闲超过180秒不计 · 时间轴从新版开始记录")
        b=self.bar(p)
        self.trace_btn=ttk.Button(b,text="启动统计",command=self.toggle_trace)
        self.trace_btn.pack(side="left",padx=(0,8))
        self.button(b,"刷新",self.trace_view)
        self.button(b,"导出汇总",self.trace_export)
        self.button(b,"导出时间轴",self.trace_export_segments)
        self.trace_mode=tk.StringVar(value="日")
        mode=ttk.Combobox(b,textvariable=self.trace_mode,values=["日","周","月"],state="readonly",width=4)
        mode.pack(side="right"); mode.bind("<<ComboboxSelected>>",lambda e:self.trace_view())
        b=self.bar(p)
        self.trace_date=tk.StringVar(value=dt.date.today().isoformat())
        self.button(b,"‹ 上期",lambda:self.trace_move(-1))
        ent=ttk.Entry(b,textvariable=self.trace_date,width=13); ent.pack(side="left",padx=(0,8))
        ent.bind("<Return>",lambda e:self.trace_view())
        self.button(b,"下期 ›",lambda:self.trace_move(1))
        self.button(b,"回到今天",self.trace_today)
        self.trace_summary=tk.StringVar()
        ttk.Label(p,textvariable=self.trace_summary,font=("Segoe UI",11,"bold"),wraplength=720).pack(anchor="w",pady=5)
        self.trace_tabs=ttk.Notebook(p); self.trace_tabs.pack(fill="both",expand=True)
        trend=ttk.Frame(self.trace_tabs); self.trace_tabs.add(trend,text="趋势 / 时段")
        apps=ttk.Frame(self.trace_tabs); self.trace_tabs.add(apps,text="应用排行 / 占比 / 环比")
        timeline=ttk.Frame(self.trace_tabs); self.trace_tabs.add(timeline,text="时间轴")
        self.trace_chart=tk.Canvas(trend,bg=PANEL,highlightthickness=0,height=230)
        self.trace_chart.pack(fill="both",expand=True)
        self.trace_bars=[]; self.trace_chart.bind("<Configure>",lambda e:self.draw_trace_chart())
        self.trace_apps=self.trace_table(apps,("app","current","share","prev","diff","rate"),("应用","本期","占比","上期","差值","变化"),(150,85,65,85,90,70))
        self.trace_times=self.trace_table(timeline,("start","end","app","duration"),("开始","结束","应用","时长"),(160,160,180,80))
        self.trace_note=tk.StringVar()
        ttk.Label(p,textvariable=self.trace_note,foreground=MUTED,wraplength=720).pack(anchor="w",pady=5)
        self.trace_view()

    def trace_table(self,p,cols,labels,widths):
        box=ttk.Frame(p); box.pack(fill="both",expand=True)
        tree=ttk.Treeview(box,columns=cols,show="headings",height=8)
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
        self.trace_last=time.monotonic(); self.trace_segment=None
        self.trace_btn.configure(text="停止统计" if self.trace else "启动统计")
        if not self.trace:self.db.commit()
        self.trace_view()

    def trace_record(self,name,delta):
        if not name:
            self.trace_segment=None; return
        end=time.time(); start=end-delta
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
        peak=max(1,max(max(v,p or 0) for _,v,p in bars)); plot_h=h-70; dx=(w-34)/len(bars)
        cv.create_text(12,10,anchor="nw",fill=ACCENT,text="■ 本期")
        cv.create_text(92,10,anchor="nw",fill="#8094b0",text="■ 上期")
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
            cv.create_text(w/2,h/2,fill=MUTED,text="该时段没有记录")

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
            self.trace_summary.set("日期格式应为 YYYY-MM-DD"); return
        mode=self.trace_mode.get(); a,b=self.period_bounds(day,mode); pa,pb=self.period_bounds(a-dt.timedelta(days=1),mode)
        bounds=(a.isoformat(),b.isoformat()); previous=(pa.isoformat(),pb.isoformat())
        sql="SELECT app,SUM(seconds) FROM usage WHERE day>=? AND day<? GROUP BY app"
        current=dict(self.db.execute(sql,bounds)); past=dict(self.db.execute(sql,previous))
        total=sum(current.values()); old=sum(past.values()); today=dt.date.today()
        partial=a<=today<b
        comparison=("进度对照（未结束）" if partial else "环比") if past else "上期无记录"
        if past and old>0: comparison+=f" {(total-old)/old:+.1%}"
        if a>today: comparison="未来周期"
        self.trace_summary.set(f"{a} ～ {b-dt.timedelta(days=1)}   本期 {format_time(total)}   上期 {format_time(old)}   {comparison}")
        tree=self.trace_apps; tree.delete(*tree.get_children())
        for name in sorted(current.keys()|past.keys(),key=lambda x:(-current.get(x,0),x)):
            v=current.get(name,0); p=past.get(name,0); diff=v-p
            delta=("+" if diff>=0 else "-")+format_time(abs(diff))
            tree.insert("","end",values=(name,format_time(v),f"{v/total:.1%}" if total else "—",format_time(p) if name in past else "—",delta if past else "—",f"{diff/p:+.1%}" if p>0 else ("新增记录" if v>0 and past else "—")))
        tree=self.trace_times; tree.delete(*tree.get_children())
        segments=self.db.execute("SELECT start,end,app,seconds FROM usage_segments WHERE day>=? AND day<? ORDER BY start DESC LIMIT 300",bounds).fetchall()
        for s,e,name,duration in segments:
            tree.insert("","end",values=(dt.datetime.fromtimestamp(s).strftime("%m-%d %H:%M:%S"),dt.datetime.fromtimestamp(e).strftime("%m-%d %H:%M:%S"),name,format_time(duration)))
        if mode=="日":
            hours=self.trace_hours(a); prior=self.trace_hours(pa)
            self.trace_bars=[(str(h),v,prior[h]) for h,v in enumerate(hours)]
        else:
            daily=dict(self.db.execute("SELECT day,SUM(seconds) FROM usage WHERE day>=? AND day<? GROUP BY day",bounds))
            prior=dict(self.db.execute("SELECT day,SUM(seconds) FROM usage WHERE day>=? AND day<? GROUP BY day",previous))
            self.trace_bars=[(str(i+1) if mode=="月" else ("一","二","三","四","五","六","日")[i],daily.get((a+dt.timedelta(days=i)).isoformat(),0) if i<(b-a).days else 0,prior.get((pa+dt.timedelta(days=i)).isoformat(),0) if i<(pb-pa).days else None) for i in range(max((b-a).days,(pb-pa).days))]
        self.draw_trace_chart()
        coverage=self.db.execute("SELECT COALESCE(SUM(seconds),0) FROM usage_segments WHERE day>=? AND day<?",bounds).fetchone()[0]
        self.trace_note.set(f"时间轴覆盖 {format_time(coverage)} / 总计 {format_time(total)}；最多显示最近300段。旧版仅有日汇总；小时图只显示新版记录，无记录不等于零使用。"+(" 本期尚未结束，和上期全量对照，并非严格环比。" if partial else ""))

    def trace_export(self):
        path=filedialog.asksaveasfilename(defaultextension=".json",filetypes=[("JSON","*.json")])
        if path:
            rows=self.db.execute("SELECT day,app,seconds FROM usage ORDER BY day,app").fetchall()
            Path(path).write_text(json.dumps([{"date":d,"app":a,"seconds":round(s,1)} for d,a,s in rows],ensure_ascii=False,indent=2),encoding="utf-8")

    def trace_export_segments(self):
        path=filedialog.asksaveasfilename(defaultextension=".json",filetypes=[("JSON","*.json")])
        if not path: return
        try: day=dt.date.fromisoformat(self.trace_date.get())
        except ValueError:
            self.status.set("日期格式应为 YYYY-MM-DD"); return
        a,b=self.period_bounds(day,self.trace_mode.get())
        rows=self.db.execute("SELECT day,app,start,end,seconds FROM usage_segments WHERE day>=? AND day<? ORDER BY start",(a.isoformat(),b.isoformat()))
        Path(path).write_text(json.dumps([{"date":d,"app":app,"start":dt.datetime.fromtimestamp(s).astimezone().isoformat(timespec="seconds"),"end":dt.datetime.fromtimestamp(e).astimezone().isoformat(timespec="seconds"),"seconds":round(sec,2)} for d,app,s,e,sec in rows],ensure_ascii=False,indent=2),encoding="utf-8")
        self.status.set("已导出所选周期时间轴")

    def text_tools(self):
        p=self.page("文本整理")
        self.label(p,"手动粘贴文本，去空行、去重、排序和清理空格；不会后台读取剪贴板。")
        b=self.bar(p); self.text_input=self.output(p,14)
        self.button(b,"粘贴",self.text_paste)
        self.button(b,"去空行",lambda:self.text_transform("empty"))
        self.button(b,"去重复行",lambda:self.text_transform("unique"))
        self.button(b,"排序",lambda:self.text_transform("sort"))
        self.button(b,"去首尾空格",lambda:self.text_transform("strip"))
        self.button(b,"复制",lambda:self.copy(self.text_input.get("1.0","end-1c")))

    def text_paste(self):
        try: self.put(self.text_input,self.root.clipboard_get())
        except tk.TclError: self.status.set("剪贴板没有文本")

    def text_transform(self,kind):
        lines=self.text_input.get("1.0","end-1c").splitlines()
        if kind=="empty": lines=[s for s in lines if s.strip()]
        elif kind=="unique": lines=list(dict.fromkeys(lines))
        elif kind=="sort": lines=sorted(lines,key=str.casefold)
        elif kind=="strip": lines=[s.strip() for s in lines]
        self.put(self.text_input,"\n".join(lines))

    def file_tools(self):
        p=self.page("文件校验")
        self.label(p,"计算 SHA-256，比较两个文件内容是否完全相同（只读，不修改文件）。")
        self.button(self.bar(p),"选择文件计算",lambda:self.hash_files(False))
        self.button(self.bar(p),"选择两个文件比较",lambda:self.hash_files(True))
        self.hash_out=self.output(p)

    def hash_files(self,compare):
        paths=filedialog.askopenfilenames() if compare else (filedialog.askopenfilename(),)
        if not paths or not paths[0]: return
        if compare and len(paths)!=2:
            self.status.set("请选择两个文件"); return
        def work():
            import hashlib
            results=[]
            for p in paths:
                h=hashlib.sha256()
                with open(p,"rb") as f:
                    for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
                results.append(h.hexdigest())
            return "\n\n".join(f"{p}\n{h}" for p,h in zip(paths,results))+("\n\n"+("内容相同" if results[0]==results[1] else "内容不同") if compare else "")
        self.task("hash",work,lambda result:self.put(self.hash_out,result))

    def folder_tools(self):
        p=self.page("目录体积")
        self.label(p,"扫描选定目录下各一级文件夹和文件的逻辑大小，按体积排序；只读，跳过重解析点。")
        self.button(self.bar(p),"选择目录并扫描",self.folder_scan)
        self.folder_out=self.output(p)

    def folder_scan(self):
        path=filedialog.askdirectory()
        if not path: return
        def work():
            import stat
            errors=0
            def size(p):
                nonlocal errors
                try:
                    st=os.stat(p,follow_symlinks=False)
                    if getattr(st,"st_file_attributes",0)&0x400 or stat.S_ISLNK(st.st_mode): return 0
                    if stat.S_ISDIR(st.st_mode):
                        with os.scandir(p) as entries: return sum(size(e.path) for e in entries)
                    return st.st_size
                except OSError:
                    errors+=1; return 0
            with os.scandir(path) as entries: rows=[(size(e.path),e.name) for e in entries]
            rows.sort(reverse=True)
            return f"{path}\n合计 {sum(v for v,n in rows)/1048576:,.2f} MiB · 无法读取 {errors} 项\n\n"+"\n".join(f"{v/1048576:12,.2f} MiB  {n}" for v,n in rows)
        self.task("folder",work,lambda result:self.put(self.folder_out,result))

    def remote(self):
        p=self.page("DevMonitor")
        self.label(p,"复用 Windows OpenSSH 和 SSH config。需要已配置免交互认证；只读取远程状态。")
        b=self.bar(p)
        ttk.Label(b,text="SSH host / user@host").pack(side="left",padx=(0,8))
        self.host=self.entry(b)
        b=self.bar(p)
        self.button(b,"立即查询",self.remote_check)
        self.remote_btn=ttk.Button(b,text="启动每60秒监控",command=self.toggle_remote)
        self.remote_btn.pack(side="left")
        self.remote_out=self.output(p)
    def toggle_remote(self):
        self.remote_auto=not self.remote_auto
        self.remote_btn.configure(text="停止监控" if self.remote_auto else "启动每60秒监控")
        if self.remote_auto:self.remote_due=0
    def remote_check(self):
        host=self.host.get().strip()
        if not re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_.@:-]*",host):
            self.put(self.remote_out,"请输入有效的 SSH 配置别名或 user@host。")
            return
        cmd="uptime; echo '--- MEMORY ---'; free -h; echo '--- DISK ---'; df -h /; echo '--- TOP CPU ---'; ps -eo pid,pcpu,pmem,comm --sort=-pcpu | head -12"
        self.task("remote",lambda:command(["ssh","-o","BatchMode=yes","-o","ConnectTimeout=5","-o","StrictHostKeyChecking=yes",host,cmd],timeout=15),lambda r:self.put(self.remote_out,r))
    def git(self):
        p=self.page("GitDoctor")
        self.label(p,"只读检查 Git 对象、临时对象、worktree 和工作区。不会自动清理。")
        b=self.bar(p)
        self.gitpath=self.entry(b,str(ROOT))
        self.button(b,"选择目录",lambda:self.gitpath.set(filedialog.askdirectory() or self.gitpath.get()))
        self.button(b,"扫描",self.scan)
        self.git_out=self.output(p)
    def scan(self):
        path=self.gitpath.get()
        self.task("doctor",lambda:git_report(path),lambda r:self.put(self.git_out,r))
    def english(self):
        p=self.page("EnglishBar")
        self.label(p,"本地句库，支持导入 TXT（一行一句）。可将当前句子置顶显示；不自动访问个人仓库。")
        self.sentence=tk.StringVar()
        ttk.Label(p,textvariable=self.sentence,font=("Segoe UI",18),wraplength=660).pack(fill="x",pady=28)
        b=self.bar(p)
        self.button(b,"上一句",lambda:self.next_sentence(-1))
        self.button(b,"下一句",lambda:self.next_sentence(1))
        self.button(b,"导入 TXT",self.import_sentences)
        self.button(b,"桌面悬浮",self.float_sentence)
        self.button(b,"复制",lambda:self.copy(self.sentence.get()))
        self.next_sentence(0)
    def next_sentence(self,n):
        self.sentence_i=(self.sentence_i+n)%len(self.sentences)
        self.sentence.set(self.sentences[self.sentence_i])
    def import_sentences(self):
        f=filedialog.askopenfilename(filetypes=[("Text","*.txt")])
        if f:
            try:
                lines=[x.strip() for x in Path(f).read_text(encoding="utf-8-sig").splitlines() if x.strip()]
                if lines:
                    self.sentences=lines
                    self.sentence_i=0
                    self.next_sentence(0)
            except Exception as e:messagebox.showerror("导入失败",str(e))
    def float_sentence(self):
        w=tk.Toplevel(self.root)
        w.title("EnglishBar")
        w.configure(bg=BG)
        w.attributes("-topmost",True)
        w.geometry("580x100")
        ttk.Label(w,textvariable=self.sentence,wraplength=550,font=("Segoe UI",14),padding=10).pack(fill="both",expand=True)
        b=ttk.Frame(w);b.pack()
        self.button(b,"下一句",lambda:self.next_sentence(1))
        self.button(b,"关闭",w.destroy)
    def noise(self):
        p=self.page("NoiseWatch")
        self.label(p,"仅在明确启动后采集默认麦克风；不保存录音。读数为数字相对电平 dBFS，不是校准声压级 dB SPL。")
        b=self.bar(p)
        self.button(b,"启动麦克风",self.start_noise)
        self.button(b,"停止",self.stop_noise)
        self.noise_label=tk.StringVar(value="未启动")
        ttk.Label(p,textvariable=self.noise_label,font=("Segoe UI",24,"bold")).pack(anchor="w",pady=12)
        self.noise_canvas=tk.Canvas(p,bg=PANEL,height=180,highlightthickness=0)
        self.noise_canvas.pack(fill="both",expand=True)
    def start_noise(self):
        if self.noise_stream is not None:return
        if not messagebox.askyesno("麦克风","开始分析麦克风？不保存声音，仅在内存中计算电平及频谱。"):
            return
        try:
            import numpy as np
            import sounddevice as sd
            self.noise_generation+=1
            generation=self.noise_generation
            rate=int(sd.query_devices(kind="input")["default_samplerate"])
            def callback(indata,frames,t,status):
                if generation!=self.noise_generation:return
                try:self.noise_queue.put_nowait((generation,rate,indata[:,0].copy()))
                except queue.Full:pass
            self.noise_stream=sd.InputStream(channels=1,samplerate=rate,blocksize=2048,callback=callback)
            self.noise_stream.start()
            self.noise_label.set("采样中")
        except Exception as e:
            self.stop_noise()
            messagebox.showerror("麦克风",str(e)+"\n如缺少库，请先在总览安装可选依赖。")
    def stop_noise(self):
        self.noise_generation+=1
        s=self.noise_stream
        self.noise_stream=None
        if s is not None:
            try:s.stop();s.close()
            except Exception:pass
        if hasattr(self,"noise_label"):self.noise_label.set("已停止")
    def draw_noise(self,rate,x):
        import numpy as np
        rms=float(np.sqrt(np.mean(x*x)))
        db=20*math.log10(max(rms,1e-9))
        self.noise_label.set(f"{max(-120,db):.1f} dBFS")
        spec=np.abs(np.fft.rfft(x*np.hanning(len(x))))/max(1,len(x)/2)
        freq=np.fft.rfftfreq(len(x),1/rate)
        edges=np.geomspace(40,min(20000,rate/2),33)
        c=self.noise_canvas
        c.delete("all")
        w,h=max(1,c.winfo_width()),max(1,c.winfo_height()-20)
        for i in range(32):
            a=spec[(freq>=edges[i]) & (freq<edges[i+1])]
            v=max(-90,20*math.log10(max(float(a.max()) if a.size else 0,1e-9)))
            y=h*(v+90)/90
            c.create_rectangle(i*w/32+2,h-y,(i+1)*w/32-2,h,fill=ACCENT,outline="")
        c.create_text(8,h+10,text="40 Hz",fill=MUTED,anchor="w")
        c.create_text(w-8,h+10,text=f"{edges[-1]/1000:.0f} kHz",fill=MUTED,anchor="e")
    def hide(self):
        try:
            import pystray
            from PIL import Image,ImageDraw
            if self.tray is None:
                im=Image.new("RGB",(64,64),BG)
                d=ImageDraw.Draw(im);d.rounded_rectangle((8,8,56,56),radius=12,outline=ACCENT,width=6)
                d.line((20,24,27,43,32,31,37,43,44,24),fill=ACCENT,width=4)
                self.tray=pystray.Icon("WinKit",im,"WinKit",menu=pystray.Menu(
                    pystray.MenuItem("打开",lambda *_:self.events.put(("show",)),default=True),
                    pystray.MenuItem("退出",lambda *_:self.events.put(("close",)))))
                self.tray.run_detached()
            self.root.withdraw()
        except Exception as e:
            messagebox.showinfo("托盘","需要可选托盘依赖。可以先最小化窗口。\n"+str(e))
    def tick(self):
        if self.closing:return
        try:
            while True:
                try:event=self.events.get_nowait()
                except queue.Empty:break
                if event[0]=="job":
                    _,key,done,result=event
                    self.jobs.discard(key)
                    done(result)
                elif event[0]=="show":
                    self.root.deiconify();self.root.lift()
                elif event[0]=="close":
                    self.close();return
            now=time.monotonic()
            if self.trace and now-self.trace_last>=2:
                delta=now-self.trace_last
                self.trace_last=now
                name=foreground() if delta<5 else None
                self.trace_record(name,delta)
                if now-self.trace_flush>=15:
                    self.db.commit();self.trace_flush=now
                    if self.tabs.select()==str(self.trace_page): self.trace_view()
            if self.net_auto and now>=self.net_due:
                self.net_due=now+60;self.net_check()
            if self.remote_auto and now>=self.remote_due:
                self.remote_due=now+60;self.remote_check()
            if self.child:
                self.eye_status.set("EyeBreak：运行中" if self.child.poll() is None else "EyeBreak：已退出")
            if self.noise_stream is not None:
                latest=None
                while True:
                    try:latest=self.noise_queue.get_nowait()
                    except queue.Empty:break
                if latest and latest[0]==self.noise_generation:self.draw_noise(latest[1],latest[2])
        except Exception as e:
            self.status.set(str(e))
            with (DATA/"error.log").open("a",encoding="utf-8") as f:
                import traceback
                f.write(traceback.format_exc()+"\n")
        finally:
            if not self.closing:self.root.after(150,self.tick)
    def close(self):
        if self.closing:return
        if self.jobs and not messagebox.askyesno("退出","仍有后台操作正在执行，建议等待完成。确认退出？"):
            return
        self.closing=True
        self.stop_noise()
        self.db.commit();self.db.close()
        if self.tray:
            try:self.tray.stop()
            except Exception:pass
        self.root.destroy()

if __name__=="__main__":
    root=tk.Tk()
    if not WIN:
        root.withdraw()
        messagebox.showerror("WinKit","请在 Windows 10/11 运行。")
        root.destroy()
    else:
        App(root)
        root.mainloop()
