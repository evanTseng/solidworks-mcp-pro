"""SWConnection 連線生命週期：擁有權、關閉規則、自動重建、殘留清理。

mock COM 與程序管理，不需要 SolidWorks，也不會結束任何真實程序。
"""

from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import MagicMock, patch

import pytest

try:
    import config
    import sw_connection
    from errors import SWError, SWNotRunningError, SWTimeoutError
    from sw_connection import SWConnection, is_disconnect_error

    HAS_PYWIN32 = True
except ImportError:
    HAS_PYWIN32 = False

pytestmark = pytest.mark.skipif(not HAS_PYWIN32, reason="需要 pywin32")

RPC_SERVER_UNAVAILABLE = -2147023174


class FakeProcesses:
    """假的程序表；terminate / wait_exit 只改這張表。"""

    def __init__(self, existing=()):
        self.alive: dict[int, int] = {pid: 1 for pid in existing}  # pid -> created
        self.terminated: list[int] = []
        self.exit_on_wait: set[int] = set()
        self.next_launch: int | None = None

    def launch(self, pid: int) -> None:
        self.alive[pid] = 1

    def list_pids(self, image="SLDWORKS.exe"):
        return sorted(self.alive)

    def creation_time(self, pid):
        return self.alive.get(pid)

    def is_alive(self, pid, created=None):
        return pid in self.alive and (created is None or self.alive[pid] == created)

    def wait_exit(self, pid, timeout):
        if pid in self.exit_on_wait:
            self.alive.pop(pid, None)
        return pid not in self.alive

    def terminate(self, pid, created=None, image="SLDWORKS.exe", timeout=10.0):
        if pid in self.alive:
            self.terminated.append(pid)
            self.alive.pop(pid)
        return True


def _app(pid):
    app = MagicMock()
    app.GetProcessID = pid
    app.RevisionNumber = "32.5.0"
    return app


@pytest.fixture
def env(monkeypatch, tmp_path):
    """回傳 (procs, apps, dispatch)；每次 Dispatch 依序取 apps 裡的 (pid, app)。"""
    SWConnection._instance = None
    procs = FakeProcesses()
    for name in ("list_pids", "creation_time", "is_alive", "wait_exit", "terminate"):
        monkeypatch.setattr(sw_connection.sw_process, name, getattr(procs, name))
    monkeypatch.setattr(config, "SESSION_DIR", tmp_path)
    monkeypatch.setattr(config, "SW_EXIT_POLICY", "owned")
    monkeypatch.setattr(config, "SW_EXIT_TIMEOUT", 0.1)
    monkeypatch.setattr(sw_connection, "JOIN_TIMEOUT", 2)
    apps: list = []

    def dispatch(_progid):
        item = apps.pop(0)
        if isinstance(item, Exception):
            raise item
        pid, app = item
        if pid is not None:
            procs.launch(pid)
        return app

    with patch("sw_connection.pythoncom"), patch("sw_connection.win32com.client") as win32:
        win32.gencache.EnsureDispatch.side_effect = Exception("makepy unavailable")
        win32.Dispatch.side_effect = dispatch
        yield procs, apps, tmp_path
        if SWConnection._instance is not None:
            SWConnection._instance.shutdown(timeout=0.1)
    SWConnection._instance = None


def _connect(apps, pid):
    app = _app(pid)
    apps.append((pid, app))
    conn = SWConnection()
    conn.start()
    return conn, app


# --------------------------------------------------------------------------
# 啟動與擁有權
# --------------------------------------------------------------------------


def test_launched_instance_is_owned_and_session_recorded(env):
    procs, apps, session_dir = env
    conn, _ = _connect(apps, 4242)

    assert conn.status()["owned"] is True
    record = json.loads(next(session_dir.glob("sw_session_*.json")).read_text(encoding="utf-8"))
    assert record["sw_pid"] == 4242 and record["owned"] is True


def test_existing_instance_is_not_owned(env):
    procs, apps, _ = env
    procs.launch(1111)  # 連線前就在執行
    conn, _ = _connect(apps, 1111)

    assert conn.status()["owned"] is False


def test_init_failure_raises_immediately_with_reason(env):
    _, apps, _ = env
    apps.append(Exception("CoCreateInstance failed"))
    conn = SWConnection()
    started = time.monotonic()

    with pytest.raises(SWNotRunningError, match="CoCreateInstance failed"):
        conn.start()
    assert time.monotonic() - started < 5


def test_execute_after_failed_start_reconnects(env):
    _, apps, _ = env
    apps.append(Exception("SolidWorks not ready"))
    conn = SWConnection()
    with pytest.raises(SWNotRunningError):
        conn.start()

    apps.append((5000, _app(5000)))
    assert asyncio.run(conn.execute(lambda: "ok")) == "ok"
    assert conn.status()["sw_pid"] == 5000


# --------------------------------------------------------------------------
# 關閉規則
# --------------------------------------------------------------------------


def test_shutdown_closes_owned_instance_without_saving(env):
    procs, apps, session_dir = env
    procs.exit_on_wait.add(4242)
    conn, app = _connect(apps, 4242)

    conn.shutdown()

    app.CloseAllDocuments.assert_called_once_with(True)
    app.ExitApp.assert_called_once_with()
    app.Save3.assert_not_called()
    assert 4242 not in procs.alive and procs.terminated == []
    assert list(session_dir.glob("sw_session_*.json")) == []


def test_shutdown_force_terminates_when_exitapp_does_not_finish(env):
    procs, apps, _ = env
    conn, _ = _connect(apps, 4242)  # wait_exit 回 False → 強制結束

    conn.shutdown()

    assert procs.terminated == [4242]


def test_shutdown_keeps_user_instance_under_owned_policy(env):
    procs, apps, _ = env
    procs.launch(1111)
    conn, app = _connect(apps, 1111)

    conn.shutdown()

    app.ExitApp.assert_not_called()
    assert 1111 in procs.alive and procs.terminated == []


def test_always_policy_closes_user_instance(env, monkeypatch):
    procs, apps, _ = env
    monkeypatch.setattr(config, "SW_EXIT_POLICY", "always")
    procs.launch(1111)
    conn, app = _connect(apps, 1111)

    conn.shutdown()

    app.ExitApp.assert_called_once_with()
    assert 1111 not in procs.alive


def test_never_policy_keeps_owned_instance(env, monkeypatch):
    procs, apps, _ = env
    monkeypatch.setattr(config, "SW_EXIT_POLICY", "never")
    conn, app = _connect(apps, 4242)

    conn.shutdown()

    app.ExitApp.assert_not_called()
    assert 4242 in procs.alive


def test_shutdown_is_idempotent(env):
    procs, apps, _ = env
    procs.exit_on_wait.add(4242)
    conn, app = _connect(apps, 4242)

    conn.shutdown()
    conn.shutdown()

    app.ExitApp.assert_called_once_with()


# --------------------------------------------------------------------------
# 自動重建
# --------------------------------------------------------------------------


def test_disconnect_error_resets_on_next_call_without_retrying(env):
    procs, apps, _ = env
    conn, _ = _connect(apps, 4242)
    calls = []

    def write_feature():
        calls.append(1)
        raise SWError(f"COM 呼叫失敗：({RPC_SERVER_UNAVAILABLE}, 'RPC 伺服器無法使用')")

    with pytest.raises(SWError):
        asyncio.run(conn.execute(write_feature))

    apps.append((5000, _app(5000)))
    assert asyncio.run(conn.execute(lambda: "ok")) == "ok"
    assert calls == [1]  # 失敗的寫入操作不會自動重做
    assert procs.terminated == [4242]  # 失效的 owned 實例被結束
    assert conn.status()["sw_pid"] == 5000


def test_dead_solidworks_process_triggers_reset(env):
    procs, apps, _ = env
    conn, _ = _connect(apps, 4242)
    generation = conn.status()["generation"]
    procs.alive.pop(4242)  # SolidWorks 當掉或被關掉

    apps.append((5000, _app(5000)))
    assert asyncio.run(conn.execute(lambda: "ok")) == "ok"
    assert conn.status()["generation"] > generation


def test_busy_worker_after_timeout_reports_instead_of_resetting(env):
    procs, apps, _ = env
    conn, _ = _connect(apps, 4242)
    conn._suspect = True
    conn._busy = ("long_extrude", time.monotonic())

    with pytest.raises(SWTimeoutError, match="long_extrude"):
        asyncio.run(conn.execute(lambda: "never"))
    assert procs.terminated == []


def test_failed_health_check_after_timeout_resets(env, monkeypatch):
    procs, apps, _ = env
    conn, _ = _connect(apps, 4242)
    conn._suspect = True
    monkeypatch.setattr(sw_connection, "HEALTH_TIMEOUT", 0.2)
    conn._probe = lambda: time.sleep(2)  # 模擬卡住的 COM 呼叫

    apps.append((5000, _app(5000)))
    assert asyncio.run(conn.execute(lambda: "ok")) == "ok"
    assert procs.terminated == [4242]


def test_disconnect_detection_reads_hresult_and_message():
    assert is_disconnect_error(Exception(RPC_SERVER_UNAVAILABLE, "x"))
    assert is_disconnect_error(SWError(f"failed ({RPC_SERVER_UNAVAILABLE})"))
    wrapped = SWError("outer")
    wrapped.__cause__ = Exception(-2147417848, "disconnected")
    assert is_disconnect_error(wrapped)
    assert not is_disconnect_error(ValueError("bad input"))


# --------------------------------------------------------------------------
# 啟動時清理殘留 session
# --------------------------------------------------------------------------


def _record(session_dir, server_pid, sw_pid, owned):
    path = session_dir / f"sw_session_{server_pid}.json"
    path.write_text(json.dumps({
        "server_pid": server_pid, "server_created": 1,
        "sw_pid": sw_pid, "sw_created": 1, "owned": owned,
    }), encoding="utf-8")
    return path


def test_cleanup_terminates_orphan_owned_instance(env):
    procs, _, session_dir = env
    procs.launch(7000)  # 上一個 server 留下的 SolidWorks；server 9001 已不存在
    path = _record(session_dir, 9001, 7000, owned=True)

    report = SWConnection.cleanup_stale_sessions()

    assert report["terminated"] == [7000]
    assert not path.exists()


def test_cleanup_keeps_orphan_user_instance_under_owned_policy(env):
    procs, _, session_dir = env
    procs.launch(7000)
    _record(session_dir, 9001, 7000, owned=False)

    report = SWConnection.cleanup_stale_sessions()

    assert report["kept"] == [7000] and 7000 in procs.alive


def test_cleanup_only_reports_active_server(env):
    procs, _, session_dir = env
    procs.launch(9001)  # 另一個 server 仍在執行
    procs.launch(7000)
    path = _record(session_dir, 9001, 7000, owned=True)

    report = SWConnection.cleanup_stale_sessions()

    assert report["active_servers"] == [9001]
    assert 7000 in procs.alive and path.exists()


def test_cleanup_removes_invalid_records(env):
    _, _, session_dir = env
    path = session_dir / "sw_session_123.json"
    path.write_text("{not json", encoding="utf-8")

    report = SWConnection.cleanup_stale_sessions()

    assert report["invalid"] == ["sw_session_123.json"] and not path.exists()


# --------------------------------------------------------------------------
# sw_process 安全檢查
# --------------------------------------------------------------------------


def test_terminate_refuses_reused_pid(monkeypatch):
    import sw_process

    monkeypatch.setattr(sw_process, "is_alive", lambda pid, created=None: True)
    monkeypatch.setattr(sw_process, "matches", lambda pid, image, created=None: False)
    opened = MagicMock()
    monkeypatch.setattr(sw_process, "_open", opened)

    assert sw_process.terminate(1234, created=99) is False
    opened.assert_not_called()


def test_list_pids_returns_ints_for_current_python():
    import os

    import sw_process

    pids = sw_process.list_pids("python.exe")
    assert all(isinstance(pid, int) for pid in pids)
    if os.path.basename(__import__("sys").executable).lower() == "python.exe":
        assert os.getpid() in pids
        assert sw_process.matches(os.getpid(), "python.exe", sw_process.creation_time(os.getpid()))
