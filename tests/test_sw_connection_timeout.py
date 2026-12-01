"""測試 SWConnection.execute 的 per-call timeout（T0-1）。"""

import asyncio

import pytest

try:
    from unittest.mock import patch, MagicMock

    from sw_connection import SWConnection
    from errors import SWTimeoutError
    import sw_connection

    HAS_PYWIN32 = True
except ImportError:
    HAS_PYWIN32 = False

pytestmark = pytest.mark.skipif(
    not HAS_PYWIN32, reason="需要 pywin32（僅在 SW 主機上可用）"
)


@pytest.fixture
def sw():
    SWConnection._instance = None
    with patch("sw_connection.pythoncom"), \
         patch("sw_connection.win32com.client") as mock_win32:
        mock_app = MagicMock()
        mock_app.Visible = True
        mock_win32.Dispatch.return_value = mock_app

        conn = SWConnection()
        conn.start()
        yield conn
        conn.shutdown()
    SWConnection._instance = None


def test_execute_uses_default_timeout(sw, monkeypatch):
    """未指定 timeout 時應使用 COM_TIMEOUT。"""
    captured = {}

    def fake_wait_for(awaitable, timeout):
        captured["timeout"] = timeout
        raise SWTimeoutError("forced")

    monkeypatch.setattr(sw_connection.asyncio, "wait_for", fake_wait_for)
    monkeypatch.setattr(sw_connection, "COM_TIMEOUT", 30)

    with pytest.raises(SWTimeoutError):
        asyncio.run(sw.execute(lambda: None))

    assert captured["timeout"] == 35  # COM_TIMEOUT + 5


def test_execute_accepts_per_call_timeout(sw, monkeypatch):
    """指定 timeout 時應以該值計算等待上限。"""
    captured = {}

    def fake_wait_for(awaitable, timeout):
        captured["timeout"] = timeout
        raise SWTimeoutError("forced")

    monkeypatch.setattr(sw_connection.asyncio, "wait_for", fake_wait_for)

    with pytest.raises(SWTimeoutError):
        asyncio.run(sw.execute(lambda: None, timeout=120))

    assert captured["timeout"] == 125


def test_execute_timeout_message_contains_value(sw, monkeypatch):
    """逾時訊息應帶出實際使用的秒數。"""

    async def fake_wait_for(awaitable, timeout):
        raise asyncio.TimeoutError()

    monkeypatch.setattr(sw_connection.asyncio, "wait_for", fake_wait_for)

    with pytest.raises(SWTimeoutError, match="60s"):
        asyncio.run(sw.execute(lambda: None, timeout=60))


def test_execute_rejects_non_positive_timeout(sw):
    """timeout <= 0 應立即拒絕，不派送到 worker。"""
    with pytest.raises(ValueError, match="timeout"):
        asyncio.run(sw.execute(lambda: None, timeout=0))


def test_execute_passes_kwargs_through(sw):
    """kwargs 仍應正常傳遞（timeout 是 keyword-only，不應被誤攔）。"""

    def echo(**kwargs):
        return kwargs

    result = asyncio.run(sw.execute(echo, a=1, b="x"))
    assert result == {"a": 1, "b": "x"}


def test_get_app_rejects_foreign_thread(sw):
    """從非 Worker 執行緒取用 COM 物件應立即報錯，而非等到晦澀的 RPC_E_WRONG_THREAD。"""
    from errors import SWConnectionError

    # 在 Worker Thread 上取得 app 應正常
    assert asyncio.run(sw.execute(sw.get_app)) is not None

    # 主執行緒（測試執行緒）直接取用應被擋下
    with pytest.raises(SWConnectionError, match="Worker Thread"):
        sw.get_app()
