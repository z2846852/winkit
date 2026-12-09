import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from keyboard_tools import parse_combo,canonical,Cleaner,source_name,CtrlGesture,Recorder,DOUBLE,BOTH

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
