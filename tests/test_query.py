"""測試 Tier 1 唯讀查詢工具，不需要真正的 SolidWorks。

COM 物件全部以 MagicMock 模擬；重點在驗證：
- 屬性 vs 方法的呼叫形式（late-binding 下極易出錯）
- COM 回傳值的解析（box、ScaleRatio、慣性張量、-1 哨兵值）
- 錯誤路徑與 JSON 輸出
"""

import json
from unittest.mock import MagicMock, patch

import pytest

try:
    from tools import query as q
    from tools import query_common

    HAS_PYWIN32 = True
except ImportError:
    HAS_PYWIN32 = False

pytestmark = pytest.mark.skipif(
    not HAS_PYWIN32, reason="需要 pywin32（僅在 SW 主機上可用）"
)


# --------------------------------------------------------------------------
# query_common
# --------------------------------------------------------------------------


def test_to_list_handles_none_and_scalars():
    assert query_common.to_list(None) == []
    assert query_common.to_list((1, 2)) == [1, 2]
    assert query_common.to_list(5) == [5]


def test_rnd_rounds_and_tolerates_bad_input():
    assert query_common.rnd(0.1234567891) == 0.123456789
    assert query_common.rnd("0.5") == 0.5
    assert query_common.rnd(None) is None
    assert query_common.rnd("abc") is None


def test_measure_value_maps_sentinel_to_none():
    """SW 對不適用的量測欄位回傳 -1，必須轉成 None 而不是實際數值。"""
    assert query_common.measure_value(-1.0) is None
    assert query_common.measure_value(-1) is None
    assert query_common.measure_value(0.0) == 0.0
    assert query_common.measure_value(0.00120613) == 0.001206


def test_box_to_dict_computes_size_and_center():
    box = (-1.0, -2.0, -3.0, 1.0, 2.0, 3.0)
    result = query_common.box_to_dict(box)
    assert result["min"] == [-1.0, -2.0, -3.0]
    assert result["max"] == [1.0, 2.0, 3.0]
    assert result["size"] == [2.0, 4.0, 6.0]
    assert result["center"] == [0.0, 0.0, 0.0]


def test_box_to_dict_rejects_wrong_length():
    assert query_common.box_to_dict((1, 2, 3)) is None
    assert query_common.box_to_dict(None) is None


def test_safe_get_and_safe_call_swallow_com_errors():
    class Obj:
        good = 42

        def bad(self):
            raise RuntimeError("com error")

    obj = Obj()

    assert query_common.safe_get(obj, "good") == 42
    assert query_common.safe_get(obj, "missing", default="d") == "d"
    assert query_common.safe_call(obj, "bad", default="d") == "d"


# --------------------------------------------------------------------------
# 共用 fixture：假的文件物件
# --------------------------------------------------------------------------


@pytest.fixture
def fake_doc():
    """建立一個零件文件的 mock。"""
    doc = MagicMock()
    doc.GetType = 1  # SW_DOC_PART
    doc.GetTitle = "part1.sldprt"
    doc.GetPathName = "C:/tmp/part1.sldprt"
    doc.GetConfigurationNames = ("Default",)
    return doc


@pytest.fixture
def resolve_to(fake_doc):
    """把 resolve_document 換成固定回傳 fake_doc。"""
    payload = {
        "doc": fake_doc,
        "path": fake_doc.GetPathName,
        "source": "open",
        "errors": 0,
        "warnings": 0,
    }
    with patch.object(q, "resolve_document", return_value=payload):
        yield payload


# --------------------------------------------------------------------------
# get_custom_properties
# --------------------------------------------------------------------------


def test_custom_properties_reads_via_get2(fake_doc, resolve_to):
    """Get2 傳回 None 但仍回填 byref，必須靠回填值判斷結果。"""
    cpm = MagicMock()
    cpm.GetNames = ("part_no",)
    cpm.GetType2.return_value = 30

    def fake_get2(name, val, res):
        val.value = "BRG-001"
        res.value = "BRG-001"
        return None  # 實測 SolidWorks 就是回傳 None

    cpm.Get2.side_effect = fake_get2
    fake_doc.Extension.CustomPropertyManager.return_value = cpm

    result = q._get_custom_properties(None, None)

    assert result["available_configs"] == ["Default"]
    props = result["configs"][0]["properties"]
    assert props == [
        {
            "name": "part_no",
            "value": "BRG-001",
            "resolved": "BRG-001",
            "type": "text",
            "is_linked": False,
        }
    ]
    assert result["total_properties"] == 1


def test_custom_properties_detects_linked_property(fake_doc, resolve_to):
    """值與解析結果不同代表連結到模型屬性。"""
    cpm = MagicMock()
    cpm.GetNames = ("weight",)
    cpm.GetType2.return_value = 30

    def fake_get2(name, val, res):
        val.value = '"SW-Mass@part1.sldprt"'
        res.value = "1.25"
        return None

    cpm.Get2.side_effect = fake_get2
    fake_doc.Extension.CustomPropertyManager.return_value = cpm

    prop = q._get_custom_properties(None, None)["configs"][0]["properties"][0]
    assert prop["resolved"] == "1.25"
    assert prop["is_linked"] is True


def test_custom_properties_handles_no_properties(fake_doc, resolve_to):
    cpm = MagicMock()
    cpm.GetNames = None
    fake_doc.Extension.CustomPropertyManager.return_value = cpm

    result = q._get_custom_properties(None, None)
    assert result["configs"][0]["count"] == 0
    assert result["total_properties"] == 0


def test_custom_properties_restricts_to_requested_config(fake_doc, resolve_to):
    cpm = MagicMock()
    cpm.GetNames = ()
    fake_doc.Extension.CustomPropertyManager.return_value = cpm

    result = q._get_custom_properties(None, "Default")
    assert [c["config"] for c in result["configs"]] == ["Default"]


# --------------------------------------------------------------------------
# get_mass_properties
# --------------------------------------------------------------------------


def test_mass_properties_parses_tensor(fake_doc, resolve_to):
    """CreateMassProperty2 是屬性；GetMomentOfInertia 需一個座標系索引參數。"""
    mass_prop = MagicMock()
    mass_prop.Mass = 0.112236403
    mass_prop.Volume = 0.000112236
    mass_prop.SurfaceArea = 0.042030229
    mass_prop.Density = 1000.0
    mass_prop.CenterOfMass = (-1.1e-05, 0.0, 0.0)
    mass_prop.GetMomentOfInertia.return_value = (
        0.0002298, 0.0, 0.0,
        0.0, 0.0001244, 0.0,
        0.0, 0.0, 0.0001244,
    )
    fake_doc.Extension.CreateMassProperty2 = mass_prop

    result = q._get_mass_properties(None, None)

    assert result["mass"] == 0.112236403
    assert result["density"] == 1000.0
    assert result["center_of_mass"] == [-1.1e-05, 0.0, 0.0]
    inertia = result["moment_of_inertia"]
    assert inertia["Lxx"] == 0.00023
    assert inertia["Lyy"] == 0.000124
    assert inertia["Lzz"] == 0.000124
    assert inertia["tensor"][1][1] == 0.000124
    mass_prop.GetMomentOfInertia.assert_called_once_with(0)


def test_mass_properties_raises_when_unavailable(fake_doc, resolve_to):
    fake_doc.Extension.CreateMassProperty2 = None
    with pytest.raises(q.SWError, match="CreateMassProperty2"):
        q._get_mass_properties(None, None)


# --------------------------------------------------------------------------
# get_bounding_box
# --------------------------------------------------------------------------


def test_bounding_box_unions_bodies(fake_doc, resolve_to):
    body1 = MagicMock()
    body1.GetBodyBox.return_value = (-1, -1, -1, 1, 1, 1)
    body1.Name = "B1"
    body2 = MagicMock()
    body2.GetBodyBox.return_value = (0, 0, 0, 4, 2, 2)
    body2.Name = "B2"
    fake_doc.GetBodies2.return_value = (body1, body2)

    result = q._get_bounding_box(None, True)

    assert result["body_count"] == 2
    assert result["total_box"]["min"] == [-1, -1, -1]
    assert result["total_box"]["max"] == [4, 2, 2]
    assert result["total_box"]["size"] == [5, 3, 3]
    assert [b["name"] for b in result["bodies"]] == ["B1", "B2"]


def test_bounding_box_can_omit_bodies(fake_doc, resolve_to):
    body = MagicMock()
    body.GetBodyBox.return_value = (0, 0, 0, 1, 1, 1)
    fake_doc.GetBodies2.return_value = (body,)

    result = q._get_bounding_box(None, False)
    assert "bodies" not in result
    assert result["total_box"]["size"] == [1, 1, 1]


def test_bounding_box_rejects_drawing(fake_doc, resolve_to):
    fake_doc.GetType = 3  # SW_DOC_DRAWING
    with pytest.raises(q.SWError, match="工程圖"):
        q._get_bounding_box(None, True)


def test_bounding_box_notes_unresolved_assembly(fake_doc, resolve_to):
    fake_doc.GetType = 2  # SW_DOC_ASSEMBLY
    fake_doc.GetBodies2.return_value = None
    fake_doc.GetBodies = MagicMock(return_value=None)

    result = q._get_bounding_box(None, True)
    assert result["body_count"] == 0
    assert result["total_box"] is None
    assert "輕量化" in result["note"]


# --------------------------------------------------------------------------
# list_sheets_and_views
# --------------------------------------------------------------------------


@pytest.fixture
def fake_drawing(fake_doc):
    fake_doc.GetType = 3
    fake_doc.GetSheetNames = ("Sheet1",)
    return fake_doc


def test_list_sheets_reads_views(fake_drawing, resolve_to):
    """GetViews 是屬性；GetName() 是方法；尺寸只能用 GetSize 讀。"""
    view = MagicMock()
    view.Name = "Drawing View3"
    view.Type = 7
    view.ScaleRatio = (1.0, 2.0)
    view.GetReferencedModelName = "C:/tmp/part.sldprt"
    view.ReferencedConfiguration = "Default"
    view.GetDimensionCount = 5
    view.IsModelLoaded = True

    sheet = MagicMock()
    sheet.GetName = lambda: "Sheet1"  # 實機是方法，屬性讀不到
    sheet.GetSheetFormatName = ""
    sheet.GetProperties = (2.0, 13.0, 1.0, 2.0, 1.0, 0.43, 0.28)

    # ISheet::GetSize(code, byref width, byref height)，回傳紙張代碼
    def fake_get_size(width, height):
        width.value = 0.297  # A4 橫放（swDwgPaperA4size = 6）
        height.value = 0.210
        return 6

    sheet.GetSize.side_effect = fake_get_size
    sheet.GetViews = (view,)
    fake_drawing.Sheet.return_value = sheet

    result = q._list_sheets_and_views(None, True)

    assert result["sheet_count"] == 1
    info = result["sheets"][0]
    assert info["name"] == "Sheet1"
    # GetProperties 的前兩碼（2.0, 13.0）不是寬高，改用 GetSize 的實測值
    assert info["size"]["width"] == 0.297
    assert info["size"]["height"] == 0.210
    assert info["size"]["unit"] == "m"
    assert info["size"]["paper"] == "A4"
    assert info["view_count"] == 1

    view_info = info["views"][0]
    assert view_info["scale"]["ratio"] == [1.0, 2.0]
    assert view_info["scale"]["decimal"] == 0.5
    assert view_info["referenced_model"] == "C:/tmp/part.sldprt"
    assert view_info["dimension_count"] == 5


def test_list_sheets_handles_detail_view_scale(fake_drawing, resolve_to):
    view = MagicMock()
    view.Name = "細部放大圖 B"
    view.ScaleRatio = (2.0, 1.0)
    view.GetReferencedModelName = "C:/tmp/part.sldprt"

    sheet = MagicMock()
    sheet.GetName = "Sheet1"
    sheet.GetProperties = ()
    sheet.GetViews = (view,)
    fake_drawing.Sheet.return_value = sheet

    result = q._list_sheets_and_views(None, True)
    assert result["sheets"][0]["views"][0]["scale"]["decimal"] == 2.0


def test_list_sheets_can_skip_views(fake_drawing, resolve_to):
    sheet = MagicMock()
    sheet.GetName = "Sheet1"
    sheet.GetProperties = ()
    fake_drawing.Sheet.return_value = sheet

    result = q._list_sheets_and_views(None, False)
    assert result["sheets"][0]["views"] == []


def test_list_sheets_rejects_part(fake_doc, resolve_to):
    with pytest.raises(q.SWError, match="工程圖"):
        q._list_sheets_and_views(None, True)


# --------------------------------------------------------------------------
# get_document_info
# --------------------------------------------------------------------------


def test_document_info_reports_health(fake_doc, resolve_to):
    ext = MagicMock()
    ext.NeedsRebuild2 = 1
    ext.GetWhatsWrongCount = 1
    ext.GetWhatsWrong = lambda: (("Rebuild errors",), (7,))
    fake_doc.Extension = ext
    config_mgr = MagicMock()
    config_mgr.ActiveConfiguration.Name = "Default"
    fake_doc.ConfigurationManager = config_mgr
    fake_doc.GetSaveFlag = False

    result = q._get_document_info(None)

    assert result["type"] == "part"
    assert result["configurations"] == ["Default"]
    assert result["active_configuration"] == "Default"
    assert result["needs_rebuild"] is True
    assert result["whats_wrong_count"] == 1


def test_document_info_unbuilt_document(fake_doc, resolve_to):
    """尚未存檔的文件 PathName 為空字串，is_saved 應為 False。"""
    fake_doc.GetPathName = ""
    resolve_to["path"] = ""
    fake_doc.Extension.GetWhatsWrongCount = 0
    fake_doc.Extension.NeedsRebuild2 = 0
    fake_doc.ConfigurationManager = None

    result = q._get_document_info(None)
    assert result["is_saved"] is False
    assert result["active_configuration"] is None


# --------------------------------------------------------------------------
# measure
# --------------------------------------------------------------------------


def test_select_entities_appends_multiple_named_entities(monkeypatch, fake_doc):
    calls = []

    def fake_select(ext, name, entity_type, append=False):
        calls.append((name, entity_type, append))
        return entity_type == "EDGE"

    monkeypatch.setattr(q, "_select_by_id", fake_select)
    selected = q._select_entities(fake_doc, fake_doc.Extension, ["Edge1", "Edge2"])

    assert selected == 2
    assert calls == [("Edge1", "EDGE", False), ("Edge2", "EDGE", True)]


def test_select_entities_supports_face_indexes(monkeypatch, fake_doc):
    faces = [MagicMock(), MagicMock()]
    picked = []
    monkeypatch.setattr(q, "model_faces", lambda doc: faces)
    monkeypatch.setattr(
        q, "select", lambda entity, append=False: picked.append((entity, append)) or True
    )

    selected = q._select_entities(
        fake_doc, fake_doc.Extension, ["face:0", "face:1"]
    )

    assert selected == 2
    assert picked == [(faces[0], False), (faces[1], True)]


def test_select_entities_rejects_out_of_range_index(monkeypatch, fake_doc):
    monkeypatch.setattr(q, "model_edges", lambda doc: [MagicMock()])
    with pytest.raises(q.SWError, match="超出範圍"):
        q._select_entities(fake_doc, fake_doc.Extension, ["edge:2"])


def test_measure_returns_distance(fake_doc, resolve_to):
    """Calculate 是布林屬性；未適用的欄位為 -1，應轉成 None。"""
    measure = MagicMock()
    measure.Calculate = True
    measure.Distance = 0.00120613
    measure.NormalDistance = -1.0
    measure.CenterDistance = -1.0
    measure.Angle = -1.0
    measure.Length = -1.0
    measure.Perimeter = -1.0
    measure.Area = -1.0
    measure.TotalArea = -1.0
    measure.Diameter = -1.0
    measure.Radius = -1.0
    measure.DeltaX = -1.0
    measure.DeltaY = -1.0
    measure.DeltaZ = -1.0
    measure.IsParallel = False
    measure.IsPerpendicular = False
    measure.IsIntersect = False
    fake_doc.Extension.CreateMeasure = measure

    with patch.object(q, "_activate", return_value=True):
        result = q._measure(None, [], True)

    assert result["calculated"] is True
    assert result["distance"] == 0.001206
    assert result["normal_distance"] is None
    assert result["angle"] is None
    assert result["delta"] == [None, None, None]


def test_measure_reports_failure_without_fake_numbers(fake_doc, resolve_to):
    measure = MagicMock()
    measure.Calculate = False
    fake_doc.Extension.CreateMeasure = measure

    with patch.object(q, "_activate", return_value=True):
        result = q._measure(None, [], True)

    assert result["calculated"] is False
    assert "error" in result
    assert "distance" not in result


def test_measure_activates_document(fake_doc, resolve_to):
    """IMeasure 只對作用中文件有效，必須先切換。"""
    measure = MagicMock()
    measure.Calculate = True
    fake_doc.Extension.CreateMeasure = measure

    with patch.object(q, "_activate", return_value=True) as activate:
        q._measure(None, [], True)
    activate.assert_called_once_with(fake_doc)


# --------------------------------------------------------------------------
# 工具註冊
# --------------------------------------------------------------------------


def test_register_tools_adds_six_tools():
    mcp = MagicMock()
    mcp.tool.return_value = MagicMock(side_effect=lambda fn: fn)
    sw = MagicMock()

    q.register_tools(mcp, sw)

    # @mcp.tool() 為不帶參數的裝飾器，因此工具名稱就是被裝飾的函式名稱
    decorated = [
        args[0].__name__
        for args, _ in mcp.tool.return_value.call_args_list
        if args
    ]
    assert set(decorated) == {
        "get_custom_properties",
        "get_mass_properties",
        "get_bounding_box",
        "list_sheets_and_views",
        "get_document_info",
        "measure",
    }
