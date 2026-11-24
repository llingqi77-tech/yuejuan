"""Windows platform adapter. Called only by explicit actions in the replica UI."""
from __future__ import annotations

import ctypes
import hashlib
import math
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass

from PIL import Image, ImageGrab


@contextmanager
def emergency_stop(stop_event,run_gate):
    """F8 remains available when the workbench is minimized during a screen run."""
    done=threading.Event()
    def watch():
        if sys.platform!='win32': return
        user32=ctypes.WinDLL('user32',use_last_error=True)
        while not done.wait(.05):
            if user32.GetAsyncKeyState(0x77)&0x8000:
                stop_event.set();run_gate.set();return
    thread=threading.Thread(target=watch,name='grading-F8-stop',daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set();thread.join(timeout=.2)


@dataclass(frozen=True)
class PlatformConfig:
    answer_region: tuple[int,int,int,int]
    score_point: tuple[int,int]
    submit_point: tuple[int,int] | None = None
    submit_method: str = 'click'
    settle_seconds: float = 0.5

    def validate(self):
        x1,y1,x2,y2=self.answer_region
        if x2<=x1 or y2<=y1:
            raise ValueError('答题区域必须具有正宽度和正高度')
        if self.submit_method not in ('click','enter'):
            raise ValueError('提交方式必须为 click 或 enter')
        if self.submit_method=='click' and self.submit_point is None:
            raise ValueError('请先标记提交按钮位置')
        if not math.isfinite(self.settle_seconds) or not 0<=self.settle_seconds<=30:
            raise ValueError('填分延时应在 0–30 秒之间')


def capture_region(bbox):
    if len(bbox)!=4 or bbox[2]<=bbox[0] or bbox[3]<=bbox[1]:
        raise ValueError('请先框选有效答题区域')
    return ImageGrab.grab(bbox=tuple(map(int,bbox)),all_screens=True)


def image_fingerprint(image):
    return hashlib.sha256(image.convert('L').resize((128,128)).tobytes()).hexdigest()


def wait_for_new_page(bbox,previous_hash,stop_event,pause_event=None,timeout=15):
    """Require a changed frame followed by two stable frames; timeout stops batch."""
    deadline=time.monotonic()+timeout
    candidate=None
    stable=0
    while time.monotonic()<deadline:
        if stop_event.wait(.3):
            raise InterruptedError('批改已停止')
        if pause_event is not None and pause_event.is_set():
            deadline+=.3
            continue
        current=image_fingerprint(capture_region(bbox))
        if current==previous_hash:
            candidate=None
            stable=0
            continue
        stable=stable+1 if current==candidate else 1
        candidate=current
        if stable>=3:
            return current
    raise RuntimeError('提交后未确认新答题页稳定，已停止以避免重复批改；请检查平台')


class WindowsInput:
    """Unicode SendInput avoids clipboard changes and keyboard layout dependence."""
    def __init__(self):
        if sys.platform!='win32':
            raise RuntimeError('平台自动填分仅支持 Windows')
        from ctypes import wintypes
        self.user32=ctypes.WinDLL('user32',use_last_error=True)
        ulong_ptr=wintypes.WPARAM
        class Keyboard(ctypes.Structure):
            _fields_=[('wVk',wintypes.WORD),('wScan',wintypes.WORD),('dwFlags',wintypes.DWORD),('time',wintypes.DWORD),('dwExtraInfo',ulong_ptr)]
        class Mouse(ctypes.Structure):
            _fields_=[('dx',wintypes.LONG),('dy',wintypes.LONG),('mouseData',wintypes.DWORD),('dwFlags',wintypes.DWORD),('time',wintypes.DWORD),('dwExtraInfo',ulong_ptr)]
        class Hardware(ctypes.Structure):
            _fields_=[('uMsg',wintypes.DWORD),('wParamL',wintypes.WORD),('wParamH',wintypes.WORD)]
        class Union(ctypes.Union):
            _fields_=[('ki',Keyboard),('mi',Mouse),('hi',Hardware)]
        class Input(ctypes.Structure):
            _fields_=[('type',wintypes.DWORD),('u',Union)]
        self.Keyboard,self.Input=Keyboard,Input
        self.user32.SendInput.argtypes=[wintypes.UINT,ctypes.POINTER(Input),ctypes.c_int]
        self.user32.SendInput.restype=wintypes.UINT

    def _key(self,vk=0,scan=0,flags=0):
        event=self.Input()
        event.type=1
        event.u.ki=self.Keyboard(vk,scan,flags,0,0)
        if self.user32.SendInput(1,ctypes.byref(event),ctypes.sizeof(event))!=1:
            raise RuntimeError('Windows 未接受键盘输入；请检查目标窗口权限')

    def click(self,point):
        if not self.user32.SetCursorPos(int(point[0]),int(point[1])):
            raise RuntimeError('无法移动到已标记位置')
        self.user32.mouse_event(2,0,0,0,0)
        self.user32.mouse_event(4,0,0,0,0)

    def clear(self):
        self._key(0x11)
        try:
            self._key(0x41); self._key(0x41,flags=2)
        finally:
            self._key(0x11,flags=2)
        self._key(0x2E); self._key(0x2E,flags=2)

    def text(self,text):
        for char in text:
            self._key(scan=ord(char),flags=4)
            self._key(scan=ord(char),flags=6)

    def enter(self):
        self._key(0x0D); self._key(0x0D,flags=2)


def fill_and_submit(score,cfg,stop_event,*,driver=None,authorize=None):
    cfg.validate()
    if not math.isfinite(float(score)) or float(score)<0:
        raise ValueError('不能填入无效分数')
    if stop_event.is_set():
        raise InterruptedError('填分已取消')
    if authorize is not None:
        authorize()
    if stop_event.is_set():
        raise InterruptedError('填分已取消')
    driver=driver or WindowsInput()
    driver.click(cfg.score_point)
    if stop_event.wait(.15):
        raise InterruptedError('填分已取消')
    driver.clear()
    driver.text(format(float(score),'.12g'))
    if stop_event.wait(cfg.settle_seconds):
        raise InterruptedError('分数已填写，提交已取消')
    if authorize is not None:
        authorize()
    if stop_event.is_set():
        raise InterruptedError('分数已填写，提交已取消')
    if cfg.submit_method=='enter':
        driver.enter()
    else:
        driver.click(cfg.submit_point)
