"""Windows 程序工具：列舉、確認身分、結束 SolidWorks 程序。

只用 ctypes（kernel32 / ntdll），不新增相依套件。

安全規則：`terminate()` 會先確認映像檔名稱與建立時間，避免 PID 被系統重複
使用後誤殺其他程序。這個模組本身不決定「該不該」結束程序，由
`sw_connection` 依 `SW_MCP_SW_EXIT_POLICY` 決定。
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes

SW_IMAGE = "SLDWORKS.exe"

_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_STILL_ACTIVE = 259
_WAIT_OBJECT_0 = 0
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE = ctypes.c_void_p(-1).value

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


if _kernel32 is not None:
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    _kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    _kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    _kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    _kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    )
    _kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD


def _open(pid: int, access: int):
    if _kernel32 is None or not pid:
        return None
    handle = _kernel32.OpenProcess(access, False, int(pid))
    return handle or None


def list_pids(image: str = SW_IMAGE) -> list[int]:
    """列出映像檔名稱相符（不分大小寫）的程序 PID。"""
    if _kernel32 is None:
        return []
    snapshot = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE:
        return []
    pids: list[int] = []
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        ok = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == image.lower():
                pids.append(int(entry.th32ProcessID))
            ok = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snapshot)
    return pids


def creation_time(pid: int) -> int | None:
    """程序建立時間（FILETIME 100ns 單位）；程序不存在或無權限回 None。"""
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not _kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        created = times[0]
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        _kernel32.CloseHandle(handle)


def image_name(pid: int) -> str | None:
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return None
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return os.path.basename(buffer.value)
    finally:
        _kernel32.CloseHandle(handle)


def is_alive(pid: int | None, created: int | None = None) -> bool:
    """程序仍在執行；有給 created 時也要建立時間相同（排除 PID 重複使用）。"""
    if not pid:
        return False
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return False
    try:
        code = wintypes.DWORD()
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        if code.value != _STILL_ACTIVE:
            return False
    finally:
        _kernel32.CloseHandle(handle)
    return created is None or creation_time(pid) == created


def matches(pid: int | None, image: str, created: int | None = None) -> bool:
    """PID 仍是同一個程序：存活、映像檔名稱相符、建立時間相同。"""
    if not is_alive(pid, created):
        return False
    name = image_name(pid)
    return name is not None and name.lower() == image.lower()


def wait_exit(pid: int | None, timeout: float) -> bool:
    """等待程序結束；逾時回 False。"""
    if not pid:
        return True
    handle = _open(pid, _SYNCHRONIZE)
    if handle is None:
        return True
    try:
        result = _kernel32.WaitForSingleObject(handle, int(max(0.0, timeout) * 1000))
        return result == _WAIT_OBJECT_0
    finally:
        _kernel32.CloseHandle(handle)


def terminate(
    pid: int | None,
    created: int | None = None,
    image: str = SW_IMAGE,
    timeout: float = 10.0,
) -> bool:
    """強制結束程序並等待；只在映像檔與建立時間都相符時才動手。

    回 True 表示程序已不存在（包含原本就不存在）。
    """
    if not pid or not is_alive(pid, created):
        return True
    if not matches(pid, image, created):
        return False
    handle = _open(pid, _PROCESS_TERMINATE | _SYNCHRONIZE)
    if handle is None:
        return not is_alive(pid, created)
    try:
        _kernel32.TerminateProcess(handle, 1)
        _kernel32.WaitForSingleObject(handle, int(timeout * 1000))
    finally:
        _kernel32.CloseHandle(handle)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and is_alive(pid, created):
        time.sleep(0.05)
    return not is_alive(pid, created)
