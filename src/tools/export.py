"""輸出 tools — 截圖、PDF、儲存 Drawing。"""

from __future__ import annotations

import inspect
import json
import logging
import math
import os
import shutil
import tempfile
from datetime import datetime

try:  # pragma: no cover - Windows only
    from pythoncom import VT_ARRAY, VT_R8
    from win32com.client import VARIANT
except ImportError:  # pragma: no cover
    VARIANT = None
    VT_ARRAY = VT_R8 = 0

from mcp.server.fastmcp import FastMCP

import config
from errors import SWError, ToolError
from sw_binding import bind, gen_module
from sw_connection import SWConnection
from sw_constants import SW_DOC_ASSEMBLY, SW_DOC_DRAWING
from sw_docs import resolve_document

logger = logging.getLogger(__name__)

SW_DISPLAY_MODES = {
    "wireframe": 1,              # swWIREFRAME
    "hidden_lines_removed": 6,   # swHIDDEN_LINES_REMOVED
    "shaded": 3,                 # swSHADED
}

# IModelView::DisplayMode 使用 swViewDisplayMode_e（與 swDisplayMode_e 不同）：
# 1 線架構 / 2 移除隱藏線 / 3 隱藏線可見 / 4 著色 / 5 著色+邊線。
# 數值由 SolidWorks 2024 SP5 的 swconst.tlb 讀出並在真機確認。
SW_VIEW_DISPLAY_SHADED_WITH_EDGES = 5

STANDARD_VIEWS = {
    "front":      1,   # swFrontView
    "back":       2,   # swBackView
    "left":       3,   # swLeftView
    "right":      4,   # swRightView
    "top":        5,   # swTopView
    "bottom":     6,   # swBottomView
    "isometric":  7,   # swIsometricView
    "dimetric":   8,   # swDimetricView
    "trimetric":  9,   # swTrimetricView
}

DEFAULT_VIEWS = ["front", "right", "top", "isometric"]


def validate_views(views: list[str]) -> tuple[list[str], list[str]]:
    """驗證 view 名稱，回傳 (valid, invalid)。"""
    valid = []
    invalid = []
    for v in views:
        name = v.strip().lower()
        if name in STANDARD_VIEWS:
            if name not in valid:
                valid.append(name)
        else:
            invalid.append(v)
    return valid, invalid


SW_SAVE_AS_CURRENT_VERSION = 0
SW_SAVE_WITH_REFERENCES_NO = 0
SW_SAVE_AS_OPTIONS_SILENT = 1


def register_tools(mcp: FastMCP, sw: SWConnection) -> None:

    @mcp.tool()
    async def capture_drawing(
        resolution: str = "low",
    ) -> str:
        """截取目前 Drawing 畫面，存為 JPEG 回傳檔案路徑。
        resolution: low（800px）/ high（2000px）。
        回傳路徑可用 Read tool 查看截圖。"""
        try:
            result = await sw.execute(
                _capture_drawing,
                resolution,
            )
            return json.dumps(result, ensure_ascii=False)
        except SWError as e:
            raise ToolError(f"capture_drawing 失敗: {e}")

    @mcp.tool()
    async def save_as_pdf(output_path: str | None = None) -> str:
        """將目前的 Drawing 輸出為 PDF。
        output_path: 輸出路徑，預設存到 SMB 共享資料夾。"""
        try:
            result = await sw.execute(_save_as_pdf, output_path)
            return json.dumps(result, ensure_ascii=False)
        except SWError as e:
            raise ToolError(f"save_as_pdf 失敗: {e}")

    @mcp.tool()
    async def save_drawing(file_path: str | None = None) -> str:
        """儲存目前的 Drawing 文件（.slddrw）。
        file_path: 另存路徑，預設覆蓋原檔。"""
        try:
            result = await sw.execute(_save_drawing, file_path)
            return json.dumps(result, ensure_ascii=False)
        except SWError as e:
            raise ToolError(f"save_drawing 失敗: {e}")

    @mcp.tool()
    async def capture_view(
        views: list[str] | None = None,
        doc_name: str | None = None,
        resolution: str = "low",
        orientation: dict | None = None,
    ) -> str:
        """從 3D 模型截取多角度標準視圖截圖。
        views: 視圖名稱列表，預設 front/right/top/isometric。
           可用值: front, back, top, bottom, left, right, isometric, dimetric, trimetric。
           也可傳 "custom"，搭配 orientation 指定任意角度。
        orientation: 自訂角度 {"x": 度, "y": 度, "z": 度}，XYZ 歐拉角（度）。
        doc_name: 文件名稱，預設活動文件。
        resolution: low（800px）/ high（2000px）。
        回傳每個視圖的截圖路徑。"""
        try:
            result = await sw.execute(
                _capture_view,
                views if views is not None else DEFAULT_VIEWS,
                doc_name,
                resolution,
                orientation,
            )
            return json.dumps(result, ensure_ascii=False)
        except SWError as e:
            raise ToolError(f"capture_view 失敗: {e}")

    @mcp.tool()
    async def capture_view_oriented(
        doc_name: str | None = None,
        pitch_deg: float = 22.0,
        yaw_deg: float = -35.0,
        roll_deg: float = 0.0,
        view: str = "front",
        resolution: str = "high",
    ) -> str:
        """用任意相機角度截圖，且保持著色（避開 Orientation3 的破圖問題）。

        做法：把相機矩陣的轉置寫進「組合件元件的位置」，然後呼叫標準視角。
        標準視角走的是正常的著色管線，不會像 Orientation3 那樣鎖在三角網格。
        結束後會把元件位置還原，不修改檔案內容（不存檔）。

        pitch_deg / yaw_deg / roll_deg: 相機仰角、偏航、滾轉（度）。
        view: 最後套用的標準視角，通常用 front（相機已在該方向）。
        """
        def _run() -> dict:
            module = gen_module()
            resolved = resolve_document(doc_name, allow_open=False)
            doc = resolved["doc"]
            if doc.GetType != SW_DOC_ASSEMBLY:
                raise SWError("capture_view_oriented 只支援組合件")

            asm = bind(doc, module.IAssemblyDoc)
            raw = asm.GetComponents(True)
            if raw is None:
                raw = ()
            elif not isinstance(raw, (list, tuple)):
                raw = [raw]
            comps = [bind(c, module.IComponent2) for c in raw]
            if not comps:
                raise SWError("組合件沒有元件")

            import math as _m
            px, yw, rl = (_m.radians(pitch_deg), _m.radians(yaw_deg),
                          _m.radians(roll_deg))

            def mat(ax, ay, az):
                cx, sx = _m.cos(ax), _m.sin(ax)
                cy, sy = _m.cos(ay), _m.sin(ay)
                cz, sz = _m.cos(az), _m.sin(az)
                return [
                    [cy * cz, cz * sx * sy - cx * sz, cx * cz * sy + sx * sz],
                    [cy * sz, cx * cz + sx * sy * sz, -cz * sx + cx * sy * sz],
                    [-sy, cy * sx, cx * cy],
                ]

            def mmul(a, b):
                return [[sum(a[i][k] * b[k][j] for k in range(3))
                         for j in range(3)] for i in range(3)]

            rot = mmul(mat(0, 0, rl), mmul(mat(0, yw, 0), mat(px, 0, 0)))
            # 相機偏航/俯仰 = 模型反向旋轉；轉置即反向
            rot = [[rot[j][i] for j in range(3)] for i in range(3)]

            saved = []
            try:
                for c in comps:
                    bc = bind(c, module.IComponent2)
                    old = bc.Transform2
                    # 必須先拷貝陣列值：Transform2 回傳的是同一個 COM 物件，
                    # 直接改寫 ArrayData 會把「備份」也一起改掉，還原就失效。
                    old_arr = tuple(old.ArrayData)
                    saved.append((bc, old, old_arr))
                    # 保留元件原本的平移，只旋轉它的姿態：旋轉要以組合件
                    # 原點為中心，把 R 乘上既有平移。若把平移歸零，兩個元件
                    # 會被各自推回原點附近，ViewZoomtofit2 框出來的範圍就崩了。
                    tx, ty, tz = old_arr[12], old_arr[13], old_arr[14]
                    nx = rot[0][0] * tx + rot[0][1] * ty + rot[0][2] * tz
                    ny = rot[1][0] * tx + rot[1][1] * ty + rot[1][2] * tz
                    nz = rot[2][0] * tx + rot[2][1] * ty + rot[2][2] * tz
                    arr = [
                        rot[0][0], rot[0][1], rot[0][2], 0.0,
                        rot[1][0], rot[1][1], rot[1][2], 0.0,
                        rot[2][0], rot[2][1], rot[2][2], 0.0,
                        nx, ny, nz, old_arr[15],
                    ]
                    # IMathUtility.CreateTransform 在這個 SP 上叫不到，直接沿用
                    # 元件既有的 IMathTransform 改寫陣列即可。
                    xf = old
                    xf.ArrayData = VARIANT(VT_ARRAY | VT_R8, arr)
                    bc.Transform2 = xf
                bound = bind(doc, module.IModelDoc2)
                bound.EditRebuild3()
                # 改寫元件位置後，SolidWorks 的邊界框會暫時失效；再重建一次
                # 並清除選取，ViewZoomtofit2 才會框到整個組合件，而不是框到
                # 一個塌掉的範圍（會截出只剩一角葉片的圖）。
                bound.ClearSelection2(True)
                bound.ShowNamedView2("", STANDARD_VIEWS[view])
                bound.EditRebuild3()
                _ensure_shaded(bound, arr)
                bound.ViewZoomtofit2()
                bound.ViewZoomtofit2()

                tmp_dir = tempfile.mkdtemp(prefix="sw_mcp_or_")
                bmp_path = os.path.join(tmp_dir, "oriented.bmp")
                _enlarge_window()
                doc.SaveBMP(bmp_path, 2000 if resolution == "high" else 800, 0)
                if not os.path.exists(bmp_path):
                    raise SWError("SaveBMP 未產生檔案")
                jpeg_path = os.path.join(tmp_dir, "oriented.jpg")
                _bmp_to_jpeg(bmp_path, jpeg_path, autocrop=True)
                stem = os.path.splitext(os.path.basename(doc.GetPathName))[0]
                name = "%s_oriented_%s.jpg" % (
                    stem, datetime.now().strftime("%Y%m%d_%H%M%S"))
                out = os.path.join(config.SMB_SHARE_PATH, name)
                os.makedirs(config.SMB_SHARE_PATH, exist_ok=True)
                shutil.copyfile(jpeg_path, out)
                return {"path": out, "size_bytes": os.path.getsize(out),
                        "pitch": pitch_deg, "yaw": yaw_deg,
                        "roll": roll_deg, "components": len(comps)}
            finally:
                for bc, old, old_arr in saved:
                    try:
                        xf = bc.Transform2
                        xf.ArrayData = VARIANT(VT_ARRAY | VT_R8, list(old_arr))
                        bc.Transform2 = xf
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    bind(doc, module.IModelDoc2).EditRebuild3()
                except Exception:  # noqa: BLE001
                    pass

        try:
            return json.dumps(await sw.execute(_run), ensure_ascii=False)
        except SWError as e:
            raise ToolError(f"capture_view_oriented 失敗: {e}")

    @mcp.tool()
    async def probe_display_api() -> str:
        """診斷用：列出目前文件可用的顯示模式相關 COM 成員。

        唯讀：只讀取設定與介面成員清單，不改動文件。
        回傳 `sw_display_style`、各介面符合 display/shade/style 關鍵字的成員名稱，
        以及 `IModelDocExtension::SetDisplayMode` 的簽章。
        """
        def _probe() -> dict:
            module = gen_module()
            sw_conn = SWConnection.get_instance()
            app = sw_conn.get_app()
            doc = app.ActiveDoc if app is not None else None
            if doc is None:
                raise SWError("沒有開啟的文件")

            out: dict = {}
            try:
                pref = bind(app, module.ISldWorks)
                out["sw_display_style"] = pref.GetUserPreferenceIntegerValue(245)
            except Exception as e:  # noqa: BLE001 - 診斷用，失敗照樣回報
                out["sw_display_style"] = repr(e)

            active_view = getattr(doc, "ActiveView", None)
            for name, iface, obj in (
                ("ModelDoc2", module.IModelDoc2, doc),
                ("ModelView", module.IModelView, active_view),
                ("Extension", module.IModelDocExtension,
                 getattr(doc, "Extension", None)),
            ):
                if obj is None:
                    out[name] = f"{name} 不可用"
                    continue
                try:
                    bound = bind(obj, iface)
                    out[name] = sorted(
                        n for n in dir(bound)
                        if any(k in n.lower() for k in
                               ("display", "shade", "style", "wire", "hidden", "facet"))
                    )
                except Exception as e:  # noqa: BLE001
                    out[name] = repr(e)

            try:
                out["SetDisplayMode_sig"] = str(
                    inspect.signature(module.IModelDocExtension.SetDisplayMode)
                )
            except Exception as e:  # noqa: BLE001
                out["SetDisplayMode_sig"] = repr(e)
            return out

        try:
            return json.dumps(await sw.execute(_probe), ensure_ascii=False)
        except SWError as e:
            raise ToolError(f"probe_display_api 失敗: {e}")


def should_use_base64(output_mode: str, file_size: int, max_size: int) -> bool:
    """判斷截圖應使用 base64 或 SMB。供外部測試呼叫。"""
    if output_mode == "base64":
        return True
    if output_mode == "smb":
        return False
    return file_size <= max_size


JPEG_QUALITY = 85


def _bmp_to_jpeg(bmp_path: str, jpeg_path: str, autocrop: bool = False) -> None:
    """將 BMP 轉為 JPEG。"""
    from PIL import Image

    img = Image.open(bmp_path)
    img = img.convert("RGB")
    if autocrop:
        # SaveBMP 會依固定寬高比留大量空白；用背景色判定邊界後裁掉，
        # 讓模型填滿畫面（保留少量邊距）。
        bg = img.getpixel((0, 0))
        diff = Image.new("RGB", img.size, bg)
        from PIL import ImageChops

        bbox = ImageChops.difference(img, diff).getbbox()
        if bbox:
            pad = 12
            left = max(0, bbox[0] - pad)
            upper = max(0, bbox[1] - pad)
            right = min(img.width, bbox[2] + pad)
            lower = min(img.height, bbox[3] + pad)
            if right - left > 16 and lower - upper > 16:
                img = img.crop((left, upper, right, lower))
    img.save(jpeg_path, "JPEG", quality=JPEG_QUALITY, optimize=True)


def _server_to_client_path(server_path: str) -> str:
    """將 server 端路徑轉為 client 端可存取的路徑。"""
    if not config.SMB_CLIENT_PATH:
        return server_path
    return server_path.replace(config.SMB_SHARE_PATH, config.SMB_CLIENT_PATH, 1)


def _euler_to_transform_array(
    x_deg: float, y_deg: float, z_deg: float, r_deg: float = 0.0
) -> list[float]:
    """Euler XYZ extrinsic rotation → SolidWorks MathTransform 16-element array.

    旋轉順序：Rz(roll) * Rz(z) * Ry(y) * Rx(x)，其中 roll 是最後套用的
    螢幕平面轉正角，用來把傾斜的方框轉回正立。

    Array layout: [R00,R01,R02,0, R10,R11,R12,0, R20,R21,R22,0, Tx,Ty,Tz,Scale]
    """
    x = math.radians(x_deg)
    y = math.radians(y_deg)
    z = math.radians(z_deg)
    r = math.radians(r_deg)

    cx, sx = math.cos(x), math.sin(x)
    cy, sy = math.cos(y), math.sin(y)
    cz, sz = math.cos(z), math.sin(z)
    cr, sr = math.cos(r), math.sin(r)

    base = [
        [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
        [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
        [-sy,     cy * sx,                cy * cx],
    ]
    # roll（繞視線軸旋轉）套在最後
    roll = [[cr, -sr, 0.0], [sr, cr, 0.0], [0.0, 0.0, 1.0]]
    m = [
        [sum(roll[i][k] * base[k][j] for k in range(3)) for j in range(3)]
        for i in range(3)
    ]

    return [
        m[0][0], m[0][1], m[0][2], 0.0,
        m[1][0], m[1][1], m[1][2], 0.0,
        m[2][0], m[2][1], m[2][2], 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def _set_display_style(doc, style: int) -> None:
    """用 IModelDocExtension.SetDisplayMode 切換顯示樣式（1 線架構/3 著色/6 移除隱藏線）。

    `bind()` 與 `CastTo` 對 Extension 都會失敗（makepy 無法自動化），
    因此直接 QueryInterface 後手動包成 gen_py 介面類別。
    """
    import pythoncom

    module = gen_module()
    ext_obj = doc.Extension
    ole = ext_obj._oleobj_ if hasattr(ext_obj, "_oleobj_") else ext_obj
    ext = module.IModelDocExtension(
        ole.QueryInterface(pythoncom.IID_IDispatch)
    )
    # SetDisplayMode 的第二參數被宣告成必填 COM 物件（無法從 Python 給），
    # 直接改寫可讀寫的 DisplayMode 屬性。
    ext.DisplayMode = style
    got = ext.DisplayMode
    if got != style:
        raise RuntimeError(f"DisplayMode 未生效（目前 {got}）")


def _enlarge_window(min_px: int = 2200) -> None:
    """把 SolidWorks 主視窗放大到至少 min_px 見方。

    SaveBMP 只擷取 OpenGL 視窗區域，寬度參數不會把畫面「放大」，所以視窗
    太小時截圖永遠只有幾百像素。放大視窗後再截圖才會得到高解析度畫面。
    """
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:  # pragma: no cover
        return

    user32 = ctypes.windll.user32
    # 「SOLIDWORKS」是外框，真正的圖形區是標題帶文件名的子視窗；
    # SaveBMP 只擷取後者，所以要針對它調整大小。
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(h, _):
        n = user32.GetWindowTextLengthW(h)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, buf, n + 1)
            txt = buf.value
            if txt.startswith("SOLIDWORKS") and "[" in txt:
                found.append(h)
        return True

    user32.EnumWindows(_cb, 0)
    hwnd = found[0] if found else 0
    if not hwnd:
        hwnd = user32.FindWindowW(None, "SOLIDWORKS")
    if not hwnd:
        logger.warning("找不到 SolidWorks 主視窗，維持原視窗大小")
        return

    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w >= min_px and h >= min_px:
        return
    try:
        # SWP_NOZORDER=4：只改大小，保留位置與 Z 順序
        user32.SetWindowPos(hwnd, 0, 0, 0, max(w, min_px), max(h, min_px), 4)
        user32.SetWindowPos(hwnd, 0, 0, 0, max(w, min_px), max(h, min_px), 4)
    except Exception as e:  # pragma: no cover - 非致命
        logger.warning("放大 SolidWorks 視窗失敗: %s", e)


def _ensure_shaded(doc, arr=None):
    """把活動視圖切回著色模式（截圖用，失敗不致命）。

    回傳 early-bound 的 `IModelDoc2`，呼叫端應繼續使用它：截圖前後若拿
    late-bound 物件再 `bind()` 一次，gen_py 會拋 `BindingError`。
    """
    notes = []
    try:
        module = gen_module()
    except Exception as e:  # pragma: no cover
        logger.warning("_ensure_shaded 取模組失敗: %s", e)
        return doc

    try:
        bound = bind(doc, module.IModelDoc2)
    except Exception as e:  # pragma: no cover
        logger.warning("_ensure_shaded 綁定文件失敗: %s", e)
        return doc

    # 這條顯示管線在不同 SP 差異很大：ViewDisplayShaded 會回報成功但
    # 不改變 SaveBMP 的輸出，必須「關掉再開」才會真正重畫。
    model_view = bind(bound.ActiveView, module.IModelView)
    try:
        # swViewDisplayMode_e 的 2 是「移除隱藏線」，設成 2 截出來會是線框圖。
        model_view.DisplayMode = SW_VIEW_DISPLAY_SHADED_WITH_EDGES
        notes.append("DisplayMode=5(shaded+edges)")
    except Exception as e:  # noqa: BLE001
        notes.append(f"DisplayMode={e}")
    for label, fn in (
        ("ViewDisplayShaded", bound.ViewDisplayShaded),
        ("EditRebuild3", bound.EditRebuild3),
        ("GraphicsRedraw2", bound.GraphicsRedraw2),
    ):
        try:
            fn()
            notes.append(f"{label}=ok")
        except Exception as e:
            notes.append(f"{label}={e}")

    # 只有自訂角度（Orientation3）才需要補這一步：它會讓視圖停在
    # 「三角網格快取」狀態，必須關掉著色再重開才會真正重畫。
    # 標準視角若也跑這段，反而會把乾淨的著色畫面打成三角網格。
    if arr is not None:
        try:
            bound.ViewDisplayShaded()
            model_view.DisplayMode = SW_VIEW_DISPLAY_SHADED_WITH_EDGES
            bound.GraphicsRedraw2()
            notes.append("repaint=ok")
        except Exception as e:  # noqa: BLE001
            notes.append(f"repaint={e}")
        # Orientation3 寫回後，ModelView.DisplayMode 會被重設成 4（三角網格），
        # 只靠 ModelView 設不回來；文件層的 Extension.DisplayMode 才是實際
        # 決定 SaveBMP 著色與否的那一個。
        for label, fn in (
            ("ext.SetDisplayMode", lambda: bind(
                bound.Extension, module.IModelDocExtension
            ).SetDisplayMode(2)),
            ("ext.DisplayMode", lambda: setattr(
                bind(bound.Extension, module.IModelDocExtension),
                "DisplayMode", 2,
            )),
        ):
            try:
                fn()
                notes.append(f"{label}=ok")
                break
            except Exception as e:  # noqa: BLE001
                notes.append(f"{label}={e}")
    try:
        notes.append(f"DisplayMode_now={model_view.DisplayMode}")
    except Exception as e:
        notes.append(f"DisplayMode_now={e}")
    logger.warning("_ensure_shaded: %s", "; ".join(notes))
    return bound


def _apply_orientation(doc, orientation: dict):
    """用歐拉角把模型轉到任意視角，回傳 early-bound 的 `IModelDoc2`。

    late-binding 下 SetViewOrientation3 會回 False，因此改用 early-binding：
    ModelView.Orientation3 取 IMathTransform，填入 4x4 矩陣後再寫回。
    """
    module = gen_module()
    bound = bind(doc, module.IModelDoc2)
    bound.ShowNamedView2("", STANDARD_VIEWS["front"])

    arr = _euler_to_transform_array(
        float(orientation.get("x", 0.0)),
        float(orientation.get("y", 0.0)),
        float(orientation.get("z", 0.0)),
        float(orientation.get("r", 0.0)),
    )

    model_view = bind(bound.ActiveView, module.IModelView)
    transform = model_view.Orientation3
    transform.ArrayData = VARIANT(VT_ARRAY | VT_R8, arr)
    model_view.Orientation3 = transform

    # 設定方向會把顯示模式打回線架構，所以著色要在「設定方向之後」再下一次。
    _ensure_shaded(bound, arr)
    bound.ViewZoomtofit2()
    return bound


def _capture_view(
    views: list[str],
    doc_name: str | None,
    resolution: str,
    orientation: dict | None = None,
) -> dict:
    """COM 操作：多角度 3D 模型截圖。"""

    # resolve_document 對明確路徑會用 ActivateDoc3 啟用目標；SaveBMP 會截取該文件。
    resolved = resolve_document(doc_name, allow_open=False)
    doc = resolved["doc"]

    # --- 確認非 Drawing ---
    if doc.GetType == SW_DOC_DRAWING:
        raise SWError("capture_view 不適用 Drawing，請用 capture_drawing")

    custom_requested = any(v.strip().lower() == "custom" for v in views)
    if custom_requested and orientation is None:
        raise SWError('views 含 "custom" 時必須指定 orientation')

    # --- 驗證 views ---
    valid_views, invalid_views = validate_views(
        [v for v in views if v.strip().lower() != "custom"]
    )
    if custom_requested:
        valid_views.insert(0, "custom")
    if not valid_views:
        raise SWError(f"沒有有效的視圖名稱: {views}")

    # --- 文件名稱 ---
    path_name = doc.GetPathName
    if path_name:
        doc_display_name = os.path.basename(path_name)
        name_stem = os.path.splitext(doc_display_name)[0]
    else:
        doc_display_name = doc.GetTitle
        name_stem = doc_display_name.replace(" ", "_")

    width = 800 if resolution == "low" else 2000
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    captures = []
    tmp_dir = tempfile.mkdtemp(prefix="sw_mcp_view_")

    try:
        for view_name in valid_views:
            try:
                if view_name == "custom":
                    bound = _apply_orientation(doc, orientation)
                else:
                    bound = bind(doc, gen_module().IModelDoc2)
                    bound.ShowNamedView2("", STANDARD_VIEWS[view_name])
                    _ensure_shaded(bound)
                doc.ViewZoomtofit2()
                # SaveBMP 抓的是 OpenGL 畫面，需強制重繪才會反映顯示模式
                try:
                    bound.GraphicsRedraw2()
                except Exception as e:  # pragma: no cover - 非致命
                    logger.warning("GraphicsRedraw2 失敗: %s", e)

                bmp_path = os.path.join(tmp_dir, f"{view_name}.bmp")
                jpeg_path = os.path.join(tmp_dir, f"{view_name}.jpg")

                _enlarge_window()
                doc.SaveBMP(bmp_path, width, 0)

                if not os.path.exists(bmp_path):
                    captures.append({"view": view_name, "error": "SaveBMP 未產生檔案"})
                    continue

                _bmp_to_jpeg(bmp_path, jpeg_path, autocrop=True)

                smb_filename = f"{name_stem}_{view_name}_{timestamp}.jpg"
                smb_path = os.path.join(config.SMB_SHARE_PATH, smb_filename)
                os.makedirs(config.SMB_SHARE_PATH, exist_ok=True)
                shutil.copy2(jpeg_path, smb_path)

                client_path = _server_to_client_path(smb_path)
                captures.append({
                    "view": view_name,
                    "path": client_path,
                    "size_bytes": os.path.getsize(smb_path),
                })
            except Exception as e:
                logger.warning("capture_view %s failed: %s", view_name, e)
                captures.append({"view": view_name, "error": str(e)})
                try:
                    with open(os.path.join(
                        config.SMB_SHARE_PATH, "_capture_view_debug.txt"
                    ), "a", encoding="utf-8") as fh:
                        fh.write(f"{view_name}: {e!r}\n")
                except Exception:
                    pass

        # 還原視角到 isometric
        try:
            doc.ShowNamedView2("", STANDARD_VIEWS["isometric"])
            doc.ViewZoomtofit2()
        except Exception:
            pass

        # 加入無效 view 名稱
        for inv in invalid_views:
            captures.append({"view": inv, "error": f"unknown view: {inv}"})

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    success_count = sum(1 for c in captures if "path" in c)
    if success_count == 0:
        raise SWError("所有視圖截圖都失敗")

    return {
        "doc_name": doc_display_name,
        "total_views": success_count,
        "captures": captures,
    }


def _log_dbg(msg: str) -> None:
    """診斷用記錄（寫入 SMB 分享目錄，方便從 client 端讀取）。"""
    try:
        with open(os.path.join(
            config.SMB_SHARE_PATH, "_capture_view_debug.txt"
        ), "a", encoding="utf-8") as fh:
            fh.write(msg + "\n")
    except Exception:
        pass


def _capture_drawing(resolution: str) -> dict:
    sw_conn = SWConnection.get_instance()
    doc = sw_conn.get_active_doc()

    # 若活動文件不是工程圖（例如建立視圖後切回模型），切到第一份工程圖；
    # 否則 SaveBMP 會截到模型視窗，得到空白或錯圖。
    try:
        if doc is None or doc.GetType != SW_DOC_DRAWING:
            app = sw_conn.get_app()
            docs = [c for c in (app.GetDocuments() or []) if c is not None]
            _log_dbg(f"capture_drawing switch: active_type={getattr(doc, 'GetType', None)} "
                     f"docs={[(d.GetTitle, d.GetType) for d in docs]}")
            for candidate in docs:
                if candidate.GetType == SW_DOC_DRAWING:
                    app.ActivateDoc3(candidate.GetTitle, False, 0)
                    doc = sw_conn.get_active_doc()
                    _log_dbg(f"capture_drawing switched to {doc.GetTitle}")
                    break
    except Exception as e:  # noqa: BLE001
        logger.warning("切換到工程圖失敗（非致命）: %s", e)

    width = 800 if resolution == "low" else 2000

    tmp_dir = tempfile.mkdtemp(prefix="sw_mcp_")
    bmp_path = os.path.join(tmp_dir, "capture.bmp")
    jpeg_path = os.path.join(tmp_dir, "capture.jpg")

    try:
        doc.SaveBMP(bmp_path, width, 0)

        if not os.path.exists(bmp_path):
            raise SWError("截圖失敗：SaveBMP 未產生檔案")

        _bmp_to_jpeg(bmp_path, jpeg_path)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        title = doc.GetTitle.replace(" ", "_")
        smb_filename = f"{title}_{timestamp}.jpg"
        smb_path = os.path.join(config.SMB_SHARE_PATH, smb_filename)

        os.makedirs(config.SMB_SHARE_PATH, exist_ok=True)
        shutil.copy2(jpeg_path, smb_path)

        client_path = _server_to_client_path(smb_path)

        return {
            "path": client_path,
            "size_bytes": os.path.getsize(smb_path),
            "status": "saved",
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _save_as_pdf(output_path: str | None) -> dict:
    sw_conn = SWConnection.get_instance()
    doc = sw_conn.get_active_doc()

    if doc.GetType != SW_DOC_DRAWING:
        raise SWError("save_as_pdf 僅適用於工程圖")
    if output_path is None:
        title = doc.GetTitle.replace(" ", "_")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = os.path.join(
            config.SMB_SHARE_PATH,
            f"{title}_{timestamp}.pdf",
        )

    output_path = os.path.abspath(output_path)
    if os.path.exists(output_path):
        raise SWError(f"PDF 輸出檔已存在：{output_path}")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    module = gen_module()
    extension = bind(doc.Extension, module.IModelDocExtension)
    app = bind(sw_conn.get_app(), module.ISldWorks)
    export_data = app.GetExportFileData(1)  # swExportPdfData
    try:
        result = extension.SaveAs3(
            output_path,
            0,
            1,      # swSaveAsOptions_Silent
            export_data,
            None,
            0,
            0,
        )
        api = "SaveAs3"
    except Exception:
        result = extension.SaveAs2(
            output_path,
            0,
            1,
            export_data,
            "",
            False,
            0,
            0,
        )
        api = "SaveAs2"

    if not os.path.exists(output_path):
        raise SWError(f"PDF 輸出失敗: {output_path}；COM={result!r}")

    return {
        "path": _server_to_client_path(output_path),
        "size_bytes": os.path.getsize(output_path),
        "status": "saved",
        "api": api,
    }


def _save_drawing(file_path: str | None) -> dict:
    """儲存作用中工程圖。

    SW 2024 實測：late-bound `IModelDoc2::Save3` 拋「類型不符」（byref
    Errors/Warnings），`Extension.SaveAs3` 只傳 3 個參數會拋「參數數目無效」。
    改用 `save_document` 已在真機驗證過的 `IModelDoc2::SaveAs(path)`，並以
    檔案修改時間判定成功。
    """
    sw_conn = SWConnection.get_instance()
    doc = sw_conn.get_active_doc()
    if doc is None or doc.GetType != SW_DOC_DRAWING:
        raise SWError("save_drawing 僅適用於作用中的工程圖")

    current = str(doc.GetPathName or "")
    target = os.path.abspath(file_path) if file_path else current
    if not target:
        raise SWError("工程圖尚未存檔，請指定 file_path")
    os.makedirs(os.path.dirname(target), exist_ok=True)

    before = os.path.getmtime(target) if os.path.exists(target) else None
    try:
        saved = bool(doc.SaveAs(target))
    except Exception as exc:  # noqa: BLE001
        raise SWError(f"SaveAs 失敗：{exc}") from exc
    after = os.path.getmtime(target) if os.path.exists(target) else None
    if not saved or after is None or (before is not None and after < before):
        raise SWError(f"工程圖未寫入：{target}")

    return {
        "path": target,
        "size_bytes": os.path.getsize(target),
        "status": "saved",
    }
