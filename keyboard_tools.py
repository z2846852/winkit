"""WinKit keyboard utilities: bounded cleaning, opt-in testing, registered hotkeys."""
import ctypes as C
from ctypes import wintypes as W
import json
import math
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

MODS={"ALT":1,"CTRL":2,"SHIFT":4,"WIN":8}
KEYS={**{chr(i):i for i in range(65,91)},**{str(i):48+i for i in range(10)},**{"F"+str(i):111+i for i in range(1,25)}}
MOD_VK=((2,0x11),(1,0x12),(4,0x10),(8,0x5B))
SIDES=((0xA2,"左 Ctrl"),(0xA3,"右 Ctrl"),(0xA4,"左 Alt"),(0xA5,"右 Alt"),(0xA0,"左 Shift"),(0xA1,"右 Shift"),(0x5B,"左 Win"),(0x5C,"右 Win"))
ACTIONS=("跳过护眼","打开 WinKit","暂停/继续护眼","清洁键盘 60 秒","解除键盘锁定","转发其他热键")

def parse_combo(value):
    parts=[p.strip().upper() for p in value.split("+")]
    if len(parts)<2 or parts[-1] not in KEYS or any(p not in MODS for p in parts[:-1]) or len(set(parts[:-1]))!=len(parts)-1:
        raise ValueError("格式：Ctrl+Alt+K / Ctrl+Shift+F8；须有修饰键，主键为 A-Z、0-9、F1-F24")
    mask=sum(MODS[p] for p in parts[:-1])
    return mask,KEYS[parts[-1]]

def canonical(combo):
    mask,vk=parse_combo(combo)
    name=next(k for k,v in KEYS.items() if v==vk)
    return "+".join([p.title() for p in ("CTRL","ALT","SHIFT","WIN") if mask&MODS[p]]+[name])

def bind(dll,name,restype,*args):
    f=getattr(dll,name); f.restype=restype; f.argtypes=args; return f

class Cleaner:
    """Independent fail-open hook thread. The hook never reads key data."""
    def __init__(self):
        self.stop_event=threading.Event(); self.ready=threading.Event()
        self.thread=None; self.deadline=0; self.error=None
    def start(self,seconds):
        if self.thread and self.thread.is_alive(): return False
        self.stop_event.clear(); self.ready.clear(); self.error=None
        self.deadline=time.monotonic()+max(1,min(120,int(seconds)))
        self.thread=threading.Thread(target=self.run,daemon=True,name="WinKitKeyboardClean")
        self.thread.start()
        return True
    def stop(self):
        self.stop_event.set(); self.deadline=0
    def remaining(self):
        return max(0,math.ceil(self.deadline-time.monotonic())) if not self.stop_event.is_set() else 0
    def run(self):
        hook=None
        try:
            u=C.WinDLL("user32",use_last_error=True); k=C.WinDLL("kernel32",use_last_error=True)
            result=C.c_ssize_t
            HOOKPROC=C.WINFUNCTYPE(result,C.c_int,W.WPARAM,W.LPARAM)
            next_hook=bind(u,"CallNextHookEx",result,W.HANDLE,C.c_int,W.WPARAM,W.LPARAM)
            @HOOKPROC
            def proc(code,wp,lp):
                if code>=0 and not self.stop_event.is_set() and time.monotonic()<self.deadline: return 1
                return next_hook(None,code,wp,lp)
            instance=bind(k,"GetModuleHandleW",W.HMODULE,W.LPCWSTR)(None)
            hook=bind(u,"SetWindowsHookExW",W.HANDLE,C.c_int,HOOKPROC,W.HINSTANCE,W.DWORD)(13,proc,instance,0)
            if not hook: raise C.WinError(C.get_last_error())
            self.ready.set()
            peek=bind(u,"PeekMessageW",W.BOOL,C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT,W.UINT)
            dispatch=bind(u,"DispatchMessageW",result,C.POINTER(W.MSG))
            msg=W.MSG()
            while not self.stop_event.is_set() and time.monotonic()<self.deadline:
                while peek(C.byref(msg),None,0,0,1):
                    dispatch(C.byref(msg))
                self.stop_event.wait(0.01)
        except Exception as exc: self.error=str(exc)
        finally:
            if hook: bind(u,"UnhookWindowsHookEx",W.BOOL,W.HANDLE)(hook)
            self.deadline=0; self.ready.set()

class KeyboardTools:
    def __init__(self,app,header,data):
        self.app=app; self.root=app.root; self.path=data/"hotkeys.json"
        self.u=C.WinDLL("user32",use_last_error=True); self.k=C.WinDLL("kernel32",use_last_error=True)
        self.key_state=bind(self.u,"GetAsyncKeyState",C.c_short,C.c_int)
        self.foreground=bind(self.u,"GetForegroundWindow",W.HWND)
        self.register=bind(self.u,"RegisterHotKey",W.BOOL,W.HWND,C.c_int,W.UINT,W.UINT)
        self.unregister=bind(self.u,"UnregisterHotKey",W.BOOL,W.HWND,C.c_int)
        self.cleaner=Cleaner(); self.bindings=[]; self.registered={}; self.pending=None; self.closed=False
        self.message_ids=[]; self.page_open=False; self.next_id=1; self.hwnd=None; self.native_name=None
        self.status=tk.StringVar(value="键盘正常")
        bar=ttk.Frame(self.root,padding=(14,0,14,5)); bar.pack(fill="x",before=app.body)
        self.seconds=tk.StringVar(value="60")
        ttk.Label(bar,text="键盘清洁").pack(side="left")
        ttk.Combobox(bar,textvariable=self.seconds,values=("30","60","120"),width=4,state="readonly").pack(side="left",padx=4)
        ttk.Button(bar,text="开始",command=lambda:self.start_clean(int(self.seconds.get()))).pack(side="left")
        ttk.Button(bar,text="解除",command=self.stop_clean).pack(side="left",padx=4)
        ttk.Label(bar,textvariable=self.status).pack(side="left",padx=5)
        ttk.Button(bar,text="热键 / 检测",command=self.toggle_page).pack(side="right")
        self.page=ttk.Frame(self.root,padding=12)
        self.make_page()
        try:
            self.make_native()
            self.load()
        except Exception as exc: self.feedback.set("热键初始化失败："+str(exc))
        self.root.after(80,self.tick)
    def make_native(self):
        e=self.app.eye_module
        self.instance=bind(self.k,"GetModuleHandleW",W.HMODULE,W.LPCWSTR)(None)
        self.native_name="WinKitHotkeys_"+str(self.k.GetCurrentProcessId())
        self.defproc=bind(self.u,"DefWindowProcW",e.LRESULT,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
        self.proc=e.WNDPROC(self.wndproc)
        wc=e.WNDCLASS(); wc.lpfnWndProc=self.proc; wc.hInstance=self.instance; wc.lpszClassName=self.native_name
        if not bind(self.u,"RegisterClassW",W.ATOM,C.POINTER(e.WNDCLASS))(C.byref(wc)): raise C.WinError(C.get_last_error())
        self.hwnd=e.create_window(0,self.native_name,"",0,0,0,0,0,None,None,self.instance,None)
        if not self.hwnd: raise C.WinError(C.get_last_error())
    def wndproc(self,hwnd,msg,wp,lp):
        if msg==0x0312:
            self.message_ids.append(int(wp)); return 0
        return self.defproc(hwnd,msg,wp,lp)
    def make_page(self):
        p=self.page
        ttk.Button(p,text="返回 Eye / Time",command=self.hide_page).pack(anchor="w")
        ttk.Label(p,text="全局热键与键盘检测",font=("Segoe UI",17,"bold")).pack(anchor="w",pady=8)
        ttk.Label(p,text="点击下方测试框，再按键；左右修饰键独立显示。不保存按键历史。").pack(anchor="w")
        self.detector=tk.Entry(p,readonlybackground="#293345",fg="#e4e9f0",bg="#293345")
        self.detector.insert(0,"点击这里，按下要测试的键"); self.detector.configure(state="readonly")
        self.detector.pack(fill="x",pady=4)
        self.last_key=tk.StringVar(value="尚未检测")
        self.detector.bind("<KeyPress>",self.detect_key)
        self.detector.bind("<FocusOut>",lambda _e:self.pressed.set("测试框未聚焦"))
        ttk.Label(p,textvariable=self.last_key).pack(anchor="w")
        self.pressed=tk.StringVar(value="测试框未聚焦")
        ttk.Label(p,textvariable=self.pressed).pack(anchor="w")
        row=ttk.Frame(p); row.pack(fill="x",pady=10)
        self.source=tk.StringVar(value="Ctrl+Alt+K")
        ttk.Entry(row,textvariable=self.source,width=19).pack(side="left")
        ttk.Button(row,text="检测占用",command=self.probe).pack(side="left",padx=3)
        self.action=tk.StringVar(value=ACTIONS[0])
        ttk.Combobox(row,textvariable=self.action,values=ACTIONS,state="readonly",width=19).pack(side="left",padx=3)
        self.target=tk.StringVar(value="")
        ttk.Entry(row,textvariable=self.target,width=19).pack(side="left")
        ttk.Button(row,text="新增/更新",command=self.add).pack(side="left",padx=3)
        row.pack_configure(fill="x")
        ttk.Label(p,text="左框：触发组合；右框：仅转发时填写目标组合，例如 Ctrl+Shift+S。").pack(anchor="w")
        self.feedback=tk.StringVar(value="只能检测组合是否可注册，无法枚举其他程序的热键或识别占用者。")
        ttk.Label(p,textvariable=self.feedback,wraplength=780).pack(anchor="w",pady=5)
        self.table=ttk.Treeview(p,columns=("source","action","target","state"),show="headings",height=8,selectmode="browse")
        for key,label,width in (("source","全局热键",150),("action","操作",180),("target","转发目标",150),("state","注册状态",180)):
            self.table.heading(key,text=label); self.table.column(key,width=width)
        self.table.pack(fill="both",expand=True)
        self.table.bind("<<TreeviewSelect>>",self.select)
        buttons=ttk.Frame(p); buttons.pack(fill="x",pady=5)
        ttk.Button(buttons,text="删除选中绑定",command=self.remove).pack(side="left")
        ttk.Button(buttons,text="重试未注册热键",command=self.retry).pack(side="left",padx=6)
    def toggle_page(self):
        if self.page_open: self.hide_page(); return
        self.page_open=True; self.app.body.pack_forget()
        self.root.minsize(850,480)
        if self.root.winfo_height()<480: self.root.geometry("900x520")
        self.page.pack(fill="both",expand=True)
    def hide_page(self):
        if not self.page_open: return
        self.page_open=False; self.page.pack_forget(); self.app.body.pack(fill="both",expand=True)
        self.app.layout_panels()
    def detect_key(self,event):
        held=[name for code,name in SIDES if self.key_state(code)&0x8000]
        self.last_key.set("检测到： "+" + ".join(held+[event.keysym])+" · VK "+hex(event.keycode))
        return "break"
    def select(self,_event=None):
        selected=self.table.selection()
        if selected:
            combo,action,target,_=self.table.item(selected[0],"values")
            self.source.set(combo); self.action.set(action); self.target.set(target)
    def check(self,combo):
        if not self.hwnd: return False,"热键服务不可用"
        mask,vk=parse_combo(combo); C.set_last_error(0)
        ok=self.register(self.hwnd,0x7FFE,mask|0x4000,vk)
        if ok: self.unregister(self.hwnd,0x7FFE); return True,"可注册（此刻）"
        error=C.get_last_error()
        return False,("已占用 / 冲突（1409）" if error==1409 else "无法注册，系统错误 "+str(error))
    def probe(self):
        try:
            combo=canonical(self.source.get())
            if combo in self.registered: self.feedback.set(combo+"：WinKit 已注册"); return
            _,result=self.check(combo); self.feedback.set(combo+"："+result+"；无法确定外部占用者")
        except ValueError as exc: self.feedback.set(str(exc))
    def install(self,entry):
        combo=entry["source"]
        if not self.hwnd: return "服务不可用"
        mask,vk=parse_combo(combo); ident=self.next_id; self.next_id+=1
        if ident>=0x7FFE: return "请重启 WinKit 后重试"
        C.set_last_error(0)
        if self.register(self.hwnd,ident,mask|0x4000,vk):
            self.registered[combo]=ident; return "已注册"
        return "注册失败："+str(C.get_last_error())
    def load(self):
        if self.path.exists():
            raw=json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw,list): raise ValueError("热键配置格式错误")
            for x in raw:
                if not isinstance(x,dict) or x.get("action") not in ACTIONS: continue
                try:
                    source=canonical(x["source"]); target=canonical(x["target"]) if x["action"]==ACTIONS[-1] else ""
                except (ValueError,KeyError,AttributeError): continue
                if any(r["source"]==source for r in self.bindings) or target==source: continue
                self.bindings.append({"source":source,"action":x["action"],"target":target})
        sources={x["source"] for x in self.bindings}
        for x in self.bindings:
            x["state"]="转发冲突，需重新配置" if x["target"] in sources else self.install(x)
        self.refresh()
    def save(self):
        tmp=self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps([{k:v for k,v in x.items() if k!="state"} for x in self.bindings],ensure_ascii=False,indent=2),encoding="utf-8")
        tmp.replace(self.path)
    def refresh(self):
        self.table.delete(*self.table.get_children())
        for i,x in enumerate(self.bindings): self.table.insert("","end",iid=str(i),values=(x["source"],x["action"],x["target"],x.get("state","")))
    def add(self):
        try:
            source=canonical(self.source.get()); action=self.action.get()
            target=canonical(self.target.get()) if action==ACTIONS[-1] else ""
            if target==source or (target and any(x["source"]==target for x in self.bindings)) or any(x["target"]==source for x in self.bindings):
                raise ValueError("转发目标不得是 WinKit 已绑定的触发组合，避免循环")
            entry={"source":source,"action":action,"target":target}
            old=next((x for x in self.bindings if x["source"]==source),None)
            if source in self.registered: entry["state"]="已注册"
            else:
                entry["state"]=self.install(entry)
                if entry["state"]!="已注册": self.feedback.set(entry["state"]); return
            if old: self.bindings[self.bindings.index(old)]=entry
            else: self.bindings.append(entry)
            self.save(); self.refresh(); self.feedback.set(source+"：已绑定")
        except (ValueError,OSError) as exc: self.feedback.set(str(exc))
    def retry(self):
        sources={x["source"] for x in self.bindings}
        for entry in self.bindings:
            if entry["source"] not in self.registered and entry["target"] not in sources:
                entry["state"]=self.install(entry)
        self.refresh()
    def remove(self):
        selected=self.table.selection()
        if not selected: return
        entry=self.bindings.pop(int(selected[0])); ident=self.registered.pop(entry["source"],None)
        if ident is not None: self.unregister(self.hwnd,ident)
        try: self.save()
        except OSError as exc: self.feedback.set(str(exc))
        self.refresh()
    def start_clean(self,seconds):
        if self.cleaner.start(seconds):
            self.pending=None; self.message_ids.clear()
            self.app.eye.skip(); self.status.set("正在锁定键盘…")
    def stop_clean(self):
        self.cleaner.stop(); self.cleaner.error=None; self.status.set("键盘正常")
    def execute(self,entry):
        action=entry["action"]
        if action==ACTIONS[0]: self.app.eye.skip()
        elif action==ACTIONS[1]: self.app.eye.open_settings()
        elif action==ACTIONS[2]: self.app.eye.toggle_pause()
        elif action==ACTIONS[3]: self.start_clean(60)
        elif action==ACTIONS[4]: self.stop_clean()
        elif action==ACTIONS[5]:
            # Only forward after the user's physical modifier/primary keys release.
            self.pending=(entry["source"],entry["target"],time.monotonic()+2,self.foreground())
    def send_combo(self,target):
        mask,vk=parse_combo(target)
        class KEYBDINPUT(C.Structure):
            _fields_=[("wVk",W.WORD),("wScan",W.WORD),("dwFlags",W.DWORD),("time",W.DWORD),("extra",C.c_size_t)]
        class MOUSEINPUT(C.Structure):
            _fields_=[("dx",W.LONG),("dy",W.LONG),("mouseData",W.DWORD),("dwFlags",W.DWORD),("time",W.DWORD),("extra",C.c_size_t)]
        class HARDWAREINPUT(C.Structure):
            _fields_=[("uMsg",W.DWORD),("wParamL",W.WORD),("wParamH",W.WORD)]
        class UNION(C.Union):
            _fields_=[("ki",KEYBDINPUT),("mi",MOUSEINPUT),("hi",HARDWAREINPUT)]
        class INPUT(C.Structure):
            _fields_=[("type",W.DWORD),("data",UNION)]
        keys=[key for flag,key in MOD_VK if mask&flag]+[vk]
        events=[(key,0) for key in keys]+[(key,2) for key in reversed(keys)]
        arr=(INPUT*len(events))()
        for i,(key,flags) in enumerate(events):
            arr[i].type=1; arr[i].data.ki=KEYBDINPUT(key,0,flags|(1 if key==0x5B else 0),0,0)
        send=bind(self.u,"SendInput",W.UINT,W.UINT,C.POINTER(INPUT),C.c_int)
        if send(len(arr),arr,C.sizeof(INPUT))!=len(arr): self.feedback.set("转发未完整发送（可能是权限限制）")
    def tick(self):
        if self.closed: return
        try:
            remain=self.cleaner.remaining()
            self.app.eye.tray.clean_remaining=remain
            if self.cleaner.error: self.status.set("锁定失败："+self.cleaner.error)
            elif remain: self.status.set("键盘清洁 "+str(remain)+" 秒")
            else: self.status.set("键盘正常")
            ids,self.message_ids=self.message_ids,[]
            if not remain:
                for ident in ids:
                    combo=next((s for s,i in self.registered.items() if i==ident),None)
                    entry=next((x for x in self.bindings if x["source"]==combo),None)
                    if entry and not self.cleaner.remaining(): self.execute(entry)
                if self.pending and not self.cleaner.remaining():
                    source,target,deadline,window=self.pending
                    if time.monotonic()>deadline or not window or window!=self.foreground(): self.pending=None
                    elif not any(self.key_state(k)&0x8000 for k,_ in SIDES) and not (self.key_state(parse_combo(source)[1])&0x8000) and not (self.key_state(parse_combo(target)[1])&0x8000):
                        self.pending=None; self.send_combo(target)
            if self.page_open and self.root.focus_get()==self.detector:
                held=[name for code,name in SIDES if self.key_state(code)&0x8000]
                self.pressed.set("当前修饰键："+(" + ".join(held) if held else "无"))
        except Exception as exc: self.feedback.set("键盘工具异常："+str(exc))
        finally:
            if not self.closed: self.root.after(80,self.tick)
    def close(self):
        self.closed=True; self.stop_clean()
        if self.cleaner.thread: self.cleaner.thread.join(timeout=0.4)
        for ident in self.registered.values(): self.unregister(self.hwnd,ident)
        if self.hwnd: self.app.eye_module.destroy_window(self.hwnd)
        if self.native_name:
            bind(self.u,"UnregisterClassW",W.BOOL,W.LPCWSTR,W.HINSTANCE)(self.native_name,self.instance)
