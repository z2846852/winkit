import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from keyboard_tools import parse_combo,canonical,Cleaner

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
