"""回歸測試：2026-12-01 全工具實機驗證找到的 COM 呼叫錯誤。

每個測試鎖住 SW 2024 SP5 真機確認過的呼叫方式（mock COM，不需 SolidWorks）。
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from tools import annotation, assembly, balloons, notes, sketch_ops, table_ops
from tools import export as export_module
from tools.model_common import MM


def _payload(doc, path="C:/tmp/doc.slddrw"):
    return {"doc": doc, "path": path, "source": "open", "errors": 0, "warnings": 0}


def _identity_binding(monkeypatch, module):
    monkeypatch.setattr(module, "bind", lambda obj, interface: obj)
    monkeypatch.setattr(module, "gen_module", lambda: MagicMock())


# --------------------------------------------------------------------------
# sort_bom_table：IBomTableSortData 用 SetColumnIndex / SetAscending / SortMethod
# --------------------------------------------------------------------------


def test_sort_bom_table_configures_sort_data_with_setters(monkeypatch):
    doc = MagicMock()
    doc.GetType = 3
    doc.GetPathName = "C:/tmp/asm.slddrw"
    doc.GetSheetNames = []
    monkeypatch.setattr(table_ops, "resolve_document", lambda *a, **k: _payload(doc))
    monkeypatch.setattr(table_ops, "_as", lambda table, name: table)
    sort_data = MagicMock()
    bom = MagicMock()
    bom.GetBomTableSortData.return_value = sort_data
    bom.Sort.return_value = True
    table_ops._REGISTRY.clear()
    table_ops._register(doc, "View1", bom)

    result = table_ops._sort_bom_table(None, 0, 1, False, "literal")

    sort_data.SetColumnIndex.assert_called_once_with(0, 1)
    sort_data.SetAscending.assert_called_once_with(0, False)
    assert sort_data.SortMethod == table_ops.SORT_METHODS["literal"]
    bom.Sort.assert_called_once_with(sort_data)
    assert result["applied"] is True
    table_ops._REGISTRY.clear()


# --------------------------------------------------------------------------
# 氣球：early-bound INote.GetText 是方法，不能把 bound method 放進 JSON
# --------------------------------------------------------------------------


class _EarlyBoundNote:
    def GetText(self):
        return "1"

    def GetBalloonInfo(self):
        return (1, 2, "1")


def test_balloon_read_calls_early_bound_methods():
    assert balloons._read(_EarlyBoundNote(), "GetText") == "1"
    assert balloons._read(None, "GetText", default="x") == "x"


def test_list_balloons_result_is_json_serializable(monkeypatch):
    view = MagicMock()
    view.Name = "View1"
    monkeypatch.setattr(balloons, "_drawing_doc", lambda path: (MagicMock(), _payload(None)))
    monkeypatch.setattr(balloons, "_sheet", lambda doc: MagicMock())
    monkeypatch.setattr(balloons, "_views", lambda sheet: [view])
    monkeypatch.setattr(balloons, "_balloon_notes", lambda v: [_EarlyBoundNote()])

    result = balloons._list_balloons(None)

    json.dumps(result)
    assert result["balloons"][0]["text"] == "1"
    assert result["balloons"][0]["info"] == [1, 2, "1"]


# --------------------------------------------------------------------------
# read_assembly_mates：late-bound GetMateEntityCount 是屬性
# --------------------------------------------------------------------------


def test_process_mate_feature_accepts_property_style_entity_count(monkeypatch):
    monkeypatch.setattr(assembly, "_bound", lambda obj, name: obj)
    component = MagicMock()
    component.Name2 = "plate_c-1"
    entity = MagicMock()
    entity.ReferenceComponent = component
    entity.ReferenceType2 = 4
    entity.EntityParams = None

    class _LateBoundMate:
        Type = 3            # parallel
        GetMateEntityCount = 1   # 屬性，不是方法

        def MateEntity(self, index):
            return entity

    sub_feat = MagicMock()
    sub_feat.GetSpecificFeature2 = _LateBoundMate()
    sub_feat.Name = "平行1"

    result = assembly._process_mate_feature(sub_feat, "plate_c-1")

    assert result is not None
    assert result["type"] == "parallel"
    assert result["entities"][0]["component"] == "plate_c-1"


# --------------------------------------------------------------------------
# save_drawing：改用 IModelDoc2::SaveAs，並以檔案判定
# --------------------------------------------------------------------------


def _active_doc(monkeypatch, doc):
    conn = MagicMock()
    conn.get_active_doc.return_value = doc
    monkeypatch.setattr(export_module.SWConnection, "get_instance", lambda: conn)


def test_save_drawing_uses_saveas_and_reports_file(monkeypatch, tmp_path):
    target = tmp_path / "copy.slddrw"
    doc = MagicMock()
    doc.GetType = export_module.SW_DOC_DRAWING
    doc.GetPathName = str(tmp_path / "orig.slddrw")
    doc.SaveAs.side_effect = lambda path: (open(path, "wb").write(b"x"), True)[1]
    _active_doc(monkeypatch, doc)

    result = export_module._save_drawing(str(target))

    doc.SaveAs.assert_called_once_with(str(target))
    doc.Save3.assert_not_called()
    assert result["status"] == "saved"
    assert result["size_bytes"] == 1


def test_save_drawing_rejects_non_drawing_and_unsaved(monkeypatch):
    part = MagicMock()
    part.GetType = 1
    _active_doc(monkeypatch, part)
    with pytest.raises(export_module.SWError, match="工程圖"):
        export_module._save_drawing(None)

    unsaved = MagicMock()
    unsaved.GetType = export_module.SW_DOC_DRAWING
    unsaved.GetPathName = ""
    _active_doc(monkeypatch, unsaved)
    with pytest.raises(export_module.SWError, match="file_path"):
        export_module._save_drawing(None)


# --------------------------------------------------------------------------
# insert_model_dimensions：AllViews=True，或先 SelectByID2 選取單一視圖
# --------------------------------------------------------------------------


def _dimension_env(monkeypatch, counts):
    drawing = MagicMock()
    drawing.GetType = 3
    app = MagicMock()
    app.ActiveDoc = drawing
    conn = MagicMock()
    conn.get_app.return_value = app
    monkeypatch.setattr(annotation.SWConnection, "get_instance", lambda: conn)
    monkeypatch.setattr(annotation, "_discover_view_names", lambda d: ["V1", "V2"])
    sequence = iter(counts)
    monkeypatch.setattr(annotation, "_view_dimension_counts", lambda d: next(sequence))
    _identity_binding(monkeypatch, annotation)
    return drawing


def test_insert_model_dimensions_all_views_uses_allviews_true(monkeypatch):
    drawing = _dimension_env(monkeypatch, [{"V1": 0, "V2": 0}, {"V1": 2, "V2": 4}])

    result = annotation._insert_model_dimensions(None, "all")

    args = drawing.InsertModelAnnotations3.call_args.args
    assert args[2] is True
    drawing.ActivateView.assert_not_called()
    assert result["dimensions_added"] == 6
    assert result["warnings"] == []


def test_insert_model_dimensions_single_view_selects_view_first(monkeypatch):
    drawing = _dimension_env(monkeypatch, [{"V1": 0}, {"V1": 2}])
    drawing.Extension.SelectByID2.return_value = True

    result = annotation._insert_model_dimensions("V1", "all")

    drawing.Extension.SelectByID2.assert_called_once()
    assert drawing.Extension.SelectByID2.call_args.args[:2] == ("V1", "DRAWINGVIEW")
    assert drawing.InsertModelAnnotations3.call_args.args[2] is False
    assert result["results"] == [{
        "view": "V1", "inserted": True, "dimensions_before": 0,
        "dimensions_after": 2, "annotations_count": 2,
        "method": "InsertModelAnnotations3", "errors": None,
    }]


def test_insert_model_dimensions_reports_no_change(monkeypatch):
    _dimension_env(monkeypatch, [{"V1": 3, "V2": 0}, {"V1": 3, "V2": 0}])

    result = annotation._insert_model_dimensions(None, "all")

    assert result["dimensions_added"] == 0
    assert result["warnings"]


# --------------------------------------------------------------------------
# insert_hole_table：先選原點頂點與孔邊線，再 InsertHoleTable2
# --------------------------------------------------------------------------


def test_insert_hole_table_selects_origin_and_holes_then_registers(monkeypatch):
    doc = MagicMock()
    doc.GetPathName = "C:/tmp/plate.slddrw"
    view = MagicMock()
    vertex, circle, line = MagicMock(), MagicMock(), MagicMock()
    view.GetVisibleEntities2.side_effect = lambda comp, kind: (
        [circle, line] if kind == notes.VIEW_ENTITY_EDGE else [vertex]
    )
    table = MagicMock()
    view.InsertHoleTable2.return_value = table
    for entity in (vertex, circle):
        entity.Select4.return_value = True

    monkeypatch.setattr(notes, "_drawing_doc", lambda path: (doc, _payload(doc)))
    monkeypatch.setattr(notes, "_view_by_name", lambda d, name: view)
    monkeypatch.setattr(notes, "_drawing_interface", lambda d: MagicMock())
    monkeypatch.setattr(notes, "_clear_selection", lambda d: None)
    monkeypatch.setattr(notes, "_is_circular_edge", lambda edge: edge is circle)
    _identity_binding(monkeypatch, notes)
    table_ops._REGISTRY.clear()

    result = notes._insert_hole_table(None, "View2", "view", 0.3, 0.25, "", "A")

    vertex.Select4.assert_called_once()
    assert vertex.Select4.call_args.args[0] is False
    assert circle.Select4.call_args.args[0] is True
    line.Select4.assert_not_called()
    view.InsertHoleTable2.assert_called_once_with(False, 0.3, 0.25, 1, "A", "")
    assert result["created"] is True
    assert result["circle_edges"] == 1
    assert table_ops._REGISTRY[table_ops._key("C:/tmp/plate.slddrw")] == [("View2", table)]
    table_ops._REGISTRY.clear()


def test_insert_hole_table_requires_circular_edges(monkeypatch):
    doc = MagicMock()
    view = MagicMock()
    view.GetVisibleEntities2.side_effect = lambda comp, kind: [MagicMock()]
    monkeypatch.setattr(notes, "_drawing_doc", lambda path: (doc, _payload(doc)))
    monkeypatch.setattr(notes, "_view_by_name", lambda d, name: view)
    monkeypatch.setattr(notes, "_drawing_interface", lambda d: MagicMock())
    monkeypatch.setattr(notes, "_clear_selection", lambda d: None)
    monkeypatch.setattr(notes, "_is_circular_edge", lambda edge: False)
    _identity_binding(monkeypatch, notes)

    with pytest.raises(notes.SWError, match="圓形邊線"):
        notes._insert_hole_table(None, "View1", "view", 0.0, 0.0, "", "A")


# --------------------------------------------------------------------------
# trim_sketch：option 0 先用 SelectByID2 在修剪點選取；以長度變化判定
# --------------------------------------------------------------------------


def _segment(length_m):
    segment = MagicMock()
    segment.GetLength.return_value = length_m
    return segment


def test_trim_closest_selects_by_point_and_detects_length_change(monkeypatch):
    doc = MagicMock()
    manager = MagicMock()
    manager.SketchTrim.return_value = False  # 真機成功時也可能回 False
    before = [_segment(0.040), _segment(0.020)]
    after = [_segment(0.020), _segment(0.020)]
    monkeypatch.setattr(sketch_ops, "_prepare_sketch", lambda path: (_payload(doc), doc, manager, before))
    monkeypatch.setattr(sketch_ops, "_active_sketch_data", lambda d: (manager, MagicMock(), after))
    monkeypatch.setattr(sketch_ops, "_sketch_point_to_model", lambda d, x, y: (x, y, 0.0))
    monkeypatch.setattr(sketch_ops, "clear_selection", lambda d: None)
    selected = MagicMock(side_effect=AssertionError("option 0 不可用 segment 選取"))
    monkeypatch.setattr(sketch_ops, "_select_sketch_segments", selected)
    model = MagicMock()
    model.Extension.SelectByID2.return_value = True
    monkeypatch.setattr(sketch_ops, "model_doc", lambda d: model)
    _identity_binding(monkeypatch, sketch_ops)

    result = sketch_ops._trim_sketch(None, 0, [15.0, 0.0], 0)

    args = model.Extension.SelectByID2.call_args.args
    assert args[:2] == ("", "SKETCHSEGMENT")
    assert args[2] == pytest.approx(15.0 * MM)
    manager.SketchTrim.assert_called_once_with(0, 15.0 * MM, 0.0, 0.0)
    assert result["created"] is True
    assert result["selection"] == "point"
    assert result["segment_lengths_mm_after"] == [20.0, 20.0]


def test_trim_reports_unchanged_sketch(monkeypatch):
    doc = MagicMock()
    manager = MagicMock()
    manager.SketchTrim.return_value = True
    same = [_segment(0.040), _segment(0.020)]
    monkeypatch.setattr(sketch_ops, "_prepare_sketch", lambda path: (_payload(doc), doc, manager, same))
    monkeypatch.setattr(sketch_ops, "_active_sketch_data", lambda d: (manager, MagicMock(), same))
    monkeypatch.setattr(sketch_ops, "_select_sketch_segments", lambda d, s, i: [int(x) for x in i])

    result = sketch_ops._trim_sketch(None, 0, [15.0, 0.0], 3)

    assert result["created"] is False
    assert result["warnings"] == ["SketchTrim 未改變草圖"]


@pytest.mark.parametrize(
    "array, sketch_point, expected",
    [
        # 上基準面（SW 2024 實測 ArrayData）：草圖 Y = 模型 −Z
        ([1, 0, 0, 0, 0, 1, 0, -1, 0, 0, 0, 0, 1], (0.015, 0.005), (0.015, 0.0, -0.005)),
        # 右基準面：草圖 X = 模型 −Z
        ([0, 0, 1, 0, 1, 0, -1, 0, 0, 0, 0, 0, 1], (0.015, 0.0), (0.0, 0.0, -0.015)),
        # 前基準面：恆等
        ([1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1], (0.015, 0.0), (0.015, 0.0, 0.0)),
    ],
)
def test_sketch_point_to_model_inverts_model_to_sketch_array(monkeypatch, array, sketch_point, expected):
    transform = MagicMock()
    transform.ArrayData = array + [0, 0, 0]
    sketch = MagicMock()
    sketch.ModelToSketchTransform = transform
    manager = MagicMock()
    manager.ActiveSketch = sketch
    monkeypatch.setattr(sketch_ops, "sketch_manager", lambda doc: manager)
    _identity_binding(monkeypatch, sketch_ops)

    result = sketch_ops._sketch_point_to_model(MagicMock(), *sketch_point)

    assert result == pytest.approx(expected)
