"""Exercise native-window selection logic using only in-process fake Win32 calls."""
import ctypes as c
from ctypes import wintypes as w
import os
import unittest
from botlane.overview_native import LeagueWindowTracker

class MonitorInfo(c.Structure):
    _fields_=[('cbSize',w.DWORD),('rcMonitor',w.RECT),('rcWork',w.RECT),('dwFlags',w.DWORD)]

class FakeApi:
    def __init__(self):
        self.foreground=10;self.minimized=set();self.moved=[]
        self.windows={10:(501,(320,100,1600,900)),20:(os.getpid(),(0,0,270,670)),30:(900,(100,100,800,600))}
        self.names={501:r'C:\Riot Games\League of Legends\LeagueClientUx.exe',900:r'C:\Browser\browser.exe',os.getpid():r'C:\BotLaneIQ\runtime\pythonw.exe'}
    def GetForegroundWindow(self):return self.foreground
    def GetWindowThreadProcessId(self,h,p):p._obj.value=self.windows.get(h,(0,None))[0];return 1
    def OpenProcess(self,access,inherit,pid):return pid if pid in self.names else 0
    def QueryFullProcessImageNameW(self,h,flags,buf,size):buf.value=self.names[h];return 1
    def CloseHandle(self,h):return 1
    def IsWindow(self,h):return h in self.windows
    def IsWindowVisible(self,h):return h in self.windows
    def IsIconic(self,h):return h in self.minimized
    def GetWindowRect(self,h,ptr):
        if h not in self.windows:return 0
        r=ptr._obj;r.left,r.top,r.right,r.bottom=self.windows[h][1];return 1
    def EnumWindows(self,callback,param):
        for h in self.windows:
            if not callback(h,param):break
        return 1
    def MonitorFromWindow(self,h,flags):return 1
    def GetMonitorInfoW(self,h,ptr):
        r=ptr._obj.rcWork;r.left,r.top,r.right,r.bottom=(0,0,1920,1040);return 1
    def GetDpiForWindow(self,h):return 96
    def SetWindowPos(self,*args):self.moved.append(args);return 1

class NativeTrackerTests(unittest.TestCase):
    def setUp(self):
        self.api=FakeApi();self.tracker=LeagueWindowTracker()
        self.tracker._windows=lambda:(c,w,self.api,self.api,MonitorInfo,lambda fn:fn)
    def test_foreground_client_geometry(self):
        r=self.tracker.target();self.assertEqual(r['client'],(320,100,1600,900));self.assertTrue(r['foreground_is_league']);self.assertEqual(r['hwnd'],10)
    def test_does_not_follow_unrelated_foreground(self):
        self.assertIsNotNone(self.tracker.target());self.api.foreground=30;self.assertIsNone(self.tracker.target())
    def test_own_panel_focus_keeps_client(self):
        self.tracker.target();self.api.foreground=20;r=self.tracker.target();self.assertEqual(r['hwnd'],10);self.assertFalse(r['foreground_is_league'])
    def test_minimized_client_not_returned(self):
        self.tracker.target();self.api.foreground=20;self.api.minimized.add(10);self.assertIsNone(self.tracker.target())
    def test_cannot_move_a_league_window(self):
        self.assertFalse(self.tracker.move_panel(10,100,100));self.assertEqual(self.api.moved,[])
        self.assertTrue(self.tracker.move_panel(20,50,80));self.assertEqual(self.api.moved[0],(20,None,50,80,0,0,0x15))
