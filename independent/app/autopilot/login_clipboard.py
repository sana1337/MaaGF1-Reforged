"""Short-lived text for one game paste, in the worker's Windows session."""
from contextlib import contextmanager
import ctypes
import time

import win32clipboard as cb
import win32con
import win32gui


class ClipboardError(RuntimeError):
    pass


def _format_count():
    # Zero is valid for an empty clipboard. The pywin32 wrapper can treat
    # an unrelated stale last-error value as a failure in that case.
    api=ctypes.WinDLL('user32',use_last_error=True)
    ctypes.set_last_error(0)
    count=api.CountClipboardFormats()
    if not count and ctypes.get_last_error():
        raise ClipboardError('无法核对原剪贴板内容')
    return count


@contextmanager
def _opened(hwnd):
    for attempt in range(50):
        try:
            cb.OpenClipboard(hwnd)
            break
        except cb.error:
            if attempt==49:
                raise ClipboardError('剪贴板被占用') from None
            time.sleep(.04)
    try:
        yield
    finally:
        cb.CloseClipboard()


def _write(text):
    cb.EmptyClipboard()
    if text is None:
        return
    for name in ('ExcludeClipboardContentFromMonitorProcessing',
                 'CanIncludeInClipboardHistory','CanUploadToCloudClipboard'):
        cb.SetClipboardData(cb.RegisterClipboardFormat(name),bytes(4))
    cb.SetClipboardText(text,cb.CF_UNICODETEXT)


@contextmanager
def temporary_text(text):
    # A dedicated message-only owner lets us avoid overwriting a later copy.
    hwnd=win32gui.CreateWindowEx(0,'STATIC','',0,0,0,0,0,win32con.HWND_MESSAGE,0,0,None)
    previous=None
    try:
        with _opened(hwnd):
            if cb.IsClipboardFormatAvailable(cb.CF_HDROP):
                raise ClipboardError('剪贴板中有文件，请先完成粘贴再登录')
            if cb.IsClipboardFormatAvailable(cb.CF_UNICODETEXT):
                previous=cb.GetClipboardData(cb.CF_UNICODETEXT)
            elif _format_count():
                raise ClipboardError('剪贴板中有非文本内容，请先完成粘贴再登录')
            try:
                _write(text)
            except Exception:
                _write(previous)
                raise ClipboardError('未能准备临时剪贴板') from None
        try:
            if cb.GetClipboardOwner()!=hwnd:
                raise ClipboardError('剪贴板内容已被其他程序更改，已停止粘贴')
            yield
        finally:
            try:
                with _opened(hwnd):
                    if cb.GetClipboardOwner()==hwnd:
                        _write(previous)
            except Exception:
                raise ClipboardError('无法确认临时内容已清除，请立即清空 GFL 的剪贴板') from None
    finally:
        win32gui.DestroyWindow(hwnd)
