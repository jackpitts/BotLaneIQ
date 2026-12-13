"""Locate and position a separate desktop tool window beside League on Windows.

Only public Win32 window geometry, foreground status and executable basename
are inspected. No input automation, process memory, hooks, injection or game
rendering integration. No window belonging to League is moved or resized.
"""
from __future__ import annotations
import os
import time
from pathlib import PureWindowsPath

_LEAGUE_EXES = {'leagueclientux.exe','leagueclient.exe'}


def is_league_executable(path):
    return bool(path and PureWindowsPath(path).name.casefold() in _LEAGUE_EXES)


class LeagueWindowTracker:
    def __init__(self):
        self.hwnd = None
        self._api = None
        self._league_cache = {}

    def _windows(self):
        if os.name != 'nt':return None
        if self._api is not None:return self._api
        import ctypes as c
        from ctypes import wintypes as w
        u=c.WinDLL('user32',use_last_error=True);k=c.WinDLL('kernel32',use_last_error=True)
        def signature(dll,name,args,result):
            fn=getattr(dll,name);fn.argtypes=args;fn.restype=result;return fn
        class MonitorInfo(c.Structure):
            _fields_=[('cbSize',w.DWORD),('rcMonitor',w.RECT),('rcWork',w.RECT),('dwFlags',w.DWORD)]
        enum_callback=c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
        signature(u,'GetForegroundWindow',[],w.HWND)
        signature(u,'GetWindowThreadProcessId',[w.HWND,c.POINTER(w.DWORD)],w.DWORD)
        signature(u,'GetWindowRect',[w.HWND,c.POINTER(w.RECT)],w.BOOL)
        for name in ('IsWindow','IsWindowVisible','IsIconic'):
            signature(u,name,[w.HWND],w.BOOL)
        signature(u,'EnumWindows',[enum_callback,w.LPARAM],w.BOOL)
        signature(u,'MonitorFromWindow',[w.HWND,w.DWORD],w.HANDLE)
        signature(u,'GetMonitorInfoW',[w.HANDLE,c.POINTER(MonitorInfo)],w.BOOL)
        signature(u,'SetWindowPos',[w.HWND,w.HWND,c.c_int,c.c_int,c.c_int,c.c_int,w.UINT],w.BOOL)
        if hasattr(u,'GetDpiForWindow'):signature(u,'GetDpiForWindow',[w.HWND],w.UINT)
        signature(k,'OpenProcess',[w.DWORD,w.BOOL,w.DWORD],w.HANDLE)
        signature(k,'QueryFullProcessImageNameW',[w.HANDLE,w.DWORD,w.LPWSTR,c.POINTER(w.DWORD)],w.BOOL)
        signature(k,'CloseHandle',[w.HANDLE],w.BOOL)
        self._api=(c,w,u,k,MonitorInfo,enum_callback)
        return self._api

    def target(self):
        """Return a visible target only while League or this app has focus."""
        api=self._windows()
        if api is None:return None
        c,w,u,k,MonitorInfo,enum_callback=api
        # Geometry polling can run every 16 ms. Do not query executable paths
        # at frame rate. Revalidate process identity periodically and on PID
        # changes; still verify window visibility, PID and foreground every tick.
        now=time.monotonic();pids={}
        def pid(hwnd):
            if hwnd not in pids:
                value=w.DWORD();u.GetWindowThreadProcessId(hwnd,c.byref(value));pids[hwnd]=value.value
            return pids[hwnd]
        def league(hwnd):
            process=pid(hwnd)
            if not process or process==os.getpid():return False
            cached=self._league_cache.get(process)
            if cached and cached[0]>now:return cached[1]
            handle=k.OpenProcess(0x1000,False,process) # PROCESS_QUERY_LIMITED_INFORMATION
            valid=False
            if handle:
                try:
                    buf=c.create_unicode_buffer(32768);size=w.DWORD(len(buf))
                    valid=bool(k.QueryFullProcessImageNameW(handle,0,buf,c.byref(size)) and is_league_executable(buf.value))
                finally:k.CloseHandle(handle)
            self._league_cache={key:value for key,value in self._league_cache.items() if value[0]>now}
            if len(self._league_cache)>=32:self._league_cache.clear()
            self._league_cache[process]=(now+1.0,valid)
            return valid
        def rect(hwnd):
            value=w.RECT()
            if not u.GetWindowRect(hwnd,c.byref(value)):return None
            return (value.left,value.top,value.right,value.bottom)
        def viable(hwnd):
            if not hwnd or not u.IsWindow(hwnd) or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):return None
            r=rect(hwnd)
            if r and r[2]-r[0]>=420 and r[3]-r[1]>=300:return r
            return None
        foreground=u.GetForegroundWindow()
        if not foreground:return None
        fg_is_league=league(foreground)
        if not fg_is_league and pid(foreground)!=os.getpid():return None
        # Normally the actual client is the foreground window. While the user
        # interacts with the sidebar, reuse the verified client window.
        hwnd=None;r=None
        if fg_is_league:
            r=viable(foreground)
            if r:hwnd=foreground
        if hwnd is None and self.hwnd and (r:=viable(self.hwnd)) and league(self.hwnd):hwnd=self.hwnd
        if hwnd is None:
            choices=[]
            @enum_callback
            def visit(candidate,_):
                r=viable(candidate)
                if r and league(candidate):choices.append(((r[2]-r[0])*(r[3]-r[1]),candidate,r))
                return True
            u.EnumWindows(visit,0)
            if not choices:return None
            _,hwnd,r=max(choices,key=lambda item:item[0])
        monitor=u.MonitorFromWindow(hwnd,2)
        info=MonitorInfo();info.cbSize=c.sizeof(info)
        if not monitor or not u.GetMonitorInfoW(monitor,c.byref(info)):return None
        work=info.rcWork;dpi=u.GetDpiForWindow(hwnd) if hasattr(u,'GetDpiForWindow') else 96
        self.hwnd=hwnd
        return {'hwnd':int(hwnd),'client':r,'work':(work.left,work.top,work.right,work.bottom),'dpi':int(dpi or 96),'foreground_is_league':fg_is_league}

    def move_panel(self, hwnd, x, y):
        api=self._windows()
        if api is None:return False
        c,w,u,_,_,_=api
        pid=w.DWORD();u.GetWindowThreadProcessId(int(hwnd),c.byref(pid))
        if pid.value!=os.getpid():return False
        # NOSIZE | NOZORDER | NOACTIVATE. Qt owns sizing and DPI transitions.
        return bool(u.SetWindowPos(int(hwnd),None,int(x),int(y),0,0,0x0001|0x0004|0x0010))
