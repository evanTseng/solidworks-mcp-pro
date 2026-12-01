# Test Traceability Matrix

_Generated 2026-12-01 from 100 MCP tools._

## Verification layers

- **Unit**: deterministic mock-COM behavior, validation, conversion, and failure paths.
- **Real workflow**: temporary SolidWorks files through the actual MCP handler and STA worker.
- A workflow-level mark means the module participates in a real chain, not every parameter combination.
- Physical printing and destructive reference breaking are intentionally not automated.

## Tier-level acceptance

| Tier | Unit suites | Real verifier | Latest result |
|---|---|---|---|
| 0 | connection, timeout, docs, config, lifecycle | `smoke_test.py` + `tier0_lifecycle_verify.py` | 7/7 + 7/7 |
| 1 | `test_query.py` | `tier1_verify.py` | 6/6 |
| 2 | Tier 2 + drawing/annotation/table/balloon suites | `tier2_verify.py` | 10/10 |
| 3 | `test_tier3_modeling.py` | `tier3_verify.py` | 20/20 |
| 4 | `test_tier4_ops.py` + export logic | `tier4_verify.py` | 10/10 |

## Tool matrix

| Tool | Tier/group | Unit evidence | Real-machine evidence | Direct real case |
|---|---|---|---|---|
| `add_center_lines_and_marks` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `add_chamfer` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `add_component` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `add_datum_and_gtol` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `add_dimension` | Core annotation | test_annotation_helpers.py | tier2_verify.py workflow | workflow/unit only |
| `add_fillet` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `add_hole_callouts` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | workflow/unit only |
| `add_mate` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `add_multi_jog_leader` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `add_note` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `add_revision_symbol` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `add_shell` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `add_stacked_balloon` | Tier 2 | test_tier2_drawing.py; test_balloon.py | workflow-level; options unit-tested | workflow/unit only |
| `add_surface_finish` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `add_weld_symbol` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `auto_add_reference_dimensions` | Core annotation | test_annotation_helpers.py | tier2_verify.py workflow | workflow/unit only |
| `batch_export` | Tier 4 | test_tier4_ops.py | tier4_verify.py 10/10 | yes |
| `capture_drawing` | Core export | test_export_logic.py | capture/PDF covered by existing workflow, not every mode | workflow/unit only |
| `capture_view` | Core export | test_export_logic.py | capture/PDF covered by existing workflow, not every mode | workflow/unit only |
| `capture_view_oriented` | Core export | test_export_logic.py | capture/PDF covered by existing workflow, not every mode | workflow/unit only |
| `check_external_references` | Tier 4 | test_tier4_ops.py | tier4_verify.py 10/10 | yes |
| `check_interference` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `check_interference_between` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `circular_pattern` | Tier 3 | test_tier3_modeling.py | tier3_verify.py safe failure + mirror | workflow/unit only |
| `close_document` | Tier 0/Core | test_sw_docs.py; test_sw_connection.py; test_document_lifecycle.py | smoke_test.py + tier0_lifecycle_verify.py | workflow/unit only |
| `convert_sketch_entities` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `create_assembly` | Tier 0/Core | test_sw_docs.py; test_sw_connection.py; test_document_lifecycle.py | smoke_test.py + tier0_lifecycle_verify.py | yes |
| `create_auxiliary_view` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | workflow/unit only |
| `create_break_out_section` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `create_break_view` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | workflow/unit only |
| `create_drawing` | Core drawing | test_drawing.py; test_custom_view.py | tier1/2 verifier setup | workflow/unit only |
| `create_exploded_view` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `create_part` | Tier 0/Core | test_sw_docs.py; test_sw_connection.py; test_document_lifecycle.py | smoke_test.py + tier0_lifecycle_verify.py | yes |
| `create_sketch` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `crop_view` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `cut_extrude` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `edit_balloon_properties` | Tier 2 | test_tier2_drawing.py; test_balloon.py | workflow-level; options unit-tested | workflow/unit only |
| `explode_demo_by_transform` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `export_table` | Tier 2 | test_tier2_drawing.py; test_bom_table.py | workflow-level; table variants unit-tested | workflow/unit only |
| `export_to_format` | Tier 4 | test_tier4_ops.py | tier4_verify.py 10/10 | yes |
| `extrude` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `finish_sketch` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `fix_components` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `fully_define_sketch` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `get_bounding_box` | Tier 1 | test_query.py | tier1_verify.py 6/6 | yes |
| `get_custom_properties` | Tier 1 | test_query.py | tier1_verify.py 6/6 | yes |
| `get_document_info` | Tier 1 | test_query.py | tier1_verify.py 6/6 | yes |
| `get_feature_tree` | Core assembly analysis | test_assembly.py | tier3_verify.py assembly model | workflow/unit only |
| `get_mass_properties` | Tier 1 | test_query.py | tier1_verify.py 6/6 | yes |
| `insert_axis` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `insert_balloon` | Core annotation | test_annotation_helpers.py | tier2_verify.py workflow | workflow/unit only |
| `insert_bom_table` | Core annotation | test_annotation_helpers.py | tier2_verify.py workflow | workflow/unit only |
| `insert_components` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `insert_coordinate_system` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `insert_custom_view` | Core drawing | test_drawing.py; test_custom_view.py | tier1/2 verifier setup | workflow/unit only |
| `insert_detail_view` | Core drawing | test_drawing.py; test_custom_view.py | tier1/2 verifier setup | workflow/unit only |
| `insert_general_table` | Tier 2 | test_tier2_drawing.py; test_bom_table.py | workflow-level; table variants unit-tested | workflow/unit only |
| `insert_hole_table` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | workflow/unit only |
| `insert_model_dimensions` | Core annotation | test_annotation_helpers.py | tier2_verify.py workflow | workflow/unit only |
| `insert_ref_plane` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `insert_ref_plane_angle` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `insert_ref_plane_offset` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `insert_ref_point` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `insert_section_view` | Core drawing | test_drawing.py; test_custom_view.py | tier1/2 verifier setup | workflow/unit only |
| `insert_standard_views` | Core drawing | test_drawing.py; test_custom_view.py | tier1/2 verifier setup | workflow/unit only |
| `insert_standard_views_aligned` | Core drawing | test_drawing.py; test_custom_view.py | tier1/2 verifier setup | workflow/unit only |
| `linear_pattern` | Tier 3 | test_tier3_modeling.py | tier3_verify.py safe failure + mirror | yes |
| `list_balloons` | Tier 2 | test_tier2_drawing.py; test_balloon.py | workflow-level; options unit-tested | workflow/unit only |
| `list_explode_steps` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `list_model_edges` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `list_model_faces` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `list_model_features` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `list_open_documents` | Tier 0/Core | test_sw_docs.py; test_sw_connection.py; test_document_lifecycle.py | smoke_test.py + tier0_lifecycle_verify.py | workflow/unit only |
| `list_reference_geometry` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `list_sheets_and_views` | Tier 1 | test_query.py | tier1_verify.py 6/6 | yes |
| `list_sketches` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `list_tables` | Tier 2 | test_tier2_drawing.py; test_bom_table.py | workflow-level; table variants unit-tested | workflow/unit only |
| `list_views_detail` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | workflow/unit only |
| `measure` | Tier 1 | test_query.py | tier1_verify.py 6/6 | yes |
| `mirror_features` | Tier 3 | test_tier3_modeling.py | tier3_verify.py safe failure + mirror | yes |
| `model_sketch` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `offset_sketch` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `open_document` | Tier 0/Core | test_sw_docs.py; test_sw_connection.py; test_document_lifecycle.py | smoke_test.py + tier0_lifecycle_verify.py | workflow/unit only |
| `pack_and_go` | Tier 4 | test_tier4_ops.py | tier4_verify.py 10/10 | yes |
| `print_drawing` | Tier 4 | test_tier4_ops.py | tier4_verify.py 10/10 | yes |
| `probe_display_api` | Core export | test_export_logic.py | capture/PDF covered by existing workflow, not every mode | workflow/unit only |
| `probe_drawing_edges` | Core annotation | test_annotation_helpers.py | tier2_verify.py workflow | workflow/unit only |
| `read_assembly_mates` | Core assembly analysis | test_assembly.py | tier3_verify.py assembly model | workflow/unit only |
| `rebuild_document` | Tier 0/Core | test_sw_docs.py; test_sw_connection.py; test_document_lifecycle.py | smoke_test.py + tier0_lifecycle_verify.py | yes |
| `restore_explode_demo` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `revolve` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `save_as_pdf` | Core export | test_export_logic.py | capture/PDF covered by existing workflow, not every mode | workflow/unit only |
| `save_document` | Tier 0/Core | test_sw_docs.py; test_sw_connection.py; test_document_lifecycle.py | smoke_test.py + tier0_lifecycle_verify.py | yes |
| `save_drawing` | Core export | test_export_logic.py | capture/PDF covered by existing workflow, not every mode | workflow/unit only |
| `set_sheet_properties` | Tier 2 | test_tier2_drawing.py | tier2_verify.py | yes |
| `show_exploded_view` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `sketch_chamfer` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |
| `sketch_fillet` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | yes |
| `sort_bom_table` | Tier 2 | test_tier2_drawing.py; test_bom_table.py | workflow-level; table variants unit-tested | workflow/unit only |
| `trim_sketch` | Tier 3 | test_tier3_modeling.py | tier3_verify.py | workflow/unit only |

## Deliberate exclusions

- `physical_print=true` is not automated because it sends an external physical action.
- Breaking external references is not implemented; the Tier 4 checker is read-only.
- `DeleteExplodeStep` is prohibited because it hangs the validated SolidWorks instance.
- Native linear/circular pattern success is not expected; the real test verifies safe fast failure.

Regenerate with `python tools/generate_test_matrix.py` after changing tool registration.
