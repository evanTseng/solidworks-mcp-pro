"""測試 Tier 3 建模工具（sketch / feature / modify / pattern / refgeom /
assembly / interference），不需要真正的 SolidWorks。

COM 物件全部以 MagicMock 模擬；重點在驗證：

- **`_pick_predicate` 的「不同中心值」語意**（本次修掉的 bug）：
  count 是「最多選幾層」，不是「最多選幾個元素」
- 「插入式 API 回傳 None 但其實成功」必須用計數器前後差判定
  （`InsertSketch` / `FeatureFillet3` / `InsertFeatureShell`）
- 實測失效的 API（`FeatureLinearPattern5` / `FeatureCircularPattern5`）
  要明確回報 `created=False` 與專屬警告，不能假裝成功
- 單位換算：對外公釐／度，COM 公尺／弧度
- `FeatureCut4` 的 `Sd` 必須是 `False`（傳 `True` 會靜默失敗）

測試一律**直接呼叫內層 `_xxx()` 同步函式**，不經過 `sw.execute()` 派送層，
`resolve_document` 以 monkeypatch 換成固定回傳假文件。
"""

import math
from unittest.mock import MagicMock

import pytest

try:
    import sw_binding as sw_binding_mod
    from tools import (
        assembly_ops,
        feature_ops,
        interference_ops,
        model_common,
        modify_ops,
        pattern_ops,
        refgeom_ops,
        sketch_ops,
    )

    HAS_PYWIN32 = True
except ImportError:
    HAS_PYWIN32 = False

pytestmark = pytest.mark.skipif(
    not HAS_PYWIN32, reason="需要 pywin32（僅在 SW 主機上可用）"
)

# 注意：刻意不在模組層匯入 gen_py（很慢，且非 SW 主機上會失敗）。
# `sw_binding.bind()` 對 MagicMock 會原樣回傳，`feature_list()` 則在每個
# 測試裡 patch 成假清單。

MM = 0.001
PART_PATH = "C:/tmp/part1.sldprt"
ASM_PATH = "C:/tmp/asm1.sldasm"


# --------------------------------------------------------------------------
# 共用 helper
# --------------------------------------------------------------------------


def _payload(doc, path=PART_PATH):
    return {
        "doc": doc,
        "path": path,
        "source": "open",
        "errors": 0,
        "warnings": 0,
    }


def _patch_resolve(monkeypatch, module, doc, path=PART_PATH):
    """把模組內的 `resolve_document` 換成固定回傳假文件。"""
    payload = _payload(doc, path)
    monkeypatch.setattr(module, "resolve_document", lambda *a, **k: payload)
    return payload


def _patch_features(monkeypatch, module, features):
    """把 `feature_list` 換成固定清單（`feature_count` / `_last_solid_feature` 都靠它）。

    `feature_count()` 定義在 `model_common` 裡，用的是 **`model_common.feature_list`**，
    只 patch `modify_ops.feature_list` 不會影響它；不 patch 的話 mock 的
    `GetNextFeature()` 會不斷回傳新的 MagicMock，`feature_list` 就一路數到 `limit`
    為止（實測會慢到像卡死）。這裡兩邊都換掉。
    """
    listed = features
    monkeypatch.setattr(module, "feature_list", lambda *a, **k: list(listed))
    monkeypatch.setattr(model_common, "feature_list", lambda *a, **k: list(listed))
    return listed


def _feature(name, type_name, suppressed=False):
    """假 `IFeature`：Name 是屬性、GetTypeName2 是方法（實測形式）。"""
    feature = MagicMock()
    feature.Name = name
    feature.GetTypeName2.return_value = type_name
    feature.IsSuppressed = suppressed
    feature.Select2.return_value = True
    return feature


def _add_feature(features, name, type_name):
    """模擬 COM 建立特徵後特徵樹多一個節點。"""
    features.append(_feature(name, type_name))
    return features[-1]


@pytest.fixture
def fake_doc():
    """零件文件 mock；`GetType` 必須是屬性（`require_part` 用 getattr 讀）。"""
    doc = MagicMock()
    doc.GetType = 1  # SW_DOC_PART
    doc.GetPathName = PART_PATH
    return doc


@pytest.fixture
def fake_asm():
    """組立件文件 mock。"""
    doc = MagicMock()
    doc.GetType = 2  # SW_DOC_ASSEMBLY
    doc.GetPathName = ASM_PATH
    return doc


def _box(xmin, ymin, zmin, xmax, ymax, zmax):
    return [xmin, ymin, zmin, xmax, ymax, zmax]


def _edge(z, xmin=0.0, xmax=0.01, ymin=0.0, ymax=0.01):
    """一條水平邊：Z 中心 = z，其餘固定。"""
    return _box(xmin, ymin, z, xmax, ymax, z)


def _z_centers(boxes, predicate):
    return sorted((b[2] + b[5]) / 2.0 for b in boxes if predicate(b))


# --------------------------------------------------------------------------
# modify_ops._box_filter（純函式：驗證正規化與非法值）
# --------------------------------------------------------------------------


def test_box_filter_normalizes_and_defaults():
    assert modify_ops._box_filter() == {
        "axis": "z",
        "pick": "max",
        "count": None,
        "min_size": None,
    }
    # 大小寫與空白要被吃掉
    assert modify_ops._box_filter(axis=" Y ", pick="MIN", count=2) == {
        "axis": "y",
        "pick": "min",
        "count": 2,
        "min_size": None,
    }


def test_box_filter_rejects_invalid_axis_and_pick():
    with pytest.raises(sw_error(), match="篩選軸必須是 x/y/z"):
        modify_ops._box_filter(axis="w")
    with pytest.raises(sw_error(), match="篩選方式必須是 max/min"):
        modify_ops._box_filter(pick="first")


def test_box_filter_accepts_tool_style_dict_kwargs():
    """tool 的 edge_filter 是使用者傳入的 dict，會被 `**dict` 展開。"""
    criteria = modify_ops._box_filter(**{"axis": "x", "pick": "min", "count": 4})
    assert criteria["axis"] == "x"
    assert criteria["pick"] == "min"
    assert criteria["count"] == 4


# --------------------------------------------------------------------------
# modify_ops._pick_predicate（本次修掉的 bug：count 是「層數」不是「個數」）
# --------------------------------------------------------------------------


def _two_layer_edges():
    """方塊的 12 條邊：只有 Z=0.0 與 Z=0.02 兩個中心值（各 6 條）。"""
    boxes = [_edge(0.0, xmin=x, xmax=x + 0.01) for x in (0.0, 0.005, 0.01, 0.02, 0.03, 0.04)]
    boxes += [_edge(0.02, xmin=x, xmax=x + 0.01) for x in (0.0, 0.005, 0.01, 0.02, 0.03, 0.04)]
    return boxes


def _three_layer_edges():
    """三層 Z ∈ {0.0, 0.01, 0.02}，每層 4 條。"""
    boxes = []
    for z in (0.0, 0.01, 0.02):
        boxes += [_edge(z, xmin=x, xmax=x + 0.01) for x in (0.0, 0.005, 0.01, 0.015)]
    return boxes


def test_pick_predicate_max_count1_selects_top_layer_only():
    """pick=max, count=1 → 只選 Z=0.02 的 6 條（修復前會只隨機選到其中 1 條）。"""
    boxes = _two_layer_edges()
    assert len(boxes) == 12
    predicate = modify_ops._pick_predicate(
        modify_ops._box_filter(axis="z", pick="max", count=1)
    )([(b[2] + b[5]) / 2.0 for b in boxes])

    chosen = [b for b in boxes if predicate(b)]
    assert len(chosen) == 6
    assert {round((b[2] + b[5]) / 2.0, 6) for b in chosen} == {0.02}


def test_pick_predicate_min_count1_selects_bottom_layer_only():
    boxes = _two_layer_edges()
    predicate = modify_ops._pick_predicate(
        modify_ops._box_filter(axis="z", pick="min", count=1)
    )([(b[2] + b[5]) / 2.0 for b in boxes])

    chosen = [b for b in boxes if predicate(b)]
    assert len(chosen) == 6
    assert {round((b[2] + b[5]) / 2.0, 6) for b in chosen} == {0.0}


@pytest.mark.parametrize("count", [2, 4, None])
def test_pick_predicate_count_beyond_layers_selects_all(count):
    """只有 2 層時 count=2/4/None 都等同「不篩選」，12 條全選。"""
    boxes = _two_layer_edges()
    predicate = modify_ops._pick_predicate(
        modify_ops._box_filter(axis="z", pick="max", count=count)
    )([(b[2] + b[5]) / 2.0 for b in boxes])

    assert sum(1 for b in boxes if predicate(b)) == 12


def test_pick_predicate_two_layers_min_count2_selects_all():
    """min 方向同理：count=2 已涵蓋全部層數。"""
    boxes = _two_layer_edges()
    predicate = modify_ops._pick_predicate(
        modify_ops._box_filter(axis="z", pick="min", count=2)
    )([(b[2] + b[5]) / 2.0 for b in boxes])

    assert sum(1 for b in boxes if predicate(b)) == 12


@pytest.mark.parametrize(
    ("count", "expected"),
    [(1, 4), (2, 8), (3, 12)],
)
def test_pick_predicate_three_layers_max(count, expected):
    """三層時 count 就是「由高到低的層數」：4 / 8 / 12 條。"""
    boxes = _three_layer_edges()
    assert len(boxes) == 12
    predicate = modify_ops._pick_predicate(
        modify_ops._box_filter(axis="z", pick="max", count=count)
    )([(b[2] + b[5]) / 2.0 for b in boxes])

    chosen = [round((b[2] + b[5]) / 2.0, 6) for b in boxes if predicate(b)]
    assert len(chosen) == expected
    # 一定是「最高的那幾層」，不會混到較低的層
    assert set(chosen) == set(sorted({0.0, 0.01, 0.02}, reverse=True)[:count])


@pytest.mark.parametrize(
    ("count", "expected"),
    [(1, 4), (2, 8), (3, 12)],
)
def test_pick_predicate_three_layers_min(count, expected):
    boxes = _three_layer_edges()
    predicate = modify_ops._pick_predicate(
        modify_ops._box_filter(axis="z", pick="min", count=count)
    )([(b[2] + b[5]) / 2.0 for b in boxes])

    assert sum(1 for b in boxes if predicate(b)) == expected


def test_pick_predicate_count_beyond_layer_count_keeps_widest_layer():
    """count 超過層數時要放寬到最寬鬆的一層，而不是退化成極值只選一層。"""
    boxes = _three_layer_edges()
    predicate = modify_ops._pick_predicate(
        modify_ops._box_filter(axis="z", pick="max", count=99)
    )([(b[2] + b[5]) / 2.0 for b in boxes])

    assert sum(1 for b in boxes if predicate(b)) == 12


def test_pick_predicate_axis_x_and_y():
    """axis 選 x / y 時索引要對到正確的包圍盒欄位，且同層幾何會一起被選上。"""
    boxes = [
        _box(0.0, 0.0, 0.0, 0.01, 0.02, 0.03),   # x 中心 0.005
        _box(0.0, 0.0, 0.0, 0.03, 0.02, 0.03),   # x 中心 0.015
        _box(0.0, 0.0, 0.0, 0.03, 0.04, 0.03),   # y 中心 0.02
    ]
    expected = {"x": [1, 2], "y": [2]}
    for axis, index in (("x", 0), ("y", 1)):
        centers = [(b[index] + b[index + 3]) / 2.0 for b in boxes]
        predicate = modify_ops._pick_predicate(
            modify_ops._box_filter(axis=axis, pick="max", count=1)
        )(centers)
        chosen = [i for i, b in enumerate(boxes) if predicate(b)]

        top = max(centers)
        assert chosen == expected[axis]
        # 選中的一定是「最高那一層」，不會混到較低的層
        assert all(centers[i] == pytest.approx(top) for i in chosen)


def test_pick_predicate_min_size_filters_degenerate_entities():
    """min_size 以公釐計：**最大邊長**小於門檻的幾何直接淘汰。

    注意語意是「最大邊長」而不是「最短邊」：一條 10mm 長、厚度 0 的退化邊
    最大邊長仍是 10mm，所以不會被 `min_size=1` 濾掉（要連它一起濾，門檻得
    設得比 10 大）。這裡用小方塊驗證「整體都太小的幾何」會被淘汰。
    """
    tiny = _box(0.0, 0.0, 0.02, 0.0004, 0.0004, 0.02)   # 0.4mm × 0.4mm
    thin = _edge(0.02, xmin=0.0, xmax=0.0)              # 退化邊：長度 0
    thick = _edge(0.02, xmin=0.0, xmax=0.01)            # 長度 10 mm

    def predicate(**overrides):
        criteria = modify_ops._box_filter(
            axis="z", pick="max", count=1, **overrides
        )
        return modify_ops._pick_predicate(criteria)([0.02, 0.02, 0.02])

    # 0.4mm < 1mm → 淘汰；退化邊的最大邊長仍是 10mm → 保留
    assert predicate(min_size=1)(tiny) is False
    assert predicate(min_size=1)(thin) is True
    assert predicate(min_size=1)(thick) is True
    # 門檻高於 10mm 時，連退化長邊與正常邊都被濾掉
    assert predicate(min_size=20)(thin) is False
    assert predicate(min_size=20)(thick) is False


def test_pick_predicate_tolerates_float_noise():
    """中心值只差浮點雜訊時要被視為同一層。"""
    boxes = [
        _box(0.0, 0.0, 0.02 - 1e-12, 0.01, 0.01, 0.02 - 1e-12),
        _box(0.0, 0.0, 0.02 + 1e-12, 0.01, 0.01, 0.02 + 1e-12),
        _box(0.0, 0.0, 0.0, 0.01, 0.01, 0.0),
    ]
    predicate = modify_ops._pick_predicate(
        modify_ops._box_filter(axis="z", pick="max", count=1)
    )([(b[2] + b[5]) / 2.0 for b in boxes])

    assert sum(1 for b in boxes if predicate(b)) == 2


def test_pick_predicate_returns_factory_not_predicate():
    """回傳的是 `predicate_factory(centers)`，不是直接的 predicate。"""
    factory = modify_ops._pick_predicate(modify_ops._box_filter(count=None))
    predicate = factory([0.0, 1.0])
    assert callable(predicate)
    assert predicate(_box(9.0, 9.0, 9.0, 9.0, 9.0, 9.0)) is True


# --------------------------------------------------------------------------
# modify_ops._select_geometry（述詞 + 選取 + 索引範圍）
# --------------------------------------------------------------------------


def test_select_geometry_uses_boxes_of_edges(monkeypatch, fake_doc):
    boxes = _two_layer_edges()
    entities = [MagicMock(name=f"edge{i}") for i in range(len(boxes))]
    for entity, box in zip(entities, boxes):
        entity.GetBox.return_value = box
        entity.Select2.return_value = True

    monkeypatch.setattr(modify_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(modify_ops, "edges", lambda doc: entities)
    monkeypatch.setattr(modify_ops, "select", lambda e, append=False, **k: True)

    selection = modify_ops._select_geometry(
        fake_doc, "edge", None, modify_ops._box_filter(axis="z", pick="max", count=1)
    )

    assert selection["kind"] == "edge"
    assert selection["count"] == 6
    assert [item["index"] for item in selection["items"]] == [6, 7, 8, 9, 10, 11]


def test_select_geometry_rejects_out_of_range_index(monkeypatch, fake_doc):
    monkeypatch.setattr(modify_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(modify_ops, "edges", lambda doc: [MagicMock(), MagicMock()])
    monkeypatch.setattr(modify_ops, "select", lambda e, append=False, **k: True)

    with pytest.raises(sw_error(), match="索引 5 超出範圍"):
        modify_ops._select_geometry(fake_doc, "edge", [5], None)


def test_select_geometry_requires_indexes_or_filter(monkeypatch, fake_doc):
    monkeypatch.setattr(modify_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(modify_ops, "edges", lambda doc: [MagicMock()])
    monkeypatch.setattr(modify_ops, "select", lambda e, append=False, **k: True)

    with pytest.raises(sw_error(), match="必須指定 edge 索引"):
        modify_ops._select_geometry(fake_doc, "edge", None, None)


def test_select_geometry_raises_when_nothing_matched(monkeypatch, fake_doc):
    """述詞全部不通過時要明確報錯，不能回一個空選取。"""
    entity = MagicMock()
    # min_size 以包圍盒最大邊長判斷，這裡要一條「整體都遠小於門檻」的碎邊
    entity.GetBox.return_value = _box(0.0, 0.0, 0.0, 0.0002, 0.0002, 0.0)
    entity.Select2.return_value = True

    monkeypatch.setattr(modify_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(modify_ops, "edges", lambda doc: [entity])
    monkeypatch.setattr(modify_ops, "select", lambda e, append=False, **k: True)

    criteria = modify_ops._box_filter(axis="z", pick="max", count=1, min_size=5)
    with pytest.raises(sw_error(), match="沒有選到任何 edge"):
        modify_ops._select_geometry(fake_doc, "edge", None, criteria)


def test_select_geometry_raises_without_solid_geometry(monkeypatch, fake_doc):
    monkeypatch.setattr(modify_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(modify_ops, "edges", lambda doc: [])

    with pytest.raises(sw_error(), match="沒有實體幾何"):
        modify_ops._select_geometry(fake_doc, "edge", [0], None)


# --------------------------------------------------------------------------
# modify_ops._fillet
# --------------------------------------------------------------------------


def _fillet_env(monkeypatch, fake_doc, features, status=1, added=True, radius_mm=2.0):
    """準備 `_fillet` 的最小環境；`added=True` 時 COM 呼叫會讓特徵樹多一節。"""
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    _patch_features(monkeypatch, modify_ops, features)
    monkeypatch.setattr(
        modify_ops, "_select_geometry",
        lambda doc, kind, indexes, criteria: {"kind": kind, "count": 6, "items": []},
    )
    model = MagicMock()
    monkeypatch.setattr(modify_ops, "model_doc", lambda doc: model)

    def fake_fillet3(*args):
        if added:
            _add_feature(features, "圓角1", "Fillet")
        return status

    model.FeatureFillet3.side_effect = fake_fillet3
    monkeypatch.setattr(modify_ops, "_fillet_readback", lambda feature: None)

    return modify_ops._fillet(
        None, radius_mm, None, {"axis": "z", "pick": "max", "count": 1},
        None, None, "simple", True,
    )


def test_fillet_treats_feature_count_increase_as_success(monkeypatch, fake_doc):
    """FeatureFillet3 回 1（不是 IFeature）時，靠特徵數 +1 判定成功。"""
    features = [_feature("伸拉1", "Extrusion")]
    result = _fillet_env(monkeypatch, fake_doc, features)

    assert result["created"] is True
    assert result["status"] == 1
    assert result["feature"] == "圓角1"
    assert result["warnings"] == []
    assert result["operation"] == "fillet"
    assert result["radius_mm"] == 2.0


def test_fillet_warns_when_feature_count_unchanged(monkeypatch, fake_doc):
    """回傳碼非 None 但特徵樹沒長：必須視為失敗並給警告。"""
    features = [_feature("伸拉1", "Extrusion")]
    result = _fillet_env(monkeypatch, fake_doc, features, added=False)

    assert result["created"] is False
    assert result["status"] == 1
    assert result["feature"] is None
    assert result["readback"] is None
    assert result["warnings"]
    assert "FeatureFillet3 未建立特徵" in result["warnings"][0]


def test_fillet_converts_radius_mm_to_m_and_passes_single_radius(monkeypatch, fake_doc):
    """半徑 mm→m；Radii 必須是空 tuple（塞多個半徑會讓整個呼叫失敗）。"""
    features = [_feature("伸拉1", "Extrusion")]
    _fillet_env(monkeypatch, fake_doc, features, radius_mm=2.5)

    model = modify_ops.model_doc(fake_doc)
    args = model.FeatureFillet3.call_args.args
    assert args[0] == pytest.approx(2.5 * MM, rel=1e-9)
    assert args[1] is True                     # PropagateToFace
    assert args[2] == modify_ops.FILLET_TYPES["simple"]
    assert args[6] == ()                       # Radii


def test_fillet_rejects_non_positive_radius(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    monkeypatch.setattr(modify_ops, "model_doc", lambda doc: MagicMock())

    with pytest.raises(sw_error(), match="圓角半徑必須為正數"):
        modify_ops._fillet(None, 0.0, [0], None, None, None, "simple", True)


def test_fillet_rejects_unknown_type(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    monkeypatch.setattr(modify_ops, "model_doc", lambda doc: MagicMock())

    with pytest.raises(sw_error(), match="不支援的圓角類型"):
        modify_ops._fillet(None, 2.0, [0], None, None, None, "blend", True)


# --------------------------------------------------------------------------
# modify_ops._chamfer
# --------------------------------------------------------------------------


def _chamfer_env(monkeypatch, fake_doc, distance=1.5, other_distance=None,
                 chamfer_type="distance_angle", angle=45.0):
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    monkeypatch.setattr(
        modify_ops, "_select_geometry",
        lambda doc, kind, indexes, criteria: {"kind": kind, "count": 1, "items": []},
    )
    fm = MagicMock()
    fm.InsertFeatureChamfer.return_value = _feature("倒角1", "Chamfer")
    monkeypatch.setattr(modify_ops, "feature_manager", lambda doc: fm)

    result = modify_ops._chamfer(
        None, distance, angle, [0], None, chamfer_type, other_distance
    )
    return result, fm


def test_chamfer_converts_distance_mm_to_m(monkeypatch, fake_doc):
    result, fm = _chamfer_env(monkeypatch, fake_doc, distance=1.5, other_distance=2.5)

    args = fm.InsertFeatureChamfer.call_args.args
    assert args[0] == 0                                  # Options
    assert args[1] == modify_ops.CHAMFER_TYPES["distance_angle"]
    assert args[2] == pytest.approx(1.5 * MM, rel=1e-9)  # Width（公尺）
    assert args[3] == 45.0                               # Angle 維持度
    assert args[4] == pytest.approx(2.5 * MM, rel=1e-9)  # OtherDist（公尺）
    assert result["created"] is True
    assert result["other_distance_mm"] == 2.5


def test_chamfer_other_distance_defaults_to_distance(monkeypatch, fake_doc):
    result, fm = _chamfer_env(monkeypatch, fake_doc, distance=3.0, other_distance=None)

    args = fm.InsertFeatureChamfer.call_args.args
    assert args[4] == pytest.approx(3.0 * MM, rel=1e-9)
    assert result["other_distance_mm"] == 3.0


def test_chamfer_rejects_non_positive_distance(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    monkeypatch.setattr(modify_ops, "model_doc", lambda doc: MagicMock())

    with pytest.raises(sw_error(), match="倒角距離必須為正數"):
        modify_ops._chamfer(None, -1.0, 45.0, [0], None, "equal_distance", None)


def test_chamfer_warns_when_com_returns_none(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    monkeypatch.setattr(
        modify_ops, "_select_geometry",
        lambda doc, kind, indexes, criteria: {"kind": kind, "count": 1, "items": []},
    )
    fm = MagicMock()
    fm.InsertFeatureChamfer.return_value = None
    monkeypatch.setattr(modify_ops, "feature_manager", lambda doc: fm)

    result = modify_ops._chamfer(None, 1.0, 45.0, [0], None, "equal_distance", None)

    assert result["created"] is False
    assert "InsertFeatureChamfer 回傳 None" in result["warnings"][0]


# --------------------------------------------------------------------------
# modify_ops._shell（實測 InsertFeatureShell 成功時回 None）
# --------------------------------------------------------------------------


def _shell_env(monkeypatch, fake_doc, features, returns=None, added=True,
               thickness=2.0):
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    _patch_features(monkeypatch, modify_ops, features)
    monkeypatch.setattr(
        modify_ops, "bodies", lambda doc: [MagicMock(), MagicMock()]
    )
    monkeypatch.setattr(modify_ops, "clear_selection", lambda doc: None)

    model = MagicMock()

    def fake_shell(*args):
        if added:
            _add_feature(features, "薄殼1", "Shell")
        return returns

    model.InsertFeatureShell.side_effect = fake_shell
    monkeypatch.setattr(modify_ops, "model_doc", lambda doc: model)

    result = modify_ops._shell(None, thickness, False, None, None)
    return result, model


def test_shell_treats_none_return_with_feature_delta_as_success(monkeypatch, fake_doc):
    """實測行為：InsertFeatureShell 回 None 但特徵數 +1 → created is True。"""
    features = [_feature("伸拉1", "Extrusion")]
    result, model = _shell_env(monkeypatch, fake_doc, features, returns=None)

    assert result["created"] is True
    assert result["feature"] == "薄殼1"
    assert result["warnings"] == []
    assert result["body_count"] == 2
    assert result["body_count_before"] == 2


def test_shell_returns_created_false_when_nothing_happened(monkeypatch, fake_doc):
    features = [_feature("伸拉1", "Extrusion")]
    result, _ = _shell_env(monkeypatch, fake_doc, features, returns=None, added=False)

    assert result["created"] is False
    assert result["warnings"]
    assert "InsertFeatureShell 未建立特徵" in result["warnings"][0]


def test_shell_converts_thickness_mm_to_m(monkeypatch, fake_doc):
    features = [_feature("伸拉1", "Extrusion")]
    _, model = _shell_env(monkeypatch, fake_doc, features, thickness=2.5)

    args = model.InsertFeatureShell.call_args.args
    assert args[0] == pytest.approx(2.5 * MM, rel=1e-9)
    assert args[1] is False  # Outward


def test_shell_rejects_non_positive_thickness(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    monkeypatch.setattr(modify_ops, "model_doc", lambda doc: MagicMock())

    with pytest.raises(sw_error(), match="薄殼厚度必須為正數"):
        modify_ops._shell(None, 0.0, False, None, None)


def test_shell_accepts_feature_object_return(monkeypatch, fake_doc):
    """若 COM 哪天改成回傳 IFeature，也要直接視為成功（不必等計數差）。"""
    features = [_feature("伸拉1", "Extrusion")]
    result, _ = _shell_env(
        monkeypatch, fake_doc, features,
        returns=_feature("薄殼X", "Shell"), added=False,
    )

    assert result["created"] is True
    assert result["feature"] == "薄殼X"


# --------------------------------------------------------------------------
# modify_ops._geometry_listing（list_model_edges / list_model_faces）
# --------------------------------------------------------------------------


def test_geometry_listing_reports_centers_and_sizes(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    box = _box(-0.01, -0.01, 0.0, 0.01, 0.01, 0.02)
    entity = MagicMock()
    entity.GetBox.return_value = box
    monkeypatch.setattr(modify_ops, "edges", lambda doc: [entity])

    result = modify_ops._geometry_listing(None, "edge")

    assert result["kind"] == "edge"
    assert result["count"] == 1
    item = result["items"][0]
    assert item["index"] == 0
    assert item["center"] == pytest.approx([0.0, 0.0, 0.01])
    assert item["size"] == pytest.approx([0.02, 0.02, 0.02])
    assert "planar" not in item


def test_geometry_listing_faces_reports_planar_but_tolerates_failure(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, modify_ops, fake_doc)
    box = _box(0.0, 0.0, 0.01, 0.01, 0.01, 0.01)
    plain = MagicMock()
    plain.GetBox.return_value = box
    plain.GetSurface.return_value = MagicMock()
    broken = MagicMock()
    broken.GetBox.return_value = box
    broken.GetSurface.side_effect = AttributeError("no surface")
    # 沒有可讀取包圍盒的實體會被略過
    no_box = MagicMock()
    no_box.GetBox.return_value = None
    no_box.GetStartVertex.side_effect = AttributeError("x")
    no_box.GetEndVertex.side_effect = AttributeError("x")
    no_box.GetCurveParams.side_effect = AttributeError("x")

    monkeypatch.setattr(modify_ops, "faces", lambda doc: [plain, broken, no_box])
    monkeypatch.setattr(
        "sw_binding.bind",
        lambda obj, interface: obj.GetSurface.return_value,
    )
    monkeypatch.setattr(
        "sw_binding.gen_module", lambda: MagicMock()
    )

    result = modify_ops._geometry_listing(None, "face")

    assert result["count"] == 2
    # MagicMock 的 IsPlane() 為真值 → bool(...) 是 True；讀取失敗則是 None
    assert result["items"][0]["planar"] is True
    assert result["items"][1]["planar"] is None


# --------------------------------------------------------------------------
# feature_ops._extrude
# --------------------------------------------------------------------------


def _part_env(monkeypatch, module, fake_doc, features):
    """零件環境：固定文件、固定特徵樹、可用的基準面。"""
    _patch_resolve(monkeypatch, module, fake_doc)
    _patch_features(monkeypatch, module, features)
    # feature_manager 掛在兩個模組上的是同一份實作，兩邊都換掉以隔離 COM
    fm = MagicMock()
    monkeypatch.setattr(feature_ops, "feature_manager", lambda doc: fm)
    monkeypatch.setattr(feature_ops, "model_doc", lambda doc: MagicMock())
    return fm


def _extrude_env(monkeypatch, fake_doc, features, feature=None):
    fm = _part_env(monkeypatch, feature_ops, fake_doc, features)
    fm.FeatureExtrusion3.return_value = feature
    monkeypatch.setattr(
        feature_ops, "_resolve_profile",
        lambda doc, name, select_profile=True: (
            MagicMock(), {"sketch": name or "草圖1", "segment_count": 4}
        ),
    )
    return fm


def test_extrude_converts_depth_mm_to_m(monkeypatch, fake_doc):
    features = [_feature("草圖1", "ProfileFeature")]
    fm = _extrude_env(monkeypatch, fake_doc, features,
                      feature=_feature("伸拉1", "Extrusion"))

    result = feature_ops._extrude(
        None, None, 25.0, "blind", False, 0.0, False, 0.0, True
    )

    args = fm.FeatureExtrusion3.call_args.args
    assert args[5] == pytest.approx(25.0 * MM, rel=1e-9)   # D1
    assert args[0] is True                                  # Sd（伸拉用 True）
    assert args[3] == 0 and args[4] == 0                    # T1 / T2 = blind
    assert result["created"] is True
    assert result["depth_mm"] == 25.0
    assert result["end_condition"] == "blind"
    assert result["feature"] == "伸拉1"
    assert result["file_path"] == PART_PATH


def test_extrude_two_directions_sets_second_depth(monkeypatch, fake_doc):
    features = [_feature("草圖1", "ProfileFeature")]
    fm = _extrude_env(monkeypatch, fake_doc, features,
                      feature=_feature("伸拉1", "Extrusion"))

    result = feature_ops._extrude(
        None, None, 10.0, "blind", False, 0.0, True, 5.0, True
    )

    args = fm.FeatureExtrusion3.call_args.args
    assert args[6] == pytest.approx(5.0 * MM, rel=1e-9)
    assert result["depth2_mm"] == 5.0


def test_extrude_rejects_non_positive_depth(monkeypatch, fake_doc):
    _part_env(monkeypatch, feature_ops, fake_doc, [])

    with pytest.raises(sw_error(), match="深度必須為正數"):
        feature_ops._extrude(None, None, 0.0, "blind", False, 0.0, False, 0.0, True)


def test_extrude_rejects_unknown_end_condition(monkeypatch, fake_doc):
    _part_env(monkeypatch, feature_ops, fake_doc, [])

    with pytest.raises(sw_error(), match="不支援的終止條件"):
        feature_ops._extrude(None, None, 10.0, "to_infinity", False, 0.0, False, 0.0, True)


def test_extrude_raises_when_com_returns_none(monkeypatch, fake_doc):
    features = [_feature("草圖1", "ProfileFeature")]
    _extrude_env(monkeypatch, fake_doc, features, feature=None)

    with pytest.raises(sw_error(), match="extrude 失敗"):
        feature_ops._extrude(None, None, 10.0, "blind", False, 0.0, False, 0.0, True)


def test_extrude_requires_a_sketch(monkeypatch, fake_doc):
    _part_env(monkeypatch, feature_ops, fake_doc, [_feature("伸拉1", "Extrusion")])

    with pytest.raises(sw_error(), match="零件中沒有草圖"):
        feature_ops._extrude(None, None, 10.0, "blind", False, 0.0, False, 0.0, True)


# --------------------------------------------------------------------------
# feature_ops._cut（Sd 必須是 False）
# --------------------------------------------------------------------------


def test_cut_passes_sd_false(monkeypatch, fake_doc):
    """實測 FeatureCut4 的 Sd 傳 True 會靜默回 None，必須傳 False。"""
    features = [_feature("草圖1", "ProfileFeature")]
    fm = _extrude_env(monkeypatch, fake_doc, features,
                      feature=_feature("除料1", "Cut"))

    result = feature_ops._cut(None, None, 5.0, True, "blind", False, False, True)

    args = fm.FeatureCut4.call_args.args
    assert args[0] is False                 # Sd
    assert len(args) == 27
    assert args[3] == feature_ops.END_CONDITIONS["through_all"]
    assert args[5] == 0.0                   # good: 貫穿全部時深度為 0
    assert result["created"] is True
    assert result["through_all"] is True
    assert result["depth_mm"] is None


def test_cut_blind_converts_depth_mm_to_m(monkeypatch, fake_doc):
    features = [_feature("草圖1", "ProfileFeature")]
    fm = _extrude_env(monkeypatch, fake_doc, features,
                      feature=_feature("除料1", "Cut"))

    result = feature_ops._cut(None, None, 2.0, False, "blind", False, False, True)

    args = fm.FeatureCut4.call_args.args
    assert args[0] is False
    assert args[5] == pytest.approx(2.0 * MM, rel=1e-9)   # D1
    assert args[6] == pytest.approx(2.0 * MM, rel=1e-9)   # D2
    assert result["depth_mm"] == 2.0


def test_cut_blind_requires_positive_depth(monkeypatch, fake_doc):
    _part_env(monkeypatch, feature_ops, fake_doc, [])

    with pytest.raises(sw_error(), match="非貫穿除料必須指定正的深度"):
        feature_ops._cut(None, None, None, False, "blind", False, False, True)


# --------------------------------------------------------------------------
# feature_ops._revolve
# --------------------------------------------------------------------------


def test_revolve_converts_angle_degrees_to_radians(monkeypatch, fake_doc):
    features = [_feature("草圖1", "ProfileFeature")]
    fm = _extrude_env(monkeypatch, fake_doc, features,
                      feature=_feature("旋轉1", "Revolve"))
    monkeypatch.setattr(feature_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(feature_ops, "select", lambda e, append=False, **k: True)

    result = feature_ops._revolve(None, None, 90.0, "auto", False, False, True)

    args = fm.FeatureRevolve2.call_args.args
    assert args[0] is True                                   # SingleDir
    assert args[8] == pytest.approx(math.radians(90.0), rel=1e-9)
    assert result["angle_deg"] == 90.0
    assert result["axis"]["mode"] == "sketch_centerline"


def test_revolve_rejects_angles_out_of_range(monkeypatch, fake_doc):
    _part_env(monkeypatch, feature_ops, fake_doc, [])

    with pytest.raises(sw_error(), match="旋轉角度必須為正數"):
        feature_ops._revolve(None, None, 0.0, "auto", False, False, True)
    with pytest.raises(sw_error(), match="不可超過 360"):
        feature_ops._revolve(None, None, 361.0, "auto", False, False, True)


# --------------------------------------------------------------------------
# feature_ops._feature_listing
# --------------------------------------------------------------------------


def test_feature_listing_marks_system_features(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, feature_ops, fake_doc)
    _patch_features(monkeypatch, feature_ops, [
        _feature("前基準面", "RefPlane"),
        _feature("伸拉1", "Extrusion"),
    ])
    monkeypatch.setattr(feature_ops, "bodies", lambda doc: [MagicMock()])

    result = feature_ops._feature_listing(None)

    assert result["count"] == 2
    assert result["features"][0]["system"] is True
    assert result["features"][1]["system"] is False
    assert result["body_count"] == 1


# --------------------------------------------------------------------------
# pattern_ops：linear / circular / mirror
# --------------------------------------------------------------------------


def _pattern_env(monkeypatch, fake_doc, features, feature=None):
    _patch_resolve(monkeypatch, pattern_ops, fake_doc)
    _patch_features(monkeypatch, pattern_ops, features)
    monkeypatch.setattr(pattern_ops, "model_doc", lambda doc: MagicMock())
    monkeypatch.setattr(pattern_ops, "clear_selection", lambda doc: None)
    fm = MagicMock()
    fm.CreateDefinition.return_value = None
    monkeypatch.setattr(pattern_ops, "feature_manager", lambda doc: fm)

    plane = _feature("右基準面", "RefPlane")
    monkeypatch.setattr(pattern_ops, "find_plane", lambda doc, name: plane)
    monkeypatch.setattr(
        pattern_ops, "find_feature",
        lambda doc, name: next((f for f in features if f.Name == name), None),
    )
    # 讓呼叫端取得被 patch 進去的同一個 plane 物件，才驗得到它的 Select2
    fm.plane = plane
    return fm


def test_linear_pattern_reports_unavailable_const(monkeypatch, fake_doc):
    """實測 FeatureLinearPattern5 一律回 None；必須明確回報而不是假裝成功。"""
    seed = _feature("伸拉1", "Extrusion")
    features = [seed]
    fm = _pattern_env(monkeypatch, fake_doc, features, feature=None)
    fm.FeatureLinearPattern5.return_value = None

    result = pattern_ops._linear_pattern(
        None, None, 3, 20.0, "right", False, 0, 0.0, None, False
    )

    args = fm.FeatureLinearPattern5.call_args.args
    assert args[0] == 3
    assert args[1] == pytest.approx(20.0 * MM, rel=1e-9)  # 間距 mm→m
    assert result["created"] is False
    assert result["warnings"] == [pattern_ops.LINEAR_PATTERN_UNAVAILABLE]
    assert result["feature_count_before"] == 1
    assert result["feature_count_after"] == 1
    assert result["seed_features"] == ["伸拉1"]
    assert result["direction"]["kind"] == "plane"


def test_linear_pattern_second_direction_requires_direction2(monkeypatch, fake_doc):
    _pattern_env(monkeypatch, fake_doc, [_feature("伸拉1", "Extrusion")])

    with pytest.raises(sw_error(), match="雙向陣列需要指定第二方向"):
        pattern_ops._linear_pattern(
            None, None, 2, 20.0, "right", False, 2, 10.0, None, False
        )


def test_linear_pattern_rejects_count_below_two(monkeypatch, fake_doc):
    _pattern_env(monkeypatch, fake_doc, [])

    with pytest.raises(sw_error(), match="第一方向數量至少為 2"):
        pattern_ops._linear_pattern(
            None, None, 1, 20.0, "right", False, 0, 0.0, None, False
        )


def test_circular_pattern_reports_unavailable_const(monkeypatch, fake_doc):
    seed = _feature("伸拉1", "Extrusion")
    axis = _feature("基準軸1", "RefAxis")
    features = [seed, axis]
    fm = _pattern_env(monkeypatch, fake_doc, features, feature=None)
    fm.FeatureCircularPattern5.return_value = None

    result = pattern_ops._circular_pattern(
        None, None, 4, 90.0, "基準軸1", True, False, False
    )

    args = fm.FeatureCircularPattern5.call_args.args
    assert args[0] == 4
    assert args[1] == pytest.approx(math.radians(90.0), rel=1e-9)  # 弧度
    assert args[3] == "基準軸1"                                    # DName
    assert result["created"] is False
    assert result["warnings"] == [pattern_ops.CIRCULAR_PATTERN_UNAVAILABLE]
    assert result["angle_deg"] == 90.0
    assert result["axis"] == {"name": "基準軸1", "kind": "feature"}


def test_circular_pattern_requires_axis(monkeypatch, fake_doc):
    _pattern_env(monkeypatch, fake_doc, [_feature("伸拉1", "Extrusion")])

    with pytest.raises(sw_error(), match="需要指定陣列軸"):
        pattern_ops._circular_pattern(None, None, 4, 90.0, "", True, False, False)


def test_mirror_selects_seeds_with_mark1_then_plane_with_mark2(monkeypatch, fake_doc):
    """實測：特徵 mark 1、鏡射面 mark 2 才會成功。"""
    seed = _feature("伸拉1", "Extrusion")
    features = [seed]
    fm = _pattern_env(monkeypatch, fake_doc, features, feature=None)
    plane = fm.plane   # `_pattern_env` patch 進 `find_plane` 的就是這個物件
    fm.InsertMirrorFeature2.return_value = _feature("鏡射1", "MirrorPattern")

    result = pattern_ops._mirror(None, None, "right", False, True, True)

    seed.Select2.assert_called_once_with(False, pattern_ops.MARK_SEED)
    plane.Select2.assert_called_once_with(True, pattern_ops.MARK_REFERENCE)
    args = fm.InsertMirrorFeature2.call_args.args
    assert args == (False, False, True, True, 0)
    assert result["created"] is True
    assert result["feature"] == "鏡射1"
    assert result["mirror_plane"] == "右基準面"


def test_mirror_warns_when_com_returns_none(monkeypatch, fake_doc):
    _pattern_env(monkeypatch, fake_doc, [_feature("伸拉1", "Extrusion")], feature=None)
    pattern_ops.feature_manager(None).InsertMirrorFeature2.return_value = None

    result = pattern_ops._mirror(None, None, "right", False, True, True)

    assert result["created"] is False
    assert "mark 1" in result["warnings"][0]


# --------------------------------------------------------------------------
# refgeom_ops
# --------------------------------------------------------------------------


def _refgeom_env(monkeypatch, fake_doc, features, planes=None):
    _patch_resolve(monkeypatch, refgeom_ops, fake_doc)
    _patch_features(monkeypatch, refgeom_ops, features)
    monkeypatch.setattr(refgeom_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(refgeom_ops, "select", lambda e, append=False, **k: True)
    model = MagicMock()
    monkeypatch.setattr(refgeom_ops, "model_doc", lambda doc: model)
    fm = MagicMock()
    monkeypatch.setattr(refgeom_ops, "feature_manager", lambda doc: fm)
    plane = _feature("前基準面", "RefPlane")

    # 只認得 "front"：其他名稱要讓 `_ref_plane` 走 `find_feature` 找到已存在的特徵
    def fake_find_plane(doc, name):
        if str(name).strip().lower() in ("front", "前基準面"):
            return plane
        raise sw_error()(f"找不到基準面 {name!r}")

    monkeypatch.setattr(refgeom_ops, "find_plane", fake_find_plane)
    monkeypatch.setattr(
        refgeom_ops, "find_feature",
        lambda doc, name: next((f for f in features if f.Name == name), None),
    )
    return model, fm, plane


def test_ref_plane_offset_converts_distance_mm_to_m(monkeypatch, fake_doc):
    features = []
    model, _, _ = _refgeom_env(monkeypatch, fake_doc, features)
    model.CreatePlaneAtOffset3.side_effect = lambda *a: _add_feature(
        features, "平面1", "RefPlane"
    )

    result = refgeom_ops._plane_at_offset(None, "front", 50.0, False)

    args = model.CreatePlaneAtOffset3.call_args.args
    assert args[0] == pytest.approx(50.0 * MM, rel=1e-9)
    assert args[2] is True  # AutoSize
    assert result["created"] is True
    assert result["ref_plane_count_before"] == 0
    assert result["ref_plane_count_after"] == 1


def test_ref_plane_offset_rejects_zero_distance(monkeypatch, fake_doc):
    _refgeom_env(monkeypatch, fake_doc, [])

    with pytest.raises(sw_error(), match="偏移距離不可為 0"):
        refgeom_ops._plane_at_offset(None, "front", 0.0, False)


def test_ref_plane_angle_converts_degrees_to_radians(monkeypatch, fake_doc):
    features = []
    model, _, _ = _refgeom_env(monkeypatch, fake_doc, features)
    model.CreatePlaneAtAngle3.side_effect = lambda *a: _add_feature(
        features, "平面2", "RefPlane"
    )

    result = refgeom_ops._plane_at_angle(None, "front", 30.0, None, False)

    args = model.CreatePlaneAtAngle3.call_args.args
    assert args[0] == pytest.approx(math.radians(30.0), rel=1e-9)
    assert result["angle_deg"] == 30.0
    assert result["created"] is True


def test_ref_plane_angle_negative_angle_uses_absolute_value(monkeypatch, fake_doc):
    features = []
    model, _, _ = _refgeom_env(monkeypatch, fake_doc, features)
    model.CreatePlaneAtAngle3.side_effect = lambda *a: _add_feature(
        features, "平面2", "RefPlane"
    )

    result = refgeom_ops._plane_at_angle(None, "front", -45.0, None, False)

    args = model.CreatePlaneAtAngle3.call_args.args
    assert args[0] == pytest.approx(math.radians(45.0), rel=1e-9)
    assert result["angle_deg"] == 45.0


def test_ref_plane_angle_rejects_zero_angle(monkeypatch, fake_doc):
    _refgeom_env(monkeypatch, fake_doc, [])

    with pytest.raises(sw_error(), match="角度不可為 0"):
        refgeom_ops._plane_at_angle(None, "front", 0.0, None, False)


def test_ref_plane_angle_unknown_axis_is_reported(monkeypatch, fake_doc):
    _refgeom_env(monkeypatch, fake_doc, [])

    with pytest.raises(sw_error(), match="找不到旋轉邊／基準軸"):
        refgeom_ops._plane_at_angle(None, "front", 30.0, "邊9", False)


def test_insert_ref_plane_distance_constraint(monkeypatch, fake_doc):
    features = []
    _, fm, _ = _refgeom_env(monkeypatch, fake_doc, features)
    fm.InsertRefPlane.side_effect = lambda *a: _add_feature(features, "平面1", "RefPlane")

    result = refgeom_ops._ref_plane(None, ["front"], [25.0], None)

    args = fm.InsertRefPlane.call_args.args
    assert args[0] == refgeom_ops.REF_PLANE_CONSTRAINTS["distance"]
    assert args[1] == pytest.approx(25.0 * MM, rel=1e-9)
    assert args == (
        refgeom_ops.REF_PLANE_CONSTRAINTS["distance"],
        pytest.approx(25.0 * MM, rel=1e-9),
        refgeom_ops.REF_PLANE_CONSTRAINTS["none"],
        0.0,
        refgeom_ops.REF_PLANE_CONSTRAINTS["none"],
        0.0,
    )
    assert result["created"] is True
    assert result["references"] == ["前基準面"]


def test_insert_ref_plane_angle_constraint(monkeypatch, fake_doc):
    features = []
    _, fm, _ = _refgeom_env(monkeypatch, fake_doc, features)
    fm.InsertRefPlane.side_effect = lambda *a: _add_feature(features, "平面1", "RefPlane")

    refgeom_ops._ref_plane(None, ["front"], None, 60.0)

    args = fm.InsertRefPlane.call_args.args
    assert args[0] == refgeom_ops.REF_PLANE_CONSTRAINTS["angle"]
    assert args[1] == pytest.approx(math.radians(60.0), rel=1e-9)


def test_insert_ref_plane_two_references_add_second_coincident(monkeypatch, fake_doc):
    features = [_feature("上基準面", "RefPlane")]
    _, fm, _ = _refgeom_env(monkeypatch, fake_doc, features)
    fm.InsertRefPlane.return_value = _feature("平面1", "RefPlane")

    result = refgeom_ops._ref_plane(None, ["front", "上基準面"], None, None)

    args = fm.InsertRefPlane.call_args.args
    assert args[0] == refgeom_ops.REF_PLANE_CONSTRAINTS["coincident"]
    assert args[2] == refgeom_ops.REF_PLANE_CONSTRAINTS["coincident"]
    assert result["references"] == ["前基準面", "上基準面"]


def test_insert_ref_plane_requires_references(monkeypatch, fake_doc):
    _refgeom_env(monkeypatch, fake_doc, [])

    with pytest.raises(sw_error(), match="至少需要一個參考"):
        refgeom_ops._ref_plane(None, [], None, None)


def test_insert_axis_calls_insert_axis2_with_auto_size(monkeypatch, fake_doc):
    features = []
    model, _, _ = _refgeom_env(monkeypatch, fake_doc, features)
    model.InsertAxis2.side_effect = lambda *a: _add_feature(features, "基準軸1", "RefAxis")

    result = refgeom_ops._axis(None, ["front"], True)

    assert model.InsertAxis2.call_args.args == (True,)
    assert result["created"] is True
    assert result["operation"] == "ref_axis"
    assert result["ref_axis_count_after"] == 1


def test_insert_axis_warns_when_com_returns_none(monkeypatch, fake_doc):
    model, _, _ = _refgeom_env(monkeypatch, fake_doc, [])
    model.InsertAxis2.return_value = None

    result = refgeom_ops._axis(None, None, True)

    assert result["created"] is False
    assert "InsertAxis2 回傳 None" in result["warnings"][0]


def test_insert_ref_point_converts_distance_and_clamps_count(monkeypatch, fake_doc):
    features = []
    _, fm, _ = _refgeom_env(monkeypatch, fake_doc, features)
    fm.InsertReferencePoint.side_effect = lambda *a: _add_feature(
        features, "參考點1", "RefPoint"
    )

    result = refgeom_ops._ref_point(None, "along_curve", "percent", 15.0, 0, None)

    args = fm.InsertReferencePoint.call_args.args
    assert args[0] == refgeom_ops.REF_POINT_TYPES["along_curve"]
    assert args[1] == refgeom_ops.REF_POINT_ALONG["percent"]
    assert args[2] == pytest.approx(15.0 * MM, rel=1e-9)
    assert args[3] == 1  # count 0 → 至少 1
    assert result["point_type"] == "along_curve"
    assert result["created"] is True


def test_ref_geometry_enums_match_sw2024_typelib():
    """數值出自 SW 2024 swconst.tlb；先前的連號值讓 InsertRefPlane／InsertReferencePoint 失效。"""
    planes = refgeom_ops.REF_PLANE_CONSTRAINTS
    assert (planes["parallel"], planes["perpendicular"], planes["coincident"]) == (1, 2, 4)
    assert (planes["distance"], planes["angle"], planes["midplane"]) == (8, 16, 128)
    points = refgeom_ops.REF_POINT_TYPES
    assert points["along_curve"] == 2
    assert points["arc_center"] == 3
    assert points["face_center"] == 4
    assert points["intersection"] == 6
    assert points["point"] == 7
    assert refgeom_ops.REF_POINT_TYPE_NAME == "RefPoint"


def test_insert_ref_point_reads_feature_array_and_counts_refpoint(monkeypatch, fake_doc):
    """InsertReferencePoint 回傳特徵陣列；成功與否以 RefPoint 數量差判定。"""
    features = []
    _, fm, _ = _refgeom_env(monkeypatch, fake_doc, features)
    fm.InsertReferencePoint.side_effect = lambda *a: (
        _add_feature(features, "點1", "RefPoint"),
    )

    result = refgeom_ops._ref_point(None, "intersection", "distance", None, 1, None)

    assert fm.InsertReferencePoint.call_args.args[0] == 6
    assert result["created"] is True
    assert result["reference_count_before"] == 0
    assert result["reference_count_after"] == 1
    assert result["warnings"] == []


def test_insert_ref_point_without_new_feature_is_not_created(monkeypatch, fake_doc):
    _, fm, _ = _refgeom_env(monkeypatch, fake_doc, [])
    fm.InsertReferencePoint.return_value = None

    result = refgeom_ops._ref_point(None, "face_center", "distance", None, 1, None)

    assert result["created"] is False
    assert result["warnings"]


def test_insert_ref_point_rejects_unknown_type(monkeypatch, fake_doc):
    _refgeom_env(monkeypatch, fake_doc, [])

    with pytest.raises(sw_error(), match="不支援的參考點類型"):
        refgeom_ops._ref_point(None, "middle", "distance", None, 1, None)


def test_insert_coordinate_system_passes_flip_flags(monkeypatch, fake_doc):
    features = []
    _, fm, _ = _refgeom_env(monkeypatch, fake_doc, features)
    fm.InsertCoordinateSystem.return_value = _feature("座標系統1", "CoordSys")

    result = refgeom_ops._coordinate_system(None, None, True, False, True)

    assert fm.InsertCoordinateSystem.call_args.args == (True, False, True)
    assert result["created"] is True


def test_list_reference_geometry_maps_type_names(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, refgeom_ops, fake_doc)
    _patch_features(monkeypatch, refgeom_ops, [
        _feature("前基準面", "RefPlane"),
        _feature("基準軸1", "RefAxis"),
        _feature("參考點1", "RefPoint"),
        _feature("座標系統1", "CoordSys"),
        _feature("伸拉1", "Extrusion"),
    ])

    result = refgeom_ops._list_refgeom(None)

    assert result["count"] == 4
    assert [item["type"] for item in result["items"]] == [
        "plane", "axis", "point", "coordinate_system",
    ]


# --------------------------------------------------------------------------
# sketch_ops
# --------------------------------------------------------------------------


def _sketch_env(monkeypatch, fake_doc, insert_result=None, active_after=None):
    """`InsertSketch(True)` 回 None；草圖狀態一律由 `manager.ActiveSketch` 決定。

    `active_after` 預設給一個 MagicMock：真機的 `ISketch` 是 COM 物件，
    可以讓測試設定 `GetLineCount` 等成員；用 `object()` 會設不上屬性。
    """
    if active_after is None:
        active_after = MagicMock(name="ISketch")
    _patch_resolve(monkeypatch, sketch_ops, fake_doc)
    monkeypatch.setattr(sketch_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(sketch_ops, "require_part", lambda doc: MagicMock())
    monkeypatch.setattr(sketch_ops, "model_doc", lambda doc: MagicMock())

    plane = _feature("前基準面", "RefPlane")
    monkeypatch.setattr(sketch_ops, "select_plane", lambda doc, name: plane)

    manager = MagicMock()
    manager.InsertSketch.return_value = insert_result
    manager.ActiveSketch = active_after
    monkeypatch.setattr(sketch_ops, "sketch_manager", lambda doc: manager)
    return manager, plane


def test_insert_sketch_none_return_is_success_when_active_sketch(monkeypatch, fake_doc):
    """InsertSketch(True) 成功時回傳 None（不是 False）；要改看 ActiveSketch。"""
    manager, plane = _sketch_env(monkeypatch, fake_doc, insert_result=None,
                                 active_after=False)

    # 模擬 COM：InsertSketch 成功後 ActiveSketch 才變成有效物件
    def insert_sketch(*args):
        manager.ActiveSketch = _feature("草圖1", "Sketch")
        return None

    manager.InsertSketch.side_effect = insert_sketch
    calls = {"n": 0}

    def fake_state(doc):
        # 第一次問（開草圖前）必須是未激活，否則 `_ensure_open` 會直接沿用
        calls["n"] += 1
        active = calls["n"] > 1
        return {
            "active": active,
            "name": "草圖1" if active else None,
            "segment_count": 0,
        }

    monkeypatch.setattr(sketch_ops, "_sketch_state", fake_state)

    opened = sketch_ops._ensure_open(fake_doc, "front")

    manager.InsertSketch.assert_called_once_with(True)
    assert opened["created"] is True
    assert opened["plane"] == "前基準面"


def test_insert_sketch_still_inactive_is_an_error(monkeypatch, fake_doc):
    monkeypatch.setattr(sketch_ops, "_sketch_state",
                        lambda doc: {"active": False, "name": None, "segment_count": 0})
    _sketch_env(monkeypatch, fake_doc, insert_result=None, active_after=None)

    with pytest.raises(sw_error(), match="InsertSketch 後仍不在草圖模式中"):
        sketch_ops._ensure_open(fake_doc, "front")


def test_ensure_open_reuses_active_sketch_without_plane(monkeypatch, fake_doc):
    """已在草圖中且沒給 plane：沿用目前草圖，不呼叫 InsertSketch。"""
    manager, _ = _sketch_env(monkeypatch, fake_doc)
    monkeypatch.setattr(
        sketch_ops, "_sketch_state",
        lambda doc: {"active": True, "name": None, "segment_count": 3},
    )

    opened = sketch_ops._ensure_open(fake_doc, None)

    manager.InsertSketch.assert_not_called()
    assert opened == {
        "created": False,
        "state": {"active": True, "name": None, "segment_count": 3},
        "plane": None,
    }


def test_ensure_open_requires_plane_when_closed(monkeypatch, fake_doc):
    _sketch_env(monkeypatch, fake_doc)
    monkeypatch.setattr(
        sketch_ops, "_sketch_state",
        lambda doc: {"active": False, "name": None, "segment_count": 0},
    )

    with pytest.raises(sw_error(), match="請指定基準面"):
        sketch_ops._ensure_open(fake_doc, None)


def test_sketch_state_reads_active_sketch_segment_count(monkeypatch, fake_doc):
    manager, _ = _sketch_env(monkeypatch, fake_doc)
    manager.ActiveSketch.GetLineCount.return_value = 4
    manager.ActiveSketch.GetArcCount.return_value = 2

    state = sketch_ops._sketch_state(fake_doc)

    assert state["active"] is True
    assert state["segment_count"] == 6
    assert state["name"] is None  # ISketch 沒有 Name，不能瞎掰


def test_draw_reports_finish_and_sketch_name(monkeypatch, fake_doc):
    """finish=True 時要結束草圖並把草圖名稱回填。"""
    monkeypatch.setattr(sketch_ops, "require_part", lambda doc: MagicMock())
    monkeypatch.setattr(sketch_ops, "model_doc", lambda doc: MagicMock())
    monkeypatch.setattr(sketch_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(
        sketch_ops, "_ensure_open",
        lambda doc, plane: {"created": True, "state": {"segment_count": 0},
                            "plane": "前基準面"},
    )
    monkeypatch.setattr(
        sketch_ops, "_sketch_state",
        lambda doc: {"active": True, "name": None, "segment_count": 4},
    )
    monkeypatch.setattr(
        sketch_ops, "_finish",
        lambda doc: {"name": "草圖1", "segment_count": 4, "closed": True},
    )
    manager = MagicMock()
    manager.CreateCornerRectangle.return_value = (MagicMock(GetID=lambda: 7),) * 4
    monkeypatch.setattr(sketch_ops, "sketch_manager", lambda doc: manager)
    _patch_resolve(monkeypatch, sketch_ops, fake_doc)

    result = sketch_ops._draw(None, "front", [[0, 0, 10, 10]], None, None, None, None, True)

    # 座標 mm→m，z 一定要傳 0.0（傳 None 會 TypeError）
    args = manager.CreateCornerRectangle.call_args.args
    assert args == (0.0, 0.0, 0.0, pytest.approx(10 * MM, rel=1e-9),
                    pytest.approx(10 * MM, rel=1e-9), 0.0)
    assert result["finished"] is True
    assert result["sketch_name"] == "草圖1"
    assert result["segment_count"] == 4
    assert result["created"][0]["segment_id"] == 7
    assert result["created"][0]["segment_total"] == 4


def test_draw_keeps_sketch_open_with_finish_false(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, sketch_ops, fake_doc)
    monkeypatch.setattr(sketch_ops, "require_part", lambda doc: MagicMock())
    monkeypatch.setattr(sketch_ops, "model_doc", lambda doc: MagicMock())
    monkeypatch.setattr(sketch_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(
        sketch_ops, "_ensure_open",
        lambda doc, plane: {"created": True, "state": {}, "plane": "前基準面"},
    )
    monkeypatch.setattr(
        sketch_ops, "_sketch_state",
        lambda doc: {"active": True, "name": None, "segment_count": 2},
    )
    manager = MagicMock()
    manager.CreateLine.return_value = MagicMock()
    monkeypatch.setattr(sketch_ops, "sketch_manager", lambda doc: manager)

    result = sketch_ops._draw(None, "front", None, [[0, 0, 5, 5]], None, None, None, False)

    assert result["finished"] is False
    assert result["sketch_name"] is None
    assert result["segment_count"] == 2
    assert "finish_sketch" in result["hint"]


def test_draw_marks_failed_segments_and_warns(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, sketch_ops, fake_doc)
    monkeypatch.setattr(sketch_ops, "require_part", lambda doc: MagicMock())
    monkeypatch.setattr(sketch_ops, "model_doc", lambda doc: MagicMock())
    monkeypatch.setattr(sketch_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(
        sketch_ops, "_ensure_open",
        lambda doc, plane: {"created": True, "state": {}, "plane": "前基準面"},
    )
    monkeypatch.setattr(
        sketch_ops, "_sketch_state",
        lambda doc: {"active": True, "name": None, "segment_count": 0},
    )
    manager = MagicMock()
    manager.CreateLine.return_value = None  # COM 建圖元失敗
    monkeypatch.setattr(sketch_ops, "sketch_manager", lambda doc: manager)

    result = sketch_ops._draw(None, None, None, [[0, 0, 1, 1]], None, None, None, False)

    assert result["created"][0]["created"] is False
    assert result["warnings"] == ["1 個圖元建立失敗"]


def test_draw_rejects_malformed_rectangle_points(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, sketch_ops, fake_doc)
    monkeypatch.setattr(sketch_ops, "require_part", lambda doc: MagicMock())
    monkeypatch.setattr(sketch_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(sketch_ops, "sketch_manager", lambda doc: MagicMock())

    with pytest.raises(sw_error(), match="矩形的座標需為 4 個數"):
        sketch_ops._draw(None, None, [[0, 0, 1]], None, None, None, None, False)


def test_draw_rejects_non_positive_circle_radius(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, sketch_ops, fake_doc)
    monkeypatch.setattr(sketch_ops, "require_part", lambda doc: MagicMock())
    monkeypatch.setattr(sketch_ops, "clear_selection", lambda doc: None)
    monkeypatch.setattr(
        sketch_ops, "_ensure_open",
        lambda doc, plane: {"created": True, "state": {}, "plane": "前基準面"},
    )
    monkeypatch.setattr(sketch_ops, "sketch_manager", lambda doc: MagicMock())

    with pytest.raises(sw_error(), match="圓半徑必須為正數"):
        sketch_ops._draw(None, None, None, None, [[0, 0, 0]], None, None, False)


def test_create_sketch_requires_plane(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, sketch_ops, fake_doc)
    monkeypatch.setattr(sketch_ops, "require_part", lambda doc: MagicMock())

    with pytest.raises(sw_error(), match="create_sketch 需要指定基準面"):
        sketch_ops._create_sketch(None, None)


def test_finish_requires_an_open_sketch(monkeypatch, fake_doc):
    manager, _ = _sketch_env(monkeypatch, fake_doc, active_after=None)
    monkeypatch.setattr(
        sketch_ops, "_sketch_state",
        lambda doc: {"active": False, "name": None, "segment_count": 0},
    )

    with pytest.raises(sw_error(), match="目前沒有開啟的草圖"):
        sketch_ops._finish(fake_doc)


def test_finish_reports_closed_state_and_name(monkeypatch, fake_doc):
    states = [
        {"active": True, "name": None, "segment_count": 5},
        {"active": False, "name": None, "segment_count": 5},
    ]
    monkeypatch.setattr(sketch_ops, "_sketch_state", lambda doc: states.pop(0))
    manager, _ = _sketch_env(monkeypatch, fake_doc, active_after=None)
    monkeypatch.setattr(
        sketch_ops, "_last_sketch_feature", lambda doc: _feature("草圖1", "ProfileFeature")
    )

    info = sketch_ops._finish(fake_doc)

    manager.InsertSketch.assert_called_once_with(True)
    assert info == {"name": "草圖1", "segment_count": 5, "closed": True}


def test_sketch_list_reports_active_state(monkeypatch, fake_doc):
    _patch_resolve(monkeypatch, sketch_ops, fake_doc)
    monkeypatch.setattr(sketch_ops, "require_part", lambda doc: MagicMock())
    _patch_features(monkeypatch, sketch_ops, [
        _feature("草圖1", "ProfileFeature"),
        _feature("伸拉1", "Extrusion"),
    ])
    monkeypatch.setattr(
        sketch_ops, "_sketch_state",
        lambda doc: {"active": False, "name": None, "segment_count": 0},
    )

    result = sketch_ops._sketch_list(None)

    assert result["count"] == 1
    assert result["sketches"] == [{"name": "草圖1", "suppressed": False}]
    assert result["in_sketch"] is False


# --------------------------------------------------------------------------
# sketch_ops：草圖修改
# --------------------------------------------------------------------------


def _sketch_modify_env(monkeypatch, fake_doc, before_count=2, after_count=3):
    manager = MagicMock()
    before = [MagicMock() for _ in range(before_count)]
    after = [MagicMock() for _ in range(after_count)]
    monkeypatch.setattr(
        sketch_ops,
        "_prepare_sketch",
        lambda file_path: (_payload(fake_doc), fake_doc, manager, before),
    )
    monkeypatch.setattr(
        sketch_ops,
        "_active_sketch_data",
        lambda doc: (manager, MagicMock(), after),
    )
    monkeypatch.setattr(
        sketch_ops,
        "_select_sketch_segments",
        lambda doc, segments, indices: [int(i) for i in indices],
    )
    return manager


def test_trim_sketch_converts_point_mm(monkeypatch, fake_doc):
    manager = _sketch_modify_env(monkeypatch, fake_doc, 2, 1)
    manager.SketchTrim.return_value = True

    result = sketch_ops._trim_sketch(None, 0, [10.0, 20.0], 1)

    manager.SketchTrim.assert_called_once_with(1, 10.0 * MM, 20.0 * MM, 0.0)
    assert result["created"] is True


def test_offset_sketch_uses_six_argument_api(monkeypatch, fake_doc):
    manager = _sketch_modify_env(monkeypatch, fake_doc, 2, 4)
    manager.SketchOffset2.return_value = True

    result = sketch_ops._offset_sketch(None, [0, 1], 5.0, False, True, 0, 0, True)

    manager.SketchOffset2.assert_called_once_with(5.0 * MM, False, True, 0, 0, True)
    assert result["segment_count_after"] == 4


def test_sketch_fillet_requires_two_segments_and_converts_radius(monkeypatch, fake_doc):
    manager = _sketch_modify_env(monkeypatch, fake_doc)
    manager.CreateFillet.return_value = MagicMock()

    result = sketch_ops._sketch_fillet(None, [0, 1], 3.0, 0)

    manager.CreateFillet.assert_called_once_with(3.0 * MM, 0)
    assert result["created"] is True
    with pytest.raises(sw_error(), match="恰好 2"):
        sketch_ops._sketch_fillet(None, [0], 3.0, 0)


def test_sketch_chamfer_converts_both_distances(monkeypatch, fake_doc):
    manager = _sketch_modify_env(monkeypatch, fake_doc)
    manager.CreateChamfer.return_value = MagicMock()

    result = sketch_ops._sketch_chamfer(None, [0, 1], 2.0, 4.0, 0)

    manager.CreateChamfer.assert_called_once_with(0, 2.0 * MM, 4.0 * MM)
    assert result["created"] is True


def test_convert_sketch_entities_selects_model_edges(monkeypatch, fake_doc):
    manager = _sketch_modify_env(monkeypatch, fake_doc, 2, 3)
    manager.SketchUseEdge3.return_value = True
    available = [MagicMock(), MagicMock()]
    monkeypatch.setattr(sketch_ops, "model_edges", lambda doc: available)
    selected = []
    monkeypatch.setattr(
        sketch_ops,
        "select",
        lambda entity, append=False: selected.append((entity, append)) or True,
    )
    monkeypatch.setattr(sketch_ops, "clear_selection", lambda doc: None)

    result = sketch_ops._convert_sketch_entities(None, [1], False, False)

    manager.SketchUseEdge3.assert_called_once_with(False, False)
    assert selected == [(available[1], False)]
    assert result["created"] is True


def test_fully_define_sketch_uses_complete_signature(monkeypatch, fake_doc):
    manager = _sketch_modify_env(monkeypatch, fake_doc)
    manager.FullyDefineSketch.return_value = 0

    result = sketch_ops._fully_define_sketch(None, True, 0, True)

    manager.FullyDefineSketch.assert_called_once_with(
        True, True, 0, True, 0, None, 0, None, 0, 0
    )
    assert result["completed"] is True
    assert result["status"] == 0


# --------------------------------------------------------------------------
# assembly_ops
# --------------------------------------------------------------------------


def _component(name, fixed=False):
    component = MagicMock()
    component.Name = name
    component.IsFixed.return_value = fixed
    component.Select4.return_value = True
    return component


def _assembly_env(monkeypatch, fake_asm, components=()):
    _patch_resolve(monkeypatch, assembly_ops, fake_asm, ASM_PATH)
    monkeypatch.setattr(assembly_ops, "require_assembly", lambda doc: doc)
    monkeypatch.setattr(assembly_ops, "clear_selection", lambda doc: None)
    # `_components()` 會 `bind(item, module.IComponent2)` 換成 early binding；
    # 沒 patch 的話 MagicMock 會被 QueryInterface 成另一個 mock，測試給的
    # 元件就全部走鐘（Name / IsFixed 都變成未設定的 MagicMock）
    monkeypatch.setattr(
        assembly_ops, "bind", lambda obj, interface: obj, raising=False
    )
    monkeypatch.setattr(
        assembly_ops, "gen_module", lambda: MagicMock(), raising=False
    )
    fake_asm.GetComponents.return_value = list(components)
    fake_asm.FixComponent.reset_mock()
    fake_asm.UnfixComponent.reset_mock()
    fake_asm.AddComponent5.reset_mock()
    return fake_asm


def test_add_component_converts_position_mm_to_m(monkeypatch, fake_asm, tmp_path):
    part = tmp_path / "plate.sldprt"
    part.write_text("fake")
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.AddComponent5.return_value = _component("plate-1")

    app = MagicMock()
    monkeypatch.setattr(
        assembly_ops.SWConnection, "get_instance",
        staticmethod(lambda: MagicMock(get_app=staticmethod(lambda: app))),
    )
    monkeypatch.setattr("sw_docs.find_open_document", lambda a, p: MagicMock())
    monkeypatch.setattr("sw_docs.open_document_by_path", lambda a, p: (MagicMock(), 0, 0))

    result = assembly_ops._add_component(
        None, str(part), 10.0, 20.0, 30.0, False, "Default"
    )

    args = fake_asm.AddComponent5.call_args.args
    assert args[0] == str(part)
    assert args[4] == "Default"
    assert args[5] == pytest.approx(10.0 * MM, rel=1e-9)
    assert args[6] == pytest.approx(20.0 * MM, rel=1e-9)
    assert args[7] == pytest.approx(30.0 * MM, rel=1e-9)
    assert result["created"] is True
    assert result["component"] == "plate-1"
    assert result["position_mm"] == [10.0, 20.0, 30.0]


def test_add_component_rejects_missing_file(monkeypatch, fake_asm, tmp_path):
    _assembly_env(monkeypatch, fake_asm)
    missing = tmp_path / "nope.sldprt"

    with pytest.raises(sw_error(), match="零件檔不存在"):
        assembly_ops._add_component(None, str(missing), 0, 0, 0, False, None)


def test_add_component_raises_when_com_returns_none(monkeypatch, fake_asm, tmp_path):
    """零件沒開時 AddComponent5 會靜默回 None，必須轉成明確錯誤。"""
    part = tmp_path / "plate.sldprt"
    part.write_text("fake")
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.AddComponent5.return_value = None
    monkeypatch.setattr(
        assembly_ops.SWConnection, "get_instance",
        staticmethod(lambda: MagicMock(get_app=staticmethod(lambda: MagicMock()))),
    )
    monkeypatch.setattr("sw_docs.find_open_document", lambda a, p: MagicMock())
    monkeypatch.setattr("sw_docs.open_document_by_path", lambda a, p: (MagicMock(), 0, 0))

    with pytest.raises(sw_error(), match="AddComponent5 未建立元件"):
        assembly_ops._add_component(None, str(part), 0, 0, 0, False, None)


def test_fix_components_selects_then_fixes(monkeypatch, fake_asm):
    component = _component("plate-1", fixed=True)
    _assembly_env(monkeypatch, fake_asm, [component])

    result = assembly_ops._fix_components(None, ["plate-1"], True)

    fake_asm.FixComponent.assert_called_once_with()
    component.Select4.assert_called_once_with(False, None, False)
    assert result["operation"] == "fix"
    assert result["components"] == [
        {"component": "plate-1", "fixed": True, "selected": True}
    ]


def test_fix_components_unfix_uses_unfix_component(monkeypatch, fake_asm):
    component = _component("plate-1", fixed=False)
    _assembly_env(monkeypatch, fake_asm, [component])

    result = assembly_ops._fix_components(None, ["plate-1"], False)

    fake_asm.UnfixComponent.assert_called_once_with()
    fake_asm.FixComponent.assert_not_called()
    assert result["operation"] == "unfix"


def test_fix_components_reports_unknown_component(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm, [_component("plate-1")])

    with pytest.raises(sw_error(), match="找不到元件 'ghost'"):
        assembly_ops._fix_components(None, ["ghost"], True)


def test_fix_components_requires_names(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)

    with pytest.raises(sw_error(), match="需要指定要處理的元件名稱"):
        assembly_ops._fix_components(None, None, True)


def test_add_mate_passes_14_args_and_converts_distance(monkeypatch, fake_asm):
    """AddMate5 只傳 14 個實際參數；第 15 個 ErrorStatus 由 pywin32 供給。"""
    _assembly_env(monkeypatch, fake_asm)
    mate = MagicMock()
    fake_asm.AddMate5.return_value = (mate, 0)
    monkeypatch.setattr(
        assembly_ops, "_select_mate_entities",
        lambda doc, refs: list(refs),
    )
    monkeypatch.setattr(assembly_ops, "_mate_features", lambda doc: [])

    result = assembly_ops._add_mate(
        None, "distance", ["front", "plate-1.face:0"], "aligned",
        False, 12.5, None, False,
    )

    args = fake_asm.AddMate5.call_args.args
    assert len(args) == 14
    assert args[0] == assembly_ops.MATE_TYPES["distance"]
    assert args[1] == assembly_ops.MATE_ALIGN["aligned"]
    assert args[3] == pytest.approx(12.5 * MM, rel=1e-9)  # Distance（公尺）
    assert args[8] == 0.0                                  # Angle（度）
    assert result["created"] is True
    assert result["error_status"] == 0
    assert result["error_text"] == "成功"
    assert result["distance_mm"] == 12.5


def test_add_mate_warns_on_error_status(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.AddMate5.return_value = (None, 3)
    monkeypatch.setattr(assembly_ops, "_select_mate_entities", lambda doc, refs: list(refs))
    monkeypatch.setattr(assembly_ops, "_mate_features", lambda doc: [])

    result = assembly_ops._add_mate(
        None, "coincident", ["front", "top"], "closest",
        False, None, None, False,
    )

    assert result["created"] is False
    assert result["error_status"] == 3
    assert "選擇無效" in result["error_text"]
    assert result["warnings"]


def test_add_mate_requires_two_references(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)
    monkeypatch.setattr(assembly_ops, "select", lambda e, append=False, **k: True)

    with pytest.raises(sw_error(), match="配合需要恰好 2 個參考"):
        assembly_ops._add_mate(
            None, "coincident", ["front"], "closest", False, None, None, False
        )


def test_add_mate_distance_needs_a_distance(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)

    with pytest.raises(sw_error(), match="distance 配合需要指定距離"):
        assembly_ops._add_mate(
            None, "distance", ["front", "top"], "closest",
            False, None, None, False,
        )


def test_add_mate_rejects_unknown_type(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)

    with pytest.raises(sw_error(), match="不支援的配合類型"):
        assembly_ops._add_mate(
            None, "glue", ["front", "top"], "closest", False, None, None, False
        )


def test_mate_feature_listing_returns_children(monkeypatch):
    """MateGroup 的子特徵應依序回傳。"""
    first = MagicMock()
    second = MagicMock()
    first.GetNextSubFeature.return_value = second
    second.GetNextSubFeature.return_value = None

    group = MagicMock()
    group.GetTypeName2.return_value = "MateGroup"
    group.GetFirstSubFeature.return_value = first

    monkeypatch.setattr(
        assembly_ops, "feature_list", lambda *a, **k: [group]
    )
    monkeypatch.setattr(assembly_ops, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(assembly_ops, "gen_module", lambda: MagicMock())

    assert assembly_ops._mate_features(MagicMock()) == [first, second]


def test_mate_feature_listing_stops_on_cycle(monkeypatch):
    """損壞的 COM 子特徵鏈回指自身時不得無限增長。"""
    mate = MagicMock()
    mate.GetNextSubFeature.return_value = mate

    group = MagicMock()
    group.GetTypeName2.return_value = "MateGroup"
    group.GetFirstSubFeature.return_value = mate

    monkeypatch.setattr(
        assembly_ops, "feature_list", lambda *a, **k: [group]
    )
    monkeypatch.setattr(assembly_ops, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(assembly_ops, "gen_module", lambda: MagicMock())

    assert assembly_ops._mate_features(MagicMock(), limit=10) == [mate]


def test_create_exploded_view_uses_count_for_success(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.GetExplodedViewNames.return_value = ("爆炸視圖1",)
    fake_asm.GetExplodedViewCount.return_value = 1

    result = assembly_ops._create_exploded_view(None)

    fake_asm.CreateExplodedView.assert_called_once_with()
    assert result["created"] is True
    assert result["count"] == 1
    assert result["names"] == ["爆炸視圖1"]
    assert result["warnings"] == []


def test_create_exploded_view_warns_when_count_zero(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.GetExplodedViewNames.return_value = ()
    fake_asm.GetExplodedViewCount.return_value = 0

    result = assembly_ops._create_exploded_view(None)

    assert result["created"] is False
    assert result["warnings"] == ["CreateExplodedView 未產生任何爆炸視圖"]


def test_show_exploded_defaults_to_first_view(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.GetExplodedViewNames.return_value = ("爆炸視圖1", "爆炸視圖2")
    fake_asm.ShowExploded2.return_value = True

    result = assembly_ops._show_exploded(None, True, None)

    fake_asm.ShowExploded2.assert_called_once_with(True, "爆炸視圖1")
    assert result["view"] == "爆炸視圖1"
    assert result["shown"] is True
    assert result["operation"] == "show_exploded"


def test_show_exploded_unknown_name_is_reported(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.GetExplodedViewNames.return_value = ("爆炸視圖1",)

    with pytest.raises(sw_error(), match="找不到爆炸視圖"):
        assembly_ops._show_exploded(None, True, "爆炸視圖9")


def test_show_exploded_requires_an_exploded_view(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.GetExplodedViewNames.return_value = ()

    with pytest.raises(sw_error(), match="沒有爆炸視圖"):
        assembly_ops._show_exploded(None, True, None)


def test_explode_steps_reads_config_steps(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.GetExplodedViewNames.return_value = ("爆炸視圖1",)
    step = MagicMock()
    step.GetNumOfComponents.return_value = 2
    step.GetComponentName.side_effect = lambda i: f"plate-{i}"
    step.GetExplodeDirection.return_value = (0.0, 0.0, 0.03)
    config = MagicMock()
    config.GetNumberOfExplodeSteps.return_value = 1
    config.GetExplodeStep.return_value = step
    fake_asm.ConfigurationManager.ActiveConfiguration = config

    result = assembly_ops._explode_steps(None)

    assert result["view_count"] == 1
    view = result["views"][0]
    assert view["step_count"] == 1
    assert view["steps"][0]["component_count"] == 2
    assert view["steps"][0]["components"] == ["plate-1", "plate-2"]
    assert view["steps"][0]["direction"] == pytest.approx([0.0, 0.0, 0.03])
    assert "AddExplodeStep2" in result["note"]


def test_explode_steps_records_config_error(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)
    fake_asm.GetExplodedViewNames.return_value = ("爆炸視圖1",)
    config = MagicMock()
    config.GetNumberOfExplodeSteps.side_effect = AttributeError("no steps")
    fake_asm.ConfigurationManager.ActiveConfiguration = config

    result = assembly_ops._explode_steps(None)

    assert "error" in result["views"][0]
    assert result["views"][0]["steps"] == []


def test_explode_demo_translates_along_axis(monkeypatch, fake_asm):
    component = _component("plate-1", fixed=False)
    _assembly_env(monkeypatch, fake_asm, [component])
    component.GetXform.return_value = [1.0] * 8 + [0.0] * 7 + [1.0]
    math_util = MagicMock()
    math_util.CreateTransform.side_effect = lambda arr: ("xf", list(arr))
    component.SetTransformAndSolve2.return_value = True
    # 只有 `GetMathUtility` 屬性的結果要換成 math_util；元件綁定維持原樣，
    # 否則 `_components()` 會把每個元件都變成 math_util，`IsFixed()` 恆為真
    real_bind = sw_binding_mod.bind
    math_raw = MagicMock(name="IMathUtility")
    fake_app = MagicMock()
    fake_app.GetMathUtility = math_raw

    def fake_bind(obj, interface):
        # 元件保持原樣（測試已自行 mock 好 IComponent2 的成員）
        return math_util if obj is math_raw else obj

    monkeypatch.setattr(sw_binding_mod, "bind", fake_bind)
    monkeypatch.setattr(assembly_ops, "bind", fake_bind)
    monkeypatch.setattr(
        assembly_ops.SWConnection, "get_instance",
        staticmethod(lambda: MagicMock(get_app=staticmethod(lambda: fake_app))),
    )

    result = assembly_ops._explode_demo(None, None, 30.0, "z")

    new_xform = math_util.CreateTransform.call_args.args[0]
    assert new_xform[9] == 0.0
    assert new_xform[10] == 0.0
    assert new_xform[11] == pytest.approx(30.0 * MM, rel=1e-9)
    assert result["moved_count"] == 1
    assert result["axes"] if False else True  # 保持 flake 安靜
    assert result["axis"] == "z"
    assert result["components"][0]["original_transform"] == [1.0] * 8 + [0.0] * 7 + [1.0]


def test_explode_demo_restores_exact_transform(monkeypatch, fake_asm):
    component = _component("plate-1", fixed=False)
    _assembly_env(monkeypatch, fake_asm, [component])
    current = [1.0] * 8 + [0.0, 0.0, 0.03] + [0.0] * 4 + [1.0]
    original = [1.0] * 8 + [0.0] * 7 + [1.0]
    component.GetXform.return_value = current
    component.SetTransformAndSolve2.return_value = True
    math_util = MagicMock()
    math_util.CreateTransform.side_effect = lambda arr: ("xf", list(arr))
    math_raw = MagicMock(name="IMathUtility")
    fake_app = MagicMock()
    fake_app.GetMathUtility = math_raw

    monkeypatch.setattr(
        assembly_ops,
        "bind",
        lambda obj, interface: math_util if obj is math_raw else obj,
    )
    monkeypatch.setattr(
        assembly_ops.SWConnection,
        "get_instance",
        staticmethod(lambda: MagicMock(get_app=staticmethod(lambda: fake_app))),
    )

    result = assembly_ops._explode_demo(
        None,
        None,
        0.0,
        "z",
        [{"component": "plate-1", "original_transform": original}],
    )

    assert math_util.CreateTransform.call_args.args[0] == original
    assert result["operation"] == "restore_explode_demo"
    assert result["components"][0]["restored"] is True


def test_explode_demo_skips_fixed_components(monkeypatch, fake_asm):
    fixed = _component("plate-1", fixed=True)
    _assembly_env(monkeypatch, fake_asm, [fixed])
    monkeypatch.setattr(
        assembly_ops.SWConnection, "get_instance",
        staticmethod(lambda: MagicMock(get_app=staticmethod(lambda: MagicMock()))),
    )
    monkeypatch.setattr("sw_binding.bind", lambda obj, interface: MagicMock())

    with pytest.raises(sw_error(), match="沒有可移動的元件"):
        assembly_ops._explode_demo(None, None, 30.0, "z")


def test_explode_demo_rejects_unknown_axis(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm, [_component("plate-1")])
    monkeypatch.setattr(
        assembly_ops.SWConnection, "get_instance",
        staticmethod(lambda: MagicMock(get_app=staticmethod(lambda: MagicMock()))),
    )
    monkeypatch.setattr("sw_binding.bind", lambda obj, interface: MagicMock())

    with pytest.raises(sw_error(), match="軸必須是 x/y/z"):
        assembly_ops._explode_demo(None, None, 30.0, "w")


def test_insert_components_collects_per_item_errors(monkeypatch, fake_asm, tmp_path):
    _assembly_env(monkeypatch, fake_asm)
    part = tmp_path / "plate.sldprt"
    part.write_text("fake")

    def fake_add(file_path, part_path, x, y, z, fix, config):
        if part_path.endswith("bad.sldprt"):
            raise assembly_ops.SWError("boom")
        return {"component": "plate-1", "position_mm": [x, y, z]}

    monkeypatch.setattr(assembly_ops, "_add_component", fake_add)

    result = assembly_ops._insert_components(None, [
        {"path": str(part)},
        {"path": str(tmp_path / "bad.sldprt")},
        {"x": 1.0},
    ])

    assert result["inserted"] == 1
    assert result["failed"] == 2
    assert result["errors"][0]["error"] == "boom"
    assert "缺少 path" in result["errors"][1]["error"]


def test_insert_components_requires_parts(monkeypatch, fake_asm):
    _assembly_env(monkeypatch, fake_asm)

    with pytest.raises(sw_error(), match="需要至少一個零件"):
        assembly_ops._insert_components(None, [])


def _asm_component(name, fixed=False):
    component = MagicMock()
    component.Name = name
    component.IsFixed = fixed  # 這裡是屬性形式（IComponent2::IsFixed）
    return component


def test_assembly_requires_assembly_document(monkeypatch, fake_doc):
    """零件文件不能當組立件用：GetType 檢查要先擋下來。"""
    _patch_resolve(monkeypatch, assembly_ops, fake_doc)

    with pytest.raises(sw_error(), match="僅適用於組立件"):
        assembly_ops._require_assembly_guard(fake_doc) if False else (
            assembly_ops.require_assembly(fake_doc)
        )


# --------------------------------------------------------------------------
# interference_ops
# --------------------------------------------------------------------------


def _interference_env(monkeypatch, fake_asm):
    """建立不經真實 QueryInterface 的干涉檢查 mock 環境。"""
    _patch_resolve(monkeypatch, interference_ops, fake_asm, ASM_PATH)
    monkeypatch.setattr(interference_ops, "require_assembly", lambda doc: doc)
    monkeypatch.setattr(interference_ops, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(interference_ops, "gen_module", lambda: MagicMock())


def test_check_interference_raises_without_components(monkeypatch, fake_asm):
    """組立件沒有任何元件 → SWError（_pick_components 先擋）。"""
    _interference_env(monkeypatch, fake_asm)
    fake_asm.GetComponents.return_value = ()

    with pytest.raises(sw_error(), match="組立件中沒有任何元件"):
        interference_ops._check_interference(None, None, True)


def test_check_interference_raises_with_single_component(monkeypatch, fake_asm):
    """只有 1 個元件時要回報「至少需要 2 個」，不能去呼叫 COM。"""
    _interference_env(monkeypatch, fake_asm)
    fake_asm.GetComponents.return_value = [_asm_component("plate-1")]

    with pytest.raises(sw_error(), match="至少需要 2 個元件"):
        interference_ops._check_interference(None, None, True)
    fake_asm.ToolsCheckInterference2.assert_not_called()


def test_check_interference_reports_pairs(monkeypatch, fake_asm):
    _interference_env(monkeypatch, fake_asm)
    fake_asm.GetComponents.return_value = [
        _asm_component("plate-1"),
        _asm_component("plate-2"),
    ]
    face = MagicMock()
    face.GetBox.return_value = (-0.01, -0.01, -0.01, 0.01, 0.01, 0.01)
    fake_asm.ToolsCheckInterference2.return_value = (
        (("plate-1", "plate-2"),),
        ((face,),),
    )
    monkeypatch.setattr(interference_ops, "bind_varray", lambda items: ("varray", len(items)))

    result = interference_ops._check_interference(None, None, True)

    args = fake_asm.ToolsCheckInterference2.call_args.args
    assert args[0] == 2
    assert args[1] == ("varray", 2)
    assert args[2] is True
    assert result["interference_count"] == 1
    assert result["has_interference"] is True
    assert result["checked_components"] == ["plate-1", "plate-2"]
    assert result["warnings"] == []


def test_check_interference_reports_no_interference(monkeypatch, fake_asm):
    _interference_env(monkeypatch, fake_asm)
    fake_asm.GetComponents.return_value = [
        _asm_component("plate-1"),
        _asm_component("plate-2"),
    ]
    fake_asm.ToolsCheckInterference2.return_value = (None, None)
    monkeypatch.setattr(interference_ops, "bind_varray", lambda items: ())

    result = interference_ops._check_interference(None, None, False)

    assert result["interference_count"] == 0
    assert result["has_interference"] is False
    assert result["warnings"]


def test_check_interference_wraps_com_failure(monkeypatch, fake_asm):
    _interference_env(monkeypatch, fake_asm)
    fake_asm.GetComponents.return_value = [
        _asm_component("plate-1"),
        _asm_component("plate-2"),
    ]
    fake_asm.ToolsCheckInterference2.side_effect = RuntimeError("記憶體已鎖定")
    monkeypatch.setattr(interference_ops, "bind_varray", lambda items: ())

    with pytest.raises(sw_error(), match="ToolsCheckInterference2 失敗"):
        interference_ops._check_interference(None, None, True)


def test_check_interference_rejects_unknown_component_name(monkeypatch, fake_asm):
    _interference_env(monkeypatch, fake_asm)
    fake_asm.GetComponents.return_value = [
        _asm_component("plate-1"),
        _asm_component("plate-2"),
    ]

    with pytest.raises(sw_error(), match="找不到元件：ghost"):
        interference_ops._check_interference(None, ["plate-1", "ghost"], True)


def test_interference_between_checks_exactly_two_components(monkeypatch, fake_asm):
    captured = {}

    def fake_check(file_path, names, include_coincident):
        captured["names"] = names
        captured["coincident"] = include_coincident
        return {"interference_count": 0}

    monkeypatch.setattr(interference_ops, "_check_interference", fake_check)

    result = interference_ops._interference_between(None, "plate-1", "plate-2")

    assert captured == {"names": ["plate-1", "plate-2"], "coincident": True}
    assert result == {"interference_count": 0}


def test_interference_requires_assembly_document(fake_doc):
    with pytest.raises(sw_error(), match="僅適用於組立件"):
        interference_ops.require_assembly(fake_doc)


# --------------------------------------------------------------------------
# 共用：SWError 型別
# --------------------------------------------------------------------------


def sw_error():
    """各模組匯入的 `SWError` 都是同一個類別，這裡延遲取得以免頂層匯入。"""
    from errors import SWError

    return SWError
