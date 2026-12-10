# -*- coding: utf-8 -*-
"""EyeBreak for Windows. Python 3.8+; standard library only."""
import ctypes as C
from ctypes import wintypes as W
import json, os, sys, time, traceback, math, threading, queue, faulthandler
from pathlib import Path
from datetime import datetime
from collections import Counter
import uuid
import tkinter as tk
from tkinter import ttk, colorchooser, messagebox

APP = 'WinKit'
BASE = Path(__file__).resolve().parent
CONFIG = BASE / 'EyeBreak.json'
EVENTS = BASE / 'EyeBreak-events.jsonl'
LOCK_RESET_SEC = 180
DEFAULT = dict(opacity=65, width=32, coverage=100, inset=0, softness=88, breath_sec=5, breath_depth=65,
               look_color='#719b80', blink_color='#7290b6', long_color='#a08ab5',
               look_min=20, look_sec=20, blink_min=30, blink_sec=15,
               long_min=60, long_sec=120, idle_sec=180, long_enabled=True,
               blink_enabled=True, all_monitors=True)
KINDS = ('look','blink','long')
NAMES = {'look':'远眺','blink':'眨眼 / 闭目','long':'起身休息'}
if sys.platform != 'win32':
    raise SystemExit('EyeBreak requires Windows.')
u = C.WinDLL('user32', use_last_error=True)
k = C.WinDLL('kernel32', use_last_error=True)
shell = C.WinDLL('shell32', use_last_error=True)
# Pointer-sized Win32 types, including 64-bit HWND and window procedures.
LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

def bind(dll, name, restype, *args):
    f = getattr(dll, name); f.restype = restype; f.argtypes = args; return f
try:
    bind(u,'SetProcessDpiAwarenessContext',W.BOOL,C.c_void_p)(C.c_void_p(-4))
except Exception:
    try: u.SetProcessDPIAware()
    except Exception: pass
get_ancestor = bind(u,'GetAncestor',W.HWND,W.HWND,W.UINT)
get_long = bind(u,'GetWindowLongW',C.c_long,W.HWND,C.c_int)
set_long = bind(u,'SetWindowLongW',C.c_long,W.HWND,C.c_int,C.c_long)
set_pos = bind(u,'SetWindowPos',W.BOOL,W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT)
show_window = bind(u,'ShowWindow',W.BOOL,W.HWND,C.c_int)
get_foreground = bind(u,'GetForegroundWindow',W.HWND)
monitor_from_window = bind(u,'MonitorFromWindow',W.HMONITOR,W.HWND,W.DWORD)
class MONITORINFO(C.Structure):
    _fields_=[('cbSize',W.DWORD),('rcMonitor',W.RECT),('rcWork',W.RECT),('dwFlags',W.DWORD)]
get_monitor_info=bind(u,'GetMonitorInfoW',W.BOOL,W.HMONITOR,C.POINTER(MONITORINFO))
def reminder_workarea():
    info=MONITORINFO(); info.cbSize=C.sizeof(info)
    monitor=monitor_from_window(get_foreground(),2)
    if monitor and get_monitor_info(monitor,C.byref(info)):
        r=info.rcWork
        return r.left,r.top,r.right,r.bottom
    rect=W.RECT()
    spi=bind(u,'SystemParametersInfoW',W.BOOL,W.UINT,W.UINT,C.c_void_p,W.UINT)
    if spi(0x0030,0,C.byref(rect),0):
        return rect.left,rect.top,rect.right,rect.bottom
    return None
class LASTINPUTINFO(C.Structure):
    _fields_ = [('cbSize',W.UINT),('dwTime',W.DWORD)]
get_last_input = bind(u,'GetLastInputInfo',W.BOOL,C.POINTER(LASTINPUTINFO))
get_tick = bind(k,'GetTickCount',W.DWORD)
def idle_seconds():
    li = LASTINPUTINFO(C.sizeof(LASTINPUTINFO),0)
    return ((get_tick()-li.dwTime)&0xffffffff)/1000 if get_last_input(C.byref(li)) else 0
# Query input desktop: locked/logon desktops are not accessible with this access.
open_desktop = bind(u,'OpenInputDesktop',W.HANDLE,W.DWORD,W.BOOL,W.DWORD)
close_desktop = bind(u,'CloseDesktop',W.BOOL,W.HANDLE)
def desktop_available():
    desk=open_desktop(0,False,0x0100)
    if not desk: return False
    close_desktop(desk); return True
MONPROC = C.WINFUNCTYPE(W.BOOL,W.HMONITOR,W.HDC,C.POINTER(W.RECT),W.LPARAM)
enum_monitors = bind(u,'EnumDisplayMonitors',W.BOOL,W.HDC,C.POINTER(W.RECT),MONPROC,W.LPARAM)
def monitors(all_monitors):
    found=[]
    @MONPROC
    def cb(hmon, hdc, rect, data):
        r=rect.contents; found.append((hmon,(r.left,r.top,r.right,r.bottom))); return True
    enum_monitors(None,None,cb,0)
    if not all_monitors:
        h=monitor_from_window(get_foreground(),2)
        selected=[r for m,r in found if m==h]
        if selected: return selected
    return [r for m,r in found]

def load_config():
    d=DEFAULT.copy()
    try:
        x=json.loads(CONFIG.read_text(encoding='utf-8'))
        for key, val in DEFAULT.items():
            if key in x and type(x[key]) is type(val): d[key]=x[key]
    except (OSError, ValueError, TypeError): pass
    for key,lo,hi in [('opacity',5,100),('width',2,120),('softness',10,100),('breath_sec',2,12),('breath_depth',0,90),('coverage',10,100),('inset',0,100),('idle_sec',0,3600)]+[(q+s,1,180 if s=='_min' else 600) for q in KINDS for s in ('_min','_sec')]:
        d[key]=max(lo,min(hi,d[key]))
    for q in KINDS:
        c=d[q+'_color']
        if len(c)!=7 or c[0]!='#' or any(a not in '0123456789abcdefABCDEF' for a in c[1:]): d[q+'_color']=DEFAULT[q+'_color']
    return d

# Native layered windows: premultiplied BGRA per-pixel transparency, with
# cached DIBs. Only SourceConstantAlpha changes on each animation frame.
gdi=C.WinDLL('gdi32',use_last_error=True)
class BITMAPINFOHEADER(C.Structure):
    _fields_=[('biSize',W.DWORD),('biWidth',W.LONG),('biHeight',W.LONG),('biPlanes',W.WORD),('biBitCount',W.WORD),('biCompression',W.DWORD),('biSizeImage',W.DWORD),('biXPelsPerMeter',W.LONG),('biYPelsPerMeter',W.LONG),('biClrUsed',W.DWORD),('biClrImportant',W.DWORD)]
class BITMAPINFO(C.Structure):
    _fields_=[('bmiHeader',BITMAPINFOHEADER),('bmiColors',W.DWORD*1)]
class SIZE(C.Structure):
    _fields_=[('cx',W.LONG),('cy',W.LONG)]
class BLEND(C.Structure):
    _fields_=[('BlendOp',C.c_ubyte),('BlendFlags',C.c_ubyte),('SourceConstantAlpha',C.c_ubyte),('AlphaFormat',C.c_ubyte)]
create_window=bind(u,'CreateWindowExW',W.HWND,W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p)
destroy_window=bind(u,'DestroyWindow',W.BOOL,W.HWND)
create_dc=bind(gdi,'CreateCompatibleDC',W.HDC,W.HDC)
delete_dc=bind(gdi,'DeleteDC',W.BOOL,W.HDC)
create_dib=bind(gdi,'CreateDIBSection',W.HANDLE,W.HDC,C.POINTER(BITMAPINFO),W.UINT,C.POINTER(C.c_void_p),W.HANDLE,W.DWORD)
select_obj=bind(gdi,'SelectObject',W.HANDLE,W.HDC,W.HANDLE)
delete_obj=bind(gdi,'DeleteObject',W.BOOL,W.HANDLE)
update_layered=bind(u,'UpdateLayeredWindow',W.BOOL,W.HWND,W.HDC,C.POINTER(W.POINT),C.POINTER(SIZE),W.HDC,C.POINTER(W.POINT),W.DWORD,C.POINTER(BLEND),W.DWORD)

def smooth(x):
    x=max(0.0,min(1.0,x)); return x*x*(3-2*x)

def edge_pixels(w,h,side,color,thick,full,softness):
    r,g,b=(int(color[i:i+2],16) for i in (1,3,5))
    # Opaque core near the outside edge, smooth transparent inner falloff.
    # A full screen border joins the perpendicular strips at the corners.
    fade=max(1,round(thick*softness/100)); core=thick-fade
    profile=[round(255*(1-smooth((d-core)/max(1,fade-1)))) for d in range(thick)]
    palette=[bytes((b*a//255,g*a//255,r*a//255,a)) for a in range(256)]
    horizontal=side in ('top','bottom'); span=w if horizontal else h
    taper=min(thick*2,max(1,span//5))
    ends=[1.0 if full else smooth(min(i,span-1-i)/taper) for i in range(span)]
    data=bytearray()
    if horizontal:
        for y in range(h):
            a=profile[y if side=='top' else h-1-y]
            if full:
                n=min(thick,w//2)
                left=b''.join(palette[max(a,profile[x])] for x in range(n))
                data.extend(left+palette[a]*(w-2*n)+b''.join(palette[max(a,profile[x])] for x in range(n-1,-1,-1)))
            else: data.extend(b''.join(palette[round(a*f)] for f in ends))
    else:
        line=profile if side=='left' else profile[::-1]
        if full: data.extend(b''.join(palette[a] for a in line)*h)
        else:
            for f in ends: data.extend(b''.join(palette[round(a*f)] for a in line))
    return data

class Edge:
    def __init__(self,x,y,w,h,side,color,thick,full,softness):
        self.hwnd=self.dc=self.bmp=self.old=None
        self.point=W.POINT(x,y); self.size=SIZE(w,h); self.source=W.POINT(0,0)
        try:
            self.hwnd=create_window(0x80000|0x20|0x08000000|0x80|0x8,'STATIC','',0x80000000,x,y,w,h,None,None,None,None)
            if not self.hwnd: raise C.WinError(C.get_last_error())
            self.dc=create_dc(None)
            if not self.dc: raise C.WinError(C.get_last_error())
            bi=BITMAPINFO(); bi.bmiHeader=BITMAPINFOHEADER(C.sizeof(BITMAPINFOHEADER),w,-h,1,32,0,w*h*4,0,0,0,0)
            ptr=C.c_void_p(); self.bmp=create_dib(self.dc,C.byref(bi),0,C.byref(ptr),None,0)
            if not self.bmp or not ptr: raise C.WinError(C.get_last_error())
            self.old=select_obj(self.dc,self.bmp)
            if not self.old: raise C.WinError(C.get_last_error())
            data=edge_pixels(w,h,side,color,thick,full,softness)
            C.memmove(ptr,(C.c_ubyte*len(data)).from_buffer(data),len(data))
            self.paint(0); show_window(self.hwnd,4) # SW_SHOWNOACTIVATE
            set_pos(self.hwnd,C.c_void_p(-1),x,y,w,h,0x0010|0x0040)
        except Exception:
            self.close(); raise
    def paint(self,alpha):
        blend=BLEND(0,0,alpha,1)
        if not update_layered(self.hwnd,None,C.byref(self.point),C.byref(self.size),self.dc,C.byref(self.source),0,C.byref(blend),2):
            raise C.WinError(C.get_last_error())
    def close(self):
        if self.hwnd: destroy_window(self.hwnd); self.hwnd=None
        if self.dc and self.old: select_obj(self.dc,self.old); self.old=None
        if self.bmp: delete_obj(self.bmp); self.bmp=None
        if self.dc: delete_dc(self.dc); self.dc=None

class Overlay:
    def __init__(self,root): self.root=root; self.windows=[]; self.signature=None; self.started=0; self.last_alpha=-1; self.screen_cache=[]; self.screen_time=0; self.screen_mode=None
    def hide(self):
        for e in self.windows: e.close()
        self.windows=[]; self.signature=None; self.last_alpha=-1
    def show(self,cfg,kind,remaining):
        now=time.monotonic()
        if now-self.screen_time>1 or self.screen_mode!=cfg['all_monitors']:
            self.screen_cache=monitors(cfg['all_monitors']); self.screen_time=now; self.screen_mode=cfg['all_monitors']
        screens=self.screen_cache
        sig=(tuple(screens),kind,*(cfg[x] for x in ('width','coverage','inset','softness',kind+'_color')))
        if sig!=self.signature:
            self.hide(); self.signature=sig; self.started=now
            try:
                for l,t,r,b in screens:
                    inset=min(cfg['inset'],(r-l)//4,(b-t)//4); l+=inset; t+=inset; r-=inset; b-=inset
                    w,h=r-l,b-t; thick=min(cfg['width'],w//4,h//4); full=cfg['coverage']==100
                    cw=max(1,round(w*cfg['coverage']/100)); ch=max(1,round(h*cfg['coverage']/100)); x=l+(w-cw)//2; y=t+(h-ch)//2
                    sy=max(y,t+thick); ey=min(y+ch,b-thick)
                    rects=[(x,t,cw,thick,'top'),(x,b-thick,cw,thick,'bottom')]
                    if ey>sy: rects += [(l,sy,thick,ey-sy,'left'),(r-thick,sy,thick,ey-sy,'right')]
                    for xx,yy,ww,hh,side in rects: self.windows.append(Edge(xx,yy,ww,hh,side,cfg[kind+'_color'],thick,full,cfg['softness']))
            except Exception:
                self.hide(); raise
        # Slow sinusoidal breathing, a soft entrance/exit, no flashing.
        period=cfg['breath_sec']; phase=(1-math.cos(2*math.pi*(now-self.started)/period))/2
        depth=cfg['breath_depth']/100; envelope=min(smooth((now-self.started)/0.65),smooth(remaining/0.65))
        alpha=round(255*cfg['opacity']/100*(1-depth+depth*phase)*envelope)
        if alpha!=self.last_alpha:
            for e in self.windows: e.paint(alpha)
            self.last_alpha=alpha

# Native notification-area icon; no additional modules required.
class WNDCLASS(C.Structure):
    _fields_=[('style',W.UINT),('lpfnWndProc',WNDPROC),('cbClsExtra',C.c_int),('cbWndExtra',C.c_int),('hInstance',W.HINSTANCE),('hIcon',W.HICON),('hCursor',W.HANDLE),('hbrBackground',W.HBRUSH),('lpszMenuName',W.LPCWSTR),('lpszClassName',W.LPCWSTR)]
class ReminderChip:
    """Independent Win32 popup; never owned by the hidden Tk dashboard."""
    def __init__(self, dismiss):
        self.dismiss=dismiss; self.hwnd=None; self.label=None; self.button=None
        self.instance=bind(k,'GetModuleHandleW',W.HMODULE,W.LPCWSTR)(None)
        self.name='WinKitReminder_'+str(os.getpid())
        self.proc=WNDPROC(self.wndproc)
        self.defproc=bind(u,'DefWindowProcW',LRESULT,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
        wc=WNDCLASS(); wc.lpfnWndProc=self.proc; wc.hInstance=self.instance
        wc.lpszClassName=self.name; wc.hbrBackground=C.cast(C.c_void_p(16),W.HBRUSH)
        if not bind(u,'RegisterClassW',W.ATOM,C.POINTER(WNDCLASS))(C.byref(wc)):
            raise C.WinError(C.get_last_error())
    def wndproc(self,hwnd,msg,wp,lp):
        if msg==0x0021: return 3  # MA_NOACTIVATE
        if msg==0x0111 and (wp&0xffff)==1:
            self.dismiss(); return 0
        if msg in (0x0010,0x0202):
            self.dismiss(); return 0
        return self.defproc(hwnd,msg,wp,lp)
    def show(self,value):
        if not self.hwnd:
            self.hwnd=create_window(0x08000000|0x80|0x8,self.name,'',0x80000000,0,0,110,30,None,None,self.instance,None)
            if not self.hwnd: raise C.WinError(C.get_last_error())
            self.label=create_window(0,'STATIC',value,0x50000201,0,0,78,30,self.hwnd,None,self.instance,None)
            self.button=create_window(0,'BUTTON','×',0x50000000,78,0,32,30,self.hwnd,C.c_void_p(1),self.instance,None)
            if not self.label or not self.button:
                self.hide(); raise C.WinError(C.get_last_error())
            self.value=value
        if value!=self.value:
            bind(u,'SetWindowTextW',W.BOOL,W.HWND,W.LPCWSTR)(self.label,value); self.value=value
        area=reminder_workarea()
        if area is None: area=(0,0,u.GetSystemMetrics(0),u.GetSystemMetrics(1))
        l,t,r,b=area
        # Position using physical monitor coordinates; keep above the overlay even
        # when it has just recreated its topmost layered windows.
        if not set_pos(self.hwnd,C.c_void_p(-1),max(l,r-122),max(t,b-42),110,30,0x0010|0x0040):
            raise C.WinError(C.get_last_error())
    def hide(self):
        if self.hwnd:
            destroy_window(self.hwnd); self.hwnd=None; self.label=None; self.button=None
    def close(self):
        self.hide()
        bind(u,'UnregisterClassW',W.BOOL,W.LPCWSTR,W.HINSTANCE)(self.name,self.instance)

class NID(C.Structure):
    _fields_=[('cbSize',W.DWORD),('hWnd',W.HWND),('uID',W.UINT),('uFlags',W.UINT),('uCallbackMessage',W.UINT),('hIcon',W.HICON),('szTip',W.WCHAR*128),('dwState',W.DWORD),('dwStateMask',W.DWORD),('szInfo',W.WCHAR*256),('uTimeoutOrVersion',W.UINT),('szInfoTitle',W.WCHAR*64),('dwInfoFlags',W.DWORD),('guidItem',C.c_ubyte*16),('hBalloonIcon',W.HICON)]
class TRAYMSG(C.Structure):
    _fields_=[('hwnd',W.HWND),('message',W.UINT),('wParam',W.WPARAM),('lParam',W.LPARAM),('time',W.DWORD),('pt',W.POINT),('lPrivate',W.DWORD)]
class Tray:
    """Own all Shell/Win32 tray calls on a dedicated native message thread.
    Never enter Tcl/Tk from a WNDPROC; only enqueue commands for the UI.
    """
    def __init__(self,app):
        self.app=app; self.hwnd=None; self.added=False; self.msg=0x8001
        self.commands=queue.SimpleQueue(); self.ready=threading.Event()
        self.closing=threading.Event(); self.last_open=0.0; self.paused=False; self.remaining=(); self.clean_available=False; self.clean_remaining=0; self.boss_available=False
        self.thread=threading.Thread(target=self.run,name='EyeBreakTray',daemon=True)
        self.thread.start(); self.ready.wait(2.0)
    def log(self):
        try:
            with (BASE/'EyeBreak-error.log').open('a',encoding='utf-8') as f:
                f.write(time.strftime('%Y-%m-%d %H:%M:%S')+' tray\n'+traceback.format_exc()+'\n')
        except OSError: pass
    def run(self):
        registered=False
        self.name='EyeBreakTray_'+str(os.getpid())
        try:
            self.taskbar=bind(u,'RegisterWindowMessageW',W.UINT,W.LPCWSTR)('TaskbarCreated')
            self.defproc=bind(u,'DefWindowProcW',LRESULT,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
            self.proc=WNDPROC(self.wndproc)  # strong reference until class unregistered
            self.instance=bind(k,'GetModuleHandleW',W.HMODULE,W.LPCWSTR)(None)
            wc=WNDCLASS(); wc.lpfnWndProc=self.proc; wc.hInstance=self.instance; wc.lpszClassName=self.name
            if not bind(u,'RegisterClassW',W.ATOM,C.POINTER(WNDCLASS))(C.byref(wc)):
                raise C.WinError(C.get_last_error())
            registered=True
            self.hwnd=create_window(0,self.name,APP,0,0,0,0,0,None,None,self.instance,None)
            if not self.hwnd: raise C.WinError(C.get_last_error())
            self.notify=bind(shell,'Shell_NotifyIconW',W.BOOL,W.DWORD,C.POINTER(NID))
            self.nid=NID(); self.nid.cbSize=C.sizeof(NID); self.nid.hWnd=self.hwnd; self.nid.uID=1; self.nid.uFlags=7; self.nid.uCallbackMessage=self.msg
            self.nid.hIcon=bind(u,'LoadIconW',W.HICON,W.HINSTANCE,C.c_void_p)(None,C.c_void_p(32512)); self.nid.szTip=APP
            self.added=bool(self.notify(0,C.byref(self.nid)))
            if not self.added: raise C.WinError(C.get_last_error())
            self.ready.set()
            if self.closing.is_set(): return
            get_message=bind(u,'GetMessageW',W.BOOL,C.POINTER(TRAYMSG),W.HWND,W.UINT,W.UINT)
            translate=bind(u,'TranslateMessage',W.BOOL,C.POINTER(TRAYMSG))
            dispatch=bind(u,'DispatchMessageW',LRESULT,C.POINTER(TRAYMSG))
            msg=TRAYMSG()
            while not self.closing.is_set():
                rc=get_message(C.byref(msg),None,0,0)
                if rc==-1: raise C.WinError(C.get_last_error())
                if rc==0: break
                # Menu is opened outside WNDPROC, so the callback stays short.
                if msg.hwnd==self.hwnd and msg.message==0x8002:
                    self.menu()
                else:
                    translate(C.byref(msg)); dispatch(C.byref(msg))
        except Exception: self.log()
        finally:
            self.ready.set()
            if self.added:
                self.notify(2,C.byref(self.nid)); self.added=False
            if self.hwnd:
                destroy_window(self.hwnd); self.hwnd=None
            if registered:
                bind(u,'UnregisterClassW',W.BOOL,W.LPCWSTR,W.HINSTANCE)(self.name,self.instance)
    def wndproc(self,hwnd,msg,wp,lp):
        try:
            if msg==self.msg:
                event=lp&0xffff
                if event in (0x0202,0x0203): # left up / double click, coalesced
                    now=time.monotonic()
                    if now-self.last_open>0.65:
                        self.last_open=now; self.commands.put('open')
                elif event==0x0205:
                    bind(u,'PostMessageW',W.BOOL,W.HWND,W.UINT,W.WPARAM,W.LPARAM)(hwnd,0x8002,0,0)
                return 0
            if msg==self.taskbar and hasattr(self,'nid') and not self.closing.is_set():
                self.added=bool(self.notify(0,C.byref(self.nid))); return 0
            if msg==0x0010: # WM_CLOSE: wake the pump, let its owner destroy HWND
                self.closing.set()
                bind(u,'EndMenu',W.BOOL)()
                bind(u,'PostQuitMessage',None,C.c_int)(0)
                return 0
        except Exception: self.log()
        return self.defproc(hwnd,msg,wp,lp)
    def menu(self):
        if self.closing.is_set(): return
        menu=bind(u,'CreatePopupMenu',W.HMENU)()
        if not menu: return
        try:
            append=bind(u,'AppendMenuW',W.BOOL,W.HMENU,W.UINT,C.c_size_t,W.LPCWSTR)
            for i,label in enumerate(self.remaining,100):
                append(menu,1,i,label)  # disabled, snapshot when opening menu
            if self.clean_remaining: append(menu,1,120,'键盘清洁  '+str(self.clean_remaining)+' 秒')
            if self.remaining: append(menu,0x800,0,None)
            for n,label in [(1,'打开 WinKit'),(2,'继续 / Resume' if self.paused else '暂停 / Pause'),(3,'跳过提醒 / Skip'),(5,'键盘清洁 60 秒'),(6,'解除键盘锁定'),(7,'ChatGPT 显示 / 隐藏'),(4,'退出 / Exit')]:
                append(menu,1 if ((n in (5,6) and not self.clean_available) or (n==5 and self.clean_remaining) or (n==6 and not self.clean_remaining) or (n==7 and not self.boss_available)) else 0,n,label)
            p=W.POINT(); bind(u,'GetCursorPos',W.BOOL,C.POINTER(W.POINT))(C.byref(p))
            bind(u,'SetForegroundWindow',W.BOOL,W.HWND)(self.hwnd)
            cmd=bind(u,'TrackPopupMenu',W.UINT,W.HMENU,W.UINT,C.c_int,C.c_int,C.c_int,W.HWND,C.c_void_p)(menu,0x0100|2,p.x,p.y,0,self.hwnd,None)
            bind(u,'PostMessageW',W.BOOL,W.HWND,W.UINT,W.WPARAM,W.LPARAM)(self.hwnd,0,0,0)
            if cmd in (1,2,3,4,5,6,7) and not self.closing.is_set():
                self.commands.put({1:'open',2:'pause',3:'skip',4:'quit',5:'clean',6:'unlock',7:'boss'}[cmd])
        finally: bind(u,'DestroyMenu',W.BOOL,W.HMENU)(menu)
    def close(self):
        self.closing.set()
        if self.hwnd:
            bind(u,'PostMessageW',W.BOOL,W.HWND,W.UINT,W.WPARAM,W.LPARAM)(self.hwnd,0x0010,0,0)
        self.thread.join(timeout=2.0)

BG='#11151d'; PANEL='#1b2230'; TEXT='#e4e9f0'; MUTED='#99a6b9'; ACCENT='#91b6a5'

def fmt(sec):
    sec=max(0,math.ceil(sec)); m,s=divmod(sec,60); return f'{m:02d}:{s:02d}'

def overdue_fmt(seconds):
    return '-'+fmt(max(0,math.floor(seconds)))

class App:
    def __init__(self,root,parent,on_quit):
        self.root=root; self.parent=parent; self.on_quit=on_quit; self.cfg=load_config(); self.overlay=Overlay(root)
        self.elapsed={q:0.0 for q in KINDS}; self.last=time.monotonic(); self.active=None; self.preview=None; self.paused=False; self.was_idle=False; self.idle=False; self.next_idle=0
        self.save_job=None; self.ready=False; self.vars={}; self.color_buttons={}; self.rows={}; self.sliders={}; self.last_ui=0; self.error=''; self.overlay_failed=False; self.notice=None; self.dismiss_requested=False; self.on_clean=None; self.on_unlock=None; self.on_boss=None
        self.lock_since=None; self.lock_reset=False; self.locked=False; self.session=None; self.next_retry=0; self.stats_open=False; self.event_error=''; self.dismiss_at=None
        self.status=tk.StringVar(); self.preview_kind=tk.StringVar(value='look')
        self.build(); self.ready=True; self.tray=Tray(self)
        self.tick(); self.poll_tray()
    def label(self,parent,text='',size=10,fg=TEXT,bg=BG,weight='normal',**kw):
        return tk.Label(parent,text=text,font=('Microsoft YaHei UI',size,weight),fg=fg,bg=bg,**kw)
    def button(self,parent,text,cmd,bg='#293345',fg=TEXT):
        return tk.Button(parent,text=text,command=cmd,font=('Microsoft YaHei UI',9),fg=fg,bg=bg,activebackground='#3b485c',activeforeground=TEXT,relief='flat',bd=0,padx=10,pady=6,cursor='hand2',highlightthickness=0)
    def build(self):
        outer=tk.Frame(self.parent,bg=BG,padx=12,pady=10); outer.pack(fill='both',expand=True)
        head=tk.Frame(outer,bg=BG); head.pack(fill='x')
        self.label(head,'EyeBreak',19,weight='bold').pack(side='left'); self.label(head,'2.4',10,MUTED).pack(side='left',padx=8)
        self.label(outer,'静音护眼 · 提醒可立即关闭',10,MUTED).pack(anchor='w',pady=(0,12))
        self.body=tk.Frame(outer,bg=BG); self.body.pack(fill='x')
        self.dashboard=tk.Frame(self.body,bg=BG); self.dashboard.pack(fill='x')
        for q,desc in zip(KINDS,('远望 6 米以外','完整眨眼 · 轻闭双眼','离开屏幕 · 活动身体')):
            f=tk.Frame(self.dashboard,bg=PANEL,padx=12,pady=10); f.pack(fill='x',pady=(0,7))
            line=tk.Frame(f,bg=PANEL); line.pack(fill='x')
            dot=tk.Label(line,text='●',fg=self.cfg[q+'_color'],bg=PANEL,font=('Segoe UI',12)); dot.pack(side='left')
            self.label(line,NAMES[q],12,TEXT,PANEL,'bold').pack(side='left',padx=(6,0))
            clock=tk.Label(line,text='--:--',fg=TEXT,bg=PANEL,font=('Consolas',22,'bold'),width=6,anchor='e'); clock.pack(side='right')
            sub=tk.Frame(f,bg=PANEL); sub.pack(fill='x')
            info=self.label(sub,desc,9,MUTED,PANEL); info.pack(side='left')
            self.button(sub,'测试',lambda q=q:self.start_preview(q),bg='#293345').pack(side='right',padx=(5,0))
            self.button(sub,'重置',lambda q=q:self.reset_timer(q),bg='#293345').pack(side='right')
            bar=tk.Canvas(f,width=440,height=4,bg='#303b4a',highlightthickness=0,bd=0); bar.pack(fill='x',pady=(9,0)); item=bar.create_rectangle(0,0,0,4,fill=self.cfg[q+'_color'],outline='')
            self.rows[q]=(dot,clock,info,bar,item,desc)
        footer=tk.Frame(self.dashboard,bg=BG); footer.pack(fill='x',pady=(5,0))
        self.pause_btn=self.button(footer,'暂停',self.toggle_pause,bg='#334e49'); self.pause_btn.pack(side='left')
        self.button(footer,'跳过提醒',self.skip).pack(side='left',padx=6)
        self.button(footer,'全部重置',self.reset_all).pack(side='left')
        self.button(footer,'外观 / 周期  ›',self.show_settings).pack(side='right')
        self.button(footer,'统计',self.show_stats).pack(side='right',padx=3)
        self.label(self.dashboard,size=9,fg=MUTED,textvariable=self.status,anchor='w',wraplength=445,justify='left').pack(fill='x',pady=(9,0))
        self.stats=tk.Frame(self.body,bg=BG)
        st=tk.Frame(self.stats,bg=BG); st.pack(fill='x')
        self.label(st,'Eye 提醒统计',13,weight='bold').pack(side='left')
        self.button(st,'‹ 倒计时',self.show_dashboard).pack(side='right')
        self.button(st,'刷新',self.refresh_stats).pack(side='right')
        self.stats_summary=self.label(self.stats,'',9,MUTED,wraplength=440,justify='left'); self.stats_summary.pack(fill='x',pady=6)
        table=tk.Frame(self.stats,bg=BG); table.pack(fill='both',expand=True)
        self.stats_table=ttk.Treeview(table,columns=('time','action','kind','delay','remain'),show='headings',height=15)
        for key,label,w in [('time','时间',116),('action','事件',96),('kind','类型',62),('delay','到点后',58),('remain','剩余',52)]:
            self.stats_table.heading(key,text=label); self.stats_table.column(key,width=w,minwidth=40,stretch=True)
        scroll=ttk.Scrollbar(table,orient='vertical',command=self.stats_table.yview); self.stats_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y'); self.stats_table.pack(side='left',fill='both',expand=True)
        self.label(self.stats,'到点后为负数；剩余为原设定休息时间。最新 200 条。',9,MUTED,wraplength=440).pack(anchor='w',pady=6)
        self.settings=tk.Frame(self.body,bg=BG)
        top=tk.Frame(self.settings,bg=BG); top.pack(fill='x',pady=(0,8)); self.label(top,'外观与周期',13,weight='bold').pack(side='left'); self.button(top,'‹ 倒计时',self.show_dashboard).pack(side='right')
        a=tk.Frame(self.settings,bg=PANEL,padx=11,pady=8); a.pack(fill='x')
        controls=[('opacity','峰值不透明度',5,100,'%'),('width','光晕宽度',2,120,'px'),('softness','渐变柔和度',10,100,'%'),('coverage','边缘覆盖',10,100,'%'),('inset','距边缘',0,100,'px'),('breath_sec','呼吸周期',2,12,'s'),('breath_depth','呼吸幅度',0,90,'%')]
        for key,label,lo,hi,unit in controls:
            row=tk.Frame(a,bg=PANEL); row.pack(fill='x'); self.label(row,label,10,MUTED,PANEL,width=12,anchor='w').pack(side='left')
            var=tk.IntVar(value=self.cfg[key]); self.vars[key]=var; value=self.label(row,f'{var.get()} {unit}',10,TEXT,PANEL,width=7,anchor='e'); value.pack(side='right')
            def changed(val,k=key,v=value,u_=unit):
                n=round(float(val)); v.configure(text=f'{n} {u_}'); self.change(k,n)
            slider=tk.Scale(row,from_=lo,to=hi,orient='horizontal',variable=var,showvalue=False,bg=PANEL,fg=TEXT,troughcolor='#374457',activebackground=ACCENT,highlightthickness=0,bd=0,sliderrelief='flat',sliderlength=17,command=changed,length=220); slider.pack(side='left',fill='x',expand=True); self.sliders[key]=(slider,value,unit)
        cols=tk.Frame(a,bg=PANEL); cols.pack(fill='x',pady=(6,0))
        for q in KINDS:
            b=self.button(cols,NAMES[q],lambda q=q:self.choose_color(q),bg=self.cfg[q+'_color'],fg='#101820'); b.pack(side='left',padx=(0,5)); self.color_buttons[q]=b
        self.button(cols,'结束预览',self.stop_preview).pack(side='right')
        timing=tk.Frame(self.settings,bg=PANEL,padx=11,pady=8); timing.pack(fill='x',pady=8)
        self.label(timing,'动作                 间隔 / 分钟       时长 / 秒',9,MUTED,PANEL).grid(row=0,column=0,columnspan=4,sticky='w',pady=(0,4))
        for i,q in enumerate(KINDS,1):
            self.label(timing,NAMES[q],10,TEXT,PANEL,width=12,anchor='w').grid(row=i,column=0,sticky='w')
            for j,(suf,upper) in enumerate([('_min',180),('_sec',600)],1):
                key=q+suf; var=tk.StringVar(value=str(self.cfg[key])); self.vars[key]=var
                e=tk.Spinbox(timing,from_=1,to=upper,width=6,textvariable=var,bg='#293345',fg=TEXT,insertbackground=TEXT,relief='flat',buttonbackground='#45546b'); e.grid(row=i,column=j,padx=8,pady=3); var.trace_add('write',lambda *_,k=key,v=var,m=upper:self.number(k,v,1,m))
            if q!='look':
                key=q+'_enabled'; v=tk.BooleanVar(value=self.cfg[key]); self.vars[key]=v
                tk.Checkbutton(timing,text='启用',variable=v,command=lambda k=key,v=v:self.change(k,v.get()),bg=PANEL,fg=TEXT,activebackground=PANEL,activeforeground=TEXT,selectcolor='#293345',bd=0).grid(row=i,column=3)
        options=tk.Frame(self.settings,bg=BG); options.pack(fill='x')
        v=tk.BooleanVar(value=self.cfg['all_monitors']); self.vars['all_monitors']=v
        tk.Checkbutton(options,text='所有显示器',variable=v,command=lambda:self.change('all_monitors',v.get()),bg=BG,fg=TEXT,activebackground=BG,activeforeground=TEXT,selectcolor=PANEL,bd=0).pack(side='left')
        self.label(options,'空闲重置 / 秒',9,MUTED).pack(side='left',padx=(8,3)); v=tk.StringVar(value=str(self.cfg['idle_sec'])); self.vars['idle_sec']=v
        tk.Spinbox(options,from_=0,to=3600,increment=30,width=5,textvariable=v,bg=PANEL,fg=TEXT,insertbackground=TEXT,relief='flat',buttonbackground='#45546b').pack(side='left'); v.trace_add('write',lambda *_:self.number('idle_sec',self.vars['idle_sec'],0,3600))
        bottom=tk.Frame(self.settings,bg=BG); bottom.pack(fill='x',pady=(8,0)); self.button(bottom,'恢复默认',self.reset_defaults).pack(side='left'); self.label(bottom,'自动保存 · 0 = 不重置',9,MUTED).pack(side='right',padx=6)
    def show_settings(self): self.stats_open=False; self.stats.pack_forget(); self.dashboard.pack_forget(); self.settings.pack(fill='x')
    def show_dashboard(self): self.stats_open=False; self.stop_preview(); self.settings.pack_forget(); self.stats.pack_forget(); self.dashboard.pack(fill='x')
    def show_stats(self):
        self.stop_preview(); self.settings.pack_forget(); self.dashboard.pack_forget(); self.stats.pack(fill='x'); self.stats_open=True; self.refresh_stats()
    def refresh_stats(self):
        from collections import deque
        recent=deque(maxlen=200); counts=Counter(); today=datetime.now().date().isoformat()
        try:
            with EVENTS.open(encoding='utf-8') as f:
                for line in f:
                    try: row=json.loads(line)
                    except ValueError: continue
                    if not isinstance(row,dict): continue
                    recent.append(row)
                    if str(row.get('time','')).startswith(today): counts[row.get('event','')]+=1
        except FileNotFoundError: pass
        except OSError as e: self.event_error=str(e)
        names={'due':'到期','overlay_shown':'光晕亮起','chip_shown':'按钮显示','click':'点击关闭','timeout':'自动结束','skip':'手动跳过','lock_reset':'锁屏重置','idle_reset':'空闲重置','lock':'锁屏','unlock':'解锁','render_error':'显示失败','loop_gap':'循环中断','reset':'手动重置','pause':'暂停','exit':'退出'}
        self.stats_summary.configure(text=f"今日：到期 {counts['due']} · 亮起 {counts['overlay_shown']} · 点击 {counts['click']} · 超时 {counts['timeout']} · 显示失败 {counts['render_error']}"+(' · 日志错误 '+self.event_error if self.event_error else ''))
        self.stats_table.delete(*self.stats_table.get_children())
        for row in reversed(recent):
            delay=row.get('overdue_sec'); remain=row.get('remaining_sec')
            self.stats_table.insert('', 'end',values=(str(row.get('time',''))[5:19].replace('T',' '),names.get(row.get('event'),row.get('event','')),NAMES.get(row.get('kind'),''),overdue_fmt(delay) if isinstance(delay,(int,float)) else '',fmt(remain) if isinstance(remain,(int,float)) else ''))
    def record(self,event,now=None,**extra):
        now=time.monotonic() if now is None else now
        row=dict(time=datetime.now().astimezone().isoformat(timespec='milliseconds'),event=event)
        if self.session:
            row.update(id=self.session['id'],kind=self.session['kind'],overdue_sec=round(max(0,now-self.session['due']),3),remaining_sec=round(max(0,self.active[1]-now),3) if self.active else 0)
        row.update(extra)
        try:
            with EVENTS.open('a',encoding='utf-8') as f: f.write(json.dumps(row,ensure_ascii=False)+'\n')
        except OSError as e: self.event_error=str(e)
        if self.stats_open: self.refresh_stats()
    def finish(self,reason,now=None):
        if self.active: self.record(reason,now)
        self.active=None; self.session=None; self.overlay_failed=False; self.next_retry=0
    def number(self,key,var,lo,hi):
        try: n=int(var.get())
        except ValueError: return
        if lo<=n<=hi: self.change(key,n)
    def enabled(self,q): return q=='look' or self.cfg[q+'_enabled']
    def change(self,key,value):
        if not self.ready or self.cfg.get(key)==value: return
        self.cfg[key]=value; self.schedule_save()
        if key.endswith('_color') or key in ('opacity','width','coverage','inset','softness','breath_sec','breath_depth','all_monitors'):
            self.overlay_failed=False
            if not self.active: self.start_preview()
        if key.endswith('_enabled') and not value:
            q=key.split('_')[0]; self.elapsed[q]=0
            if self.active and self.active[0]==q: self.skip()
        if key.endswith('_min'):
            q=key.split('_')[0]; self.elapsed[q]=min(self.elapsed[q],value*60)
    def choose_color(self,q):
        _,color=colorchooser.askcolor(self.cfg[q+'_color'],parent=self.root)
        if color:
            self.preview_kind.set(q); self.color_buttons[q].configure(bg=color); self.change(q+'_color',color); self.start_preview(q)
    def schedule_save(self):
        if self.save_job: self.root.after_cancel(self.save_job)
        self.save_job=self.root.after(350,self.save)
    def save(self):
        if self.save_job: self.root.after_cancel(self.save_job); self.save_job=None
        try:
            temp=CONFIG.with_suffix('.json.tmp'); temp.write_text(json.dumps(self.cfg,ensure_ascii=False,indent=2),encoding='utf-8'); os.replace(temp,CONFIG)
        except OSError as e: self.error='保存失败：'+str(e)
    def reset_defaults(self):
        self.ready=False; self.cfg=DEFAULT.copy()
        for key,var in self.vars.items(): var.set(self.cfg[key])
        for key,(_,label,unit) in self.sliders.items(): label.configure(text=f'{self.cfg[key]} {unit}')
        for q,b in self.color_buttons.items(): b.configure(bg=self.cfg[q+'_color'])
        self.ready=True; self.save(); self.start_preview()
    def poll_tray(self):
        # This runs only on Tk's owning thread, even when root is withdrawn.
        self.tray.paused=self.paused
        self.tray.clean_available=self.on_clean is not None
        self.tray.boss_available=self.on_boss is not None
        now=time.monotonic(); selected=self.active or self.preview
        lines=[]
        for q in KINDS:
            if selected and selected[0]==q: value='进行中 '+fmt(selected[1]-now)
            elif not self.enabled(q): value='已关闭'
            else: value=fmt(self.cfg[q+'_min']*60-self.elapsed[q])
            lines.append(NAMES[q]+'  '+value)
        if self.paused or self.idle: lines.append('已暂停' if self.paused else '空闲 / 锁屏')
        self.tray.remaining=tuple(lines)
        if not self.tray.thread.is_alive() and self.root.state()=='withdrawn':
            self.open_settings()  # fallback if native tray thread failed
        while True:
            try: cmd=self.tray.commands.get_nowait()
            except queue.Empty: break
            if cmd=='quit': self.quit(); return
            if cmd=='open': self.open_settings()
            elif cmd=='pause': self.toggle_pause()
            elif cmd=='skip': self.skip()
            elif cmd=='clean' and self.on_clean: self.on_clean()
            elif cmd=='unlock' and self.on_unlock: self.on_unlock()
            elif cmd=='boss' and self.on_boss: self.on_boss()
        self.root.after(80,self.poll_tray)
    def open_settings(self):
        self.root.deiconify()
        self.root.lift()
    def hide_settings(self):
        self.save(); self.stop_preview()
        if self.tray.added: self.root.withdraw()
        else: self.root.iconify()
    def start_preview(self,q=None):
        q=q or self.preview_kind.get(); self.preview_kind.set(q); self.overlay_failed=False; self.error=''
        self.preview=(q,time.monotonic()+max(10,min(30,self.cfg[q+'_sec'])))
    def stop_preview(self): self.preview=None
    def skip(self,reason='skip',now=None):
        # Dismiss the entire current reminder, including actions already due.
        if self.active:
            for q in KINDS:
                if self.elapsed[q]>=self.cfg[q+'_min']*60: self.elapsed[q]=0
        self.finish(reason,now); self.preview=None; self.overlay.hide(); self.hide_notice()
    def request_dismiss(self):
        if not self.dismiss_requested: self.dismiss_at=time.monotonic()
        self.dismiss_requested=True
    def hide_notice(self):
        if self.notice is not None: self.notice.hide()
    def show_notice(self,selected,now):
        if not selected:
            self.hide_notice(); return
        if self.notice is None: self.notice=ReminderChip(self.request_dismiss)
        self.notice.show(overdue_fmt(now-self.session['due']) if self.active and self.session else fmt(selected[1]-now))
    def reset_timer(self,q):
        self.elapsed[q]=0
        if self.active and self.active[0]==q: self.finish('reset')
        if self.preview and self.preview[0]==q: self.preview=None
    def reset_all(self):
        for q in KINDS: self.reset_timer(q)
        self.skip(); self.last=time.monotonic()
    def toggle_pause(self):
        self.paused=not self.paused; self.skip('pause'); self.last=time.monotonic(); self.pause_btn.configure(text='继续' if self.paused else '暂停')
    def quit(self): self.on_quit()
    def shutdown(self):
        try:
            self.finish('exit'); self.save(); self.overlay.hide()
            if self.notice is not None: self.notice.close(); self.notice=None
        finally: self.tray.close()
    def render(self,now):
        selected=self.active or self.preview
        if not selected or self.idle or self.locked:
            self.overlay.hide(); self.hide_notice(); return
        if now<self.next_retry: return
        errors=[]
        try:
            self.overlay.show(self.cfg,selected[0],max(0,selected[1]-now))
            if not self.overlay.windows: raise RuntimeError('No monitor overlay windows')
            if self.session and self.active and self.overlay.last_alpha>0 and not self.session['lit']:
                self.session['lit']=True; self.record('overlay_shown',time.monotonic())
        except Exception as e:
            self.overlay.hide(); errors.append('overlay: '+repr(e))
        try:
            self.show_notice(selected,now)
            if self.session and self.active and not self.session['chip']:
                self.session['chip']=True; self.record('chip_shown',time.monotonic())
        except Exception as e:
            self.hide_notice(); errors.append('chip: '+repr(e))
        if errors:
            if not self.overlay_failed: self.record('render_error',now,detail='; '.join(errors))
            self.overlay_failed=True; self.next_retry=now+1
            self.error='提醒显示异常，自动重试；详见 EyeBreak-events.jsonl'
        else:
            if self.overlay_failed: self.error=''
            self.overlay_failed=False; self.next_retry=0
    def update_dashboard(self,now):
        for q,(dot,clock,info,bar,item,desc) in self.rows.items():
            period=self.cfg[q+'_min']*60; remaining=max(0,period-self.elapsed[q]); color=self.cfg[q+'_color']; selected=self.active or self.preview
            if selected and selected[0]==q:
                remaining=max(0,selected[1]-now); total=self.cfg[q+'_sec'] if self.active else max(10,min(30,self.cfg[q+'_sec'])); ratio=remaining/max(1,total); prefix='休息中' if self.active else '预览中'; fg=color
            elif not self.enabled(q): ratio=0; prefix='已关闭'; fg=MUTED
            else: ratio=self.elapsed[q]/period; prefix='下次提醒'; fg=TEXT
            dot.configure(fg=color); clock.configure(text='--:--' if not self.enabled(q) and not (selected and selected[0]==q) else fmt(remaining),fg=fg)
            info.configure(text=f'{prefix}  ·  {desc}  ·  {self.cfg[q+"_sec"]}秒')
            bar.coords(item,0,0,max(0,min(1,ratio))*max(1,bar.winfo_width()),4); bar.itemconfigure(item,fill=color)
        if self.error: s=self.error
        elif self.paused: s='已暂停 · 继续后恢复计时'
        elif self.locked: s='锁屏 · '+('已重置计时' if self.lock_reset else '保留计时，满 180 秒重置')
        elif self.idle: s='空闲 · 已重置计时'
        elif self.active: s='休息中 · 其余周期暂停；到期动作排队'
        elif self.preview: s='预览中 · 自动结束'
        else: s='运行中 · 静音 / 点击穿透 / 关闭窗口后托盘运行'
        self.status.set(s)
    def tick(self):
        try:
            self.tick_once()
        except Exception:
            self.error='计时循环异常，自动恢复'
            try: self.record('loop_error',detail=traceback.format_exc())
            except Exception: pass
        finally:
            self.root.after(40 if (self.active or self.preview) and not self.overlay_failed and not self.locked else 200,self.tick)
    def tick_once(self):
        if self.dismiss_requested:
            self.dismiss_requested=False; self.skip('click',self.dismiss_at); self.dismiss_at=None
        now=time.monotonic(); dt=max(0,now-self.last); self.last=now
        if dt>5:
            self.record('loop_gap',now,gap_sec=round(dt,3))
            dt=0
        if now>=self.next_idle:
            self.next_idle=now+1
            locked=not desktop_available()
            if locked and not self.locked:
                self.lock_since=now; self.lock_reset=False; self.record('lock',now)
            if not locked and self.locked:
                duration=max(0,now-self.lock_since)
                if duration>=LOCK_RESET_SEC and not self.lock_reset:
                    self.record('lock_reset',now,lock_sec=round(duration,3)); self.finish('lock_reset_end',now)
                    self.elapsed={q:0.0 for q in KINDS}; self.preview=None; self.lock_reset=True
                elif self.active and not self.lock_reset:
                    self.active=(self.active[0],self.active[1]+duration)
                    if self.session: self.session['due']+=duration
                self.record('unlock',now,lock_sec=round(duration,3)); self.lock_since=None; dt=0
            self.locked=locked
            self.idle=not locked and self.cfg['idle_sec']>0 and idle_seconds()>=self.cfg['idle_sec']
        if self.locked:
            if not self.lock_reset and now-self.lock_since>=LOCK_RESET_SEC:
                self.record('lock_reset',now,lock_sec=round(now-self.lock_since,3)); self.finish('lock_reset_end',now)
                self.elapsed={q:0.0 for q in KINDS}; self.preview=None; self.lock_reset=True
            self.was_idle=False; dt=0
        elif self.idle:
            if not self.was_idle:
                self.record('idle_reset',now); self.finish('idle_reset_end',now)
                self.elapsed={q:0.0 for q in KINDS}; self.preview=None
            self.was_idle=True; dt=0
        else:
            if self.was_idle: dt=0
            self.was_idle=False
            if self.preview and now>=self.preview[1]: self.preview=None
            if self.active and now>=self.active[1]: self.finish('timeout',now)
            if not self.paused and not self.active and not self.preview:
                for q in KINDS:
                    if self.enabled(q): self.elapsed[q]=min(self.cfg[q+'_min']*60,self.elapsed[q]+dt)
                due=[q for q in KINDS if self.enabled(q) and self.elapsed[q]>=self.cfg[q+'_min']*60]
                if due:
                    q=due[-1]; self.active=(q,now+self.cfg[q+'_sec']); self.elapsed[q]=0
                    self.session=dict(id=uuid.uuid4().hex,kind=q,due=now,lit=False,chip=False)
                    self.overlay_failed=False; self.next_retry=0; self.error=''
                    self.record('due',now)
        self.render(now)
        if now-self.last_ui>=0.2:
            self.last_ui=now; self.update_dashboard(now)

if __name__=='__main__':
    # Legacy double-click entry opens the same application, never a second UI.
    import runpy
    runpy.run_path(str(BASE.parent / 'WinKit.pyw'), run_name='__main__')
