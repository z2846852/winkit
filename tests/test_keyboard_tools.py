import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from keyboard_tools import parse_combo,canonical,Cleaner,source_name,CtrlGesture,Recorder,DOUBLE,BOTH,ChatGPTWindow

class KeyboardTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_combo("ctrl+ALT+k"),(3,75))
        self.assertEqual(canonical("alt+ctrl+f8"),"Ctrl+Alt+F8")
    def test_invalid(self):
        for combo in ("LCtrl","Ctrl","Ctrl+Ctrl+A","Alt+Unknown","A"):
            with self.assertRaises(ValueError): parse_combo(combo)
    def test_cleaner_initial_and_stop(self):
        c=Cleaner()
        self.assertEqual(c.remaining(),0)
        c.stop()
        self.assertEqual(c.remaining(),0)

    def test_double_ctrl(self):
        g=CtrlGesture()
        for key,down,now in [(0xA2,True,0),(0xA2,False,.1),(0xA2,True,.2)]:
            self.assertIsNone(g.feed(key,down,now))
        self.assertEqual(g.feed(0xA2,False,.3),DOUBLE)
        self.assertEqual(source_name("ctrl+ctrl"),DOUBLE)
    def test_both_ctrl(self):
        g=CtrlGesture()
        for key,down,now in [(0xA2,True,0),(0xA3,True,.1),(0xA2,False,.2)]:
            self.assertIsNone(g.feed(key,down,now))
        self.assertEqual(g.feed(0xA3,False,.3),BOTH)
    def test_typing_interrupts_gesture(self):
        g=CtrlGesture()
        for key,down,now in [(0xA2,True,0),(67,True,.05),(67,False,.07),(0xA2,False,.1),(0xA2,True,.2),(0xA2,False,.3)]:
            self.assertIsNone(g.feed(key,down,now))
    def test_capture(self):
        r=Recorder()
        for key,down,now in [(0xA2,True,0),(0xA4,True,.1),(75,True,.2),(75,False,.3),(0xA4,False,.4),(0xA2,False,.5)]:
            r.feed(key,down,now)
        self.assertEqual(r.finish(.5),"Ctrl+Alt+K")
    def test_capture_double_and_cancel(self):
        r=Recorder()
        for key,down,now in [(0xA2,True,0),(0xA2,False,.1),(0xA2,True,.2),(0xA2,False,.3)]:
            r.feed(key,down,now)
        self.assertEqual(r.finish(.3),DOUBLE)
        r=Recorder(); r.feed(27,True,0); self.assertEqual(r.finish(0),"")

class BossWindowTests(unittest.TestCase):
    def fixture(self):
        boss=ChatGPTWindow.__new__(ChatGPTWindow)
        boss.hidden={}; boss.last_active=None
        identities={1:10,2:10,3:20,4:20}
        visible={1,2,3}; calls=[]; focused=[]
        boss.windows=lambda:list(identities.items())
        boss.identity=lambda hwnd:identities.get(hwnd)
        boss.visible=lambda hwnd:hwnd in visible
        boss.iconic=lambda hwnd:hwnd==2
        boss.zoomed=lambda hwnd:hwnd==3
        boss.foreground=lambda:3
        boss.focus=focused.append
        def show(hwnd,mode):
            calls.append((hwnd,mode))
            if mode==0: visible.discard(hwnd)
            else: visible.add(hwnd)
            return True
        boss.show=show
        return boss,identities,visible,calls,focused
    def test_batch_hide_restore(self):
        boss,ids,visible,calls,focused=self.fixture()
        boss.toggle()
        self.assertEqual(visible,set())
        self.assertEqual(set(boss.hidden),{1,2,3})
        self.assertEqual(calls,[(1,0),(2,0),(3,0)])
        boss.toggle()
        self.assertEqual(visible,{1,2,3})
        self.assertEqual(calls[3:],[(1,8),(2,7),(3,3)])
        self.assertEqual(focused,[3])
        self.assertEqual(boss.hidden,{})
    def test_closed_reused_and_new_windows(self):
        boss,ids,visible,calls,focused=self.fixture()
        boss.toggle()
        del ids[1]; ids[2]=99
        ids[5]=30; visible.add(5)
        self.assertEqual(boss.restore(),1)
        self.assertEqual(visible,{3,5})
        self.assertEqual(boss.hidden,{})
    def test_failed_hide_not_tracked(self):
        boss,ids,visible,calls,focused=self.fixture()
        show=boss.show
        boss.show=lambda hwnd,mode:False if hwnd==2 else show(hwnd,mode)
        boss.toggle()
        self.assertEqual(set(boss.hidden),{1,3})
        self.assertEqual(visible,{2})
    def test_failed_restore_can_retry(self):
        boss,ids,visible,calls,focused=self.fixture()
        boss.toggle()
        show=boss.show
        boss.show=lambda hwnd,mode:False if hwnd==2 else show(hwnd,mode)
        self.assertEqual(boss.restore(),2)
        self.assertEqual(set(boss.hidden),{2})
        boss.show=show
        self.assertEqual(boss.restore(),1)
        self.assertEqual(visible,{1,2,3})
