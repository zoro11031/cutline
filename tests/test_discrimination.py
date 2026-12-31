"""Does each guard's test class actually discriminate, or only refuse?

A guard tested solely on the failure case is still unproven: a function
hardwired to "always refuse" passes every such test. The mirror is just as
bad — a class full of negative cases is passed by a function that can only
say "fine". The mutation cases below check both kinds of failure.

So for each guard, hardwire it **both** ways and require its test class to
notice each time. A check that can only answer one way then fails at least
one direction, and a check wired to a constant fails both.

This runs the other test classes in-process, which is unusual, but the
alternative is a one-off script run once by hand, and a proving run which
does not happen alongside the thing it certifies is not evidence about it. It is
cheap: nine sub-suites of a few tests each.
"""

import io
import math
import unittest
from unittest import mock

from cutline import (presets, ble, calibration, config, corner_test, design_tools, emboss, importer, insets, materials, matrix_copy, nest_job, pixscan, cutters, editor_model, graphtec, job, regmarks, rfcomm, sheet, sketch, sketch_edge, stipple,
                         starting_guide, stencilcraft, sticker_print, testcut, tooling, transport, twomf, studio3_export, verify)


def _run(class_paths, failfast=False):
    loader = unittest.TestLoader()
    suite = unittest.TestSuite(
        [loader.loadTestsFromName(p) for p in class_paths])
    return unittest.TextTestRunner(stream=io.StringIO(), failfast=failfast).run(suite)


# (module, attribute, stub, description, the classes that must object)
def _force_verification_row(label, allowed):
    original = verify.expectations_met

    def force(*args, **kwargs):
        _, rows = original(*args, **kwargs)
        for row in rows:
            if row.label == label:
                row.ok = allowed
        return all(row.ok for row in rows), rows

    return force


def refuse_depth(codes):
    raise transport.TransportError("refused")


def refuse_sticker_ink(*args):
    raise ValueError("registration marks")


def spend_past_the_cap(budget, count):
    raise importer.ImportError_("StencilCraft document flattens to more than 0 points.")


CASES = (
    (presets, "predates_software_overcut", lambda *a, **k: False, "older presets never get the Software Overcut notice",
     ["tests.test_guards.TestSoftwareOvercutNoticeForOlderPresets"]),
    (presets, "predates_software_overcut", lambda *a, **k: True, "every preset gets the Software Overcut notice",
     ["tests.test_guards.TestSoftwareOvercutNoticeForOlderPresets"]),
    (calibration, "value_errors", lambda *a: [], "machine calibration range always allows",
     ["tests.test_guards.TestMachineCalibrationGuards"]),
    (calibration, "value_errors", lambda *a: ["out of range"], "machine calibration range always refuses",
     ["tests.test_guards.TestMachineCalibrationGuards"]),
    (calibration, "machine_errors", lambda *a: [], "every cutter accepted for machine calibration",
     ["tests.test_guards.TestMachineCalibrationGuards"]),
    (calibration, "machine_errors", lambda *a: ["unsupported"], "every cutter refused for machine calibration",
     ["tests.test_guards.TestMachineCalibrationGuards"]),
    (calibration, "nothing_measured", lambda *a, **k: False, "untouched readings always stored",
     ["tests.test_guards.TestMachineCalibrationGuards"]),
    (calibration, "nothing_measured", lambda *a, **k: True, "measured readings never stored",
     ["tests.test_guards.TestMachineCalibrationGuards"]),
    (calibration, "readback_errors", lambda *a: [], "calibration read-back always accepted",
     ["tests.test_guards.TestMachineCalibrationGuards"]),
    (calibration, "readback_errors", lambda *a: ["mismatch"], "calibration read-back always refused",
     ["tests.test_guards.TestMachineCalibrationGuards"]),
    (cutters, "wireless_refusal", lambda *a: "", "unverified Bluetooth always accepted",
     ["tests.test_guards.TestWirelessVerification"]),
    (cutters, "wireless_refusal", lambda *a: "refused", "verified Bluetooth always refused",
     ["tests.test_guards.TestWirelessVerification"]),
    (sticker_print, "check_print_area", lambda *a: None, "sticker print guard always allows",
     ["tests.test_sticker_print.TestStickerPrint.test_export_refuses_to_overwrite_archive_if_print_covers_a_mark"]),
    (sticker_print, "check_print_area", refuse_sticker_ink, "sticker print guard always refuses",
     ["tests.test_sticker_print.TestStickerPrint.test_export_refuses_to_overwrite_archive_if_print_covers_a_mark"]),
    (cutters, "usb_refusal", lambda *a: "", "every endpoint accepted",
     ["tests.test_cutter_detection.TestExactEndpoint.test_refusal_changes_with_endpoint_and_model"]),
    (cutters, "usb_refusal", lambda *a: "refused", "every endpoint refused",
     ["tests.test_cutter_detection.TestExactEndpoint.test_refusal_changes_with_endpoint_and_model"]),

    (rfcomm, "bonded", lambda *a: True, "every cutter taken as paired",
     ["tests.test_bluetooth.TestPairing.test_bonded_reads_bluez_both_ways"]),
    (rfcomm, "bonded", lambda *a: False, "every cutter paired again",
     ["tests.test_bluetooth.TestPairing.test_bonded_reads_bluez_both_ways"]),
    (cutters, "unpaired", lambda *a: False, "no found cutter paired on choosing",
     ["tests.test_cutter_detection.TestExactEndpoint.test_only_a_search_runs_the_classic_inquiry"]),
    (cutters, "unpaired", lambda *a: True, "every cutter paired on choosing",
     ["tests.test_cutter_detection.TestExactEndpoint.test_only_a_search_runs_the_classic_inquiry"]),
    (graphtec.Device, "supports_holder", lambda *a: True, "every holder accepted",
     ["tests.test_guards.TestInstalledTools"]),
    (graphtec.Device, "supports_holder", lambda *a: False, "every holder refused",
     ["tests.test_guards.TestInstalledTools"]),
    (transport, "pause_refusal", lambda *a: "", "a planned pause always allowed without Resume",
     ["tests.test_guards.TestLayerPauseNeedsControl"]),
    (transport, "pause_refusal", lambda *a: "refused", "every job refused as if it paused",
     ["tests.test_guards.TestLayerPauseNeedsControl"]),
    (transport, "check_autoblade", lambda codes: None, "depth always allowed",
     ["tests.test_guards.TestInstalledTools"]),
    (transport, "check_autoblade", refuse_depth, "depth always refused",
     ["tests.test_guards.TestInstalledTools"]),
    (job, "inkscape_registration_errors", lambda *a: [],
     "Inkscape registration always allows",
     ["tests.test_inkscape_import.TestInkscapeImport", "tests.test_guards.TestStudio3MarkRefusals"]),
    (job, "inkscape_registration_errors", lambda *a: ["blocked"],
     "Inkscape registration always refuses",
     ["tests.test_inkscape_import.TestInkscapeImport", "tests.test_guards.TestStudio3MarkRefusals"]),
    (job, "imported_page_errors", lambda *a: [],
     "SVG page guard always allows", ["tests.test_imported_page.ImportedPage"]),
    (job, "imported_page_errors", lambda *a: ["SVG page mismatch"],
     "SVG page guard always refuses", ["tests.test_imported_page.ImportedPage"]),
    (job, "imported_mode_errors", lambda *a: [],
     "Imported mode guard always allows", ["tests.test_imported_page.ImportedPage"]),
    (job, "imported_mode_errors", lambda *a: ["cross mode unsupported"],
     "Imported mode guard always refuses", ["tests.test_imported_page.ImportedPage"]),
    (regmarks, "off_sheet", lambda *a, **k: [],
     "off_sheet never reports anything off the sheet",
     ["tests.test_regmarks.TestClearance"]),
    (regmarks, "off_sheet", lambda *a, **k: ["x"],
     "off_sheet reports everything off the sheet",
     ["tests.test_regmarks.TestClearance"]),
    (regmarks, "untested_warning", lambda *a, **k: "",
     "the untested-marks warning never fires",
     ["tests.test_guards.TestUntestedMarkGeometry"]),
    (regmarks, "untested_warning", lambda *a, **k: "These registration marks have not been tested on a cutter: x",
     "the untested-marks warning fires for every sheet",
     ["tests.test_guards.TestUntestedMarkGeometry"]),
    (regmarks.Limit, "allows", lambda *a: True, "every mark value is within the limits",
     ["tests.test_guards.TestMarkLimitRefusal"]),
    (regmarks.Limit, "allows", lambda *a: False, "no mark value is within the limits",
     ["tests.test_guards.TestMarkLimitRefusal"]),
    (regmarks, "collisions", lambda *a, **k: [],
     "collisions never reports a collision",
     ["tests.test_regmarks.TestClearance"]),
    (regmarks, "collisions", lambda *a, **k: ["x"],
     "collisions reports a collision always",
     ["tests.test_regmarks.TestClearance"]),
    (regmarks, "mask_hints", lambda *a, **k: [],
     "mask_hints never warns about a crowded card",
     ["tests.test_guards.TestMaskHintsFire"]),
    (stencilcraft, "_finite", lambda value: True, "every StencilCraft number taken as a finite float",
     ["tests.test_guards.TestStencilCraftHostileInput"]),
    (stencilcraft, "_finite", lambda value: False, "no StencilCraft number taken as a finite float",
     ["tests.test_guards.TestStencilCraftHostileInput"]),
    (stencilcraft, "_spend", lambda budget, count: None, "StencilCraft flattening never reaches the point cap",
     ["tests.test_guards.TestStencilCraftHostileInput"]),
    (stencilcraft, "_spend", spend_past_the_cap, "StencilCraft flattening always past the point cap",
     ["tests.test_guards.TestStencilCraftHostileInput"]),
    (stencilcraft, "_override_pairs", lambda value: value, "StencilCraft layer overrides taken unchecked",
     ["tests.test_guards.TestStencilCraftHostileInput"]),
    (stencilcraft, "_override_pairs", lambda value: None, "StencilCraft layer overrides never used",
     ["tests.test_guards.TestStencilCraftHostileInput"]),
)

CASES += tuple(
    (editor_model, guard, lambda *_, answer=allowed: answer,
     f"{label} always {'allows' if allowed else 'refuses'}",
     ["tests.test_editor_model.TestScaleSelection"])
    for guard, label in (("_valid_scale_factor", "scale factor guard"),
                         ("_number", "scale coordinate and size range guard"),
                         ("_valid_scaled_size", "scale minimum size guard"))
    for allowed in (True, False)
)

CASES += (
    (graphtec, "start_shift_errors", lambda *args: [], "a cut moved past an edge by its start shift never refused",
     ["tests.test_guards.TestStartShiftGuard"]),
    (graphtec, "start_shift_errors", lambda *args: ["Cut start offset moves the cuts past an edge."],
     "every cut without a mark scan refused for its start shift", ["tests.test_guards.TestStartShiftGuard"]),
    (graphtec, "start_height_errors", lambda *args: [], "a cut that keeps its place never refused above the minimum",
     ["tests.test_guards.TestStartShiftGuard"]),
    (graphtec, "start_height_errors", lambda *args: ["This cut would start above Minimum start height."],
     "every cut that keeps its place refused for the minimum", ["tests.test_guards.TestStartShiftGuard"]),
    (graphtec, "start_shift_mm", lambda top_mm, start_offset_mm=(0.0, 0.0), min_start_y_mm=0.0: (0.0, 0.0),
     "Cut start offset and Minimum start height never move a cut", ["tests.test_send.TestCutStartShift"]),
)

CASES += tuple(
    (verify, "legacy_cut_window", lambda *args, ok=allowed: verify.Row("legacy cut window", "", "", ok),
     f"legacy cut window on samples always {'allows' if allowed else 'refuses'}",
     ["tests.test_guards.TestStartShiftGuard.test_legacy_samples_and_dial_in_require_a_shifted_cut_window"])
    for allowed in (True, False)
)

CASES += tuple(
    (verify, "expectations_met", _force_verification_row("legacy cut window", allowed),
     f"legacy cut window always {'allows' if allowed else 'refuses'}",
     ["tests.test_guards.TestLegacyCutWindowGuard.test_legacy_cut_window_must_match_the_sheet",
      "tests.test_guards.TestStartShiftGuard.test_legacy_cut_window_must_match_the_shifted_sheet"])
    for allowed in (True, False)
)

CASES += tuple(
    (verify, "expectations_met", _force_verification_row("cuts inside the sheet", allowed),
     f"cuts inside the sheet, moved by a start shift, always {'allows' if allowed else 'refuses'}",
     ["tests.test_send.TestCutStartShift.test_the_sheet_check_follows_the_move_and_never_passes_the_cutters_corner"])
    for allowed in (True, False)
)

CASES += tuple(
    (verify, "expectations_met", _force_verification_row(label, allowed),
     f"{label} always {'allows' if allowed else 'refuses'}",
     ["tests.test_imported_paths.TestImportedPaths"])
    for label in ("imported path geometry", "cuts inside the sheet")
    for allowed in (True, False)
)

CASES += (
    (graphtec, "start_shift_errors", lambda *args: [], "a cut moved past an edge by its start shift never refused",
     ["tests.test_guards.TestStartShiftGuard"]),
    (graphtec, "start_shift_errors", lambda *args: ["Cut start offset moves the cuts past an edge."],
     "every cut without a mark scan refused for its start shift", ["tests.test_guards.TestStartShiftGuard"]),
    (graphtec, "start_height_errors", lambda *args: [], "a cut that keeps its place never refused above the minimum",
     ["tests.test_guards.TestStartShiftGuard"]),
    (graphtec, "start_height_errors", lambda *args: ["This cut would start above Minimum start height."],
     "every cut that keeps its place refused for the minimum", ["tests.test_guards.TestStartShiftGuard"]),
    (graphtec, "start_shift_mm", lambda top_mm, start_offset_mm=(0.0, 0.0), min_start_y_mm=0.0: (0.0, 0.0),
     "Cut start offset and Minimum start height never move a cut", ["tests.test_send.TestCutStartShift"]),
)

CASES += tuple(
    (verify, "legacy_cut_window", lambda *args, ok=allowed: verify.Row("legacy cut window", "", "", ok),
     f"legacy cut window on samples always {'allows' if allowed else 'refuses'}",
     ["tests.test_guards.TestStartShiftGuard.test_legacy_samples_and_dial_in_require_a_shifted_cut_window"])
    for allowed in (True, False)
)

CASES += tuple(
    (verify, "expectations_met", _force_verification_row("legacy cut window", allowed),
     f"legacy cut window always {'allows' if allowed else 'refuses'}",
     ["tests.test_guards.TestStartShiftGuard.test_legacy_cut_window_must_match_the_shifted_sheet"])
    for allowed in (True, False)
)

CASES += tuple(
    (verify, "expectations_met", _force_verification_row("cuts inside the sheet", allowed),
     f"cuts inside the sheet, moved by a start shift, always {'allows' if allowed else 'refuses'}",
     ["tests.test_send.TestCutStartShift.test_the_sheet_check_follows_the_move_and_never_passes_the_cutters_corner"])
    for allowed in (True, False)
)

CASES += tuple(
    (verify, "expectations_met", _force_verification_row(label, allowed),
     f"{label} always {'allows' if allowed else 'refuses'}",
     ["tests.test_templates.TestVerificationRefuses.test_cameo_4_sets_the_standard_mat_before_searching_for_marks"])
    for label in ("registration mat setup", "registration mark dimensions")
    for allowed in (True, False)
)

CASES += tuple(
    (verify, "expectations_met", _force_verification_row(label, allowed),
     f"{label} always {'allows' if allowed else 'refuses'}",
     [f"tests.test_send.TestRegistrationOnly.{test}"])
    for label, test in (
        ("scan command", "test_manual_registration_is_checked_and_waits_for_the_scan_result"),
        ("scan search start", "test_search_start_is_verified_against_the_captured_letter_window"),
    )
    for allowed in (True, False)
)

CASES += tuple(
    (verify, "expectations_met", _force_verification_row(label, allowed),
     f"{label} always {'allows' if allowed else 'refuses'}", [test])
    for label, test in (
        ("scheduled path geometry", "tests.test_toolpath.TestToolpathSchedule.test_schedule_is_validated_and_geometric_changes_are_detected"),
        ("cutting mat setup", "tests.test_send.TestMediaHandling.test_matless_blank_sheet_explicitly_sets_the_device_boundary"),
        ("return to start", "tests.test_send.TestMediaHandling.test_return_to_start_verifies_the_correct_trailer_for_each_dialect"),
    )
    for allowed in (True, False)
)

CASES += tuple(
    (verify, "expectations_met", _force_verification_row(label, allowed),
     f"{label} always {'allows' if allowed else 'refuses'}",
     [f"tests.test_send.TestStudioMediaControls.{test}"])
    for label, test in (
        ("active cutter settings", "test_active_cutter_settings_detect_corrupted_wire_values"),
        ("point overcut", "test_line_segment_overcut_uses_holder_and_disables_on_pen"),
        ("track enhancing", "test_track_enhancing_has_one_waited_roller_step_before_registration"),
        ("feed position", "test_feed_distance_is_added_to_the_farthest_cut_and_verified"),
    )
    for allowed in (True, False)
)


CASES += tuple(
    (verify, "expectations_met", _force_verification_row("group blade settings", allowed),
     f"group blade settings always {'allow' if allowed else 'refuse'}",
     ["tests.test_actions.TestGroupedSend"])
    for allowed in (True, False)
)


CASES += tuple(
    (graphtec.CutSettings, "pass_stage_problem", stub, description,
     ["tests.test_guards.TestPassStageGuard",
      "tests.test_actions.TestStagedPasses.test_light_passes_must_leave_a_full_pass",
      "tests.test_actions.TestStagedPasses.test_light_passes_below_the_total_are_allowed"])
    for stub, description in ((lambda s: None, "every pass stage count accepted"),
                              (lambda s: "refused", "every pass stage count refused"))
)

CASES += tuple(
    (design_tools, "drop_refusal", stub, description, ["tests.test_guards.TestDroppedProjectGuard"])
    for stub, description in ((lambda *a: "", "every dropped project mix accepted"),
                              (lambda *a: "Drop a project on its own.", "every drop refused"))
)

CASES += tuple(
    (pixscan, "check_fit", stub, description,
     ["tests.test_pixscan.TestFitGuard",
      "tests.test_pixscan.TestStraightening.test_markers_no_perspective_explains_are_refused",
      "tests.test_pixscan.TestStraightening.test_each_mat_is_recognized_and_straightened_to_true_size"])
    for stub, description in ((lambda *a: None, "every PixScan fit accepted"),
                              (lambda *a: "refused", "every PixScan fit refused"))
)

def _refuse_testcut(*args):
    raise ValueError("refused")


def _ignore_corner_obstacles(source, occupied, find=corner_test._find_spot):
    return find(source, ())


def _ignore_bundle_page_count(*args, expected_pages=None, measure=sheet.measure, **kwargs):
    return measure(*args, **kwargs)


def _reject_bundle_page_count(*args, **kwargs):
    raise sheet.SheetError("The PDF page count does not match the bundle.")


CASES += (
    (sheet, "measure", _ignore_bundle_page_count, "every bundle PDF page count accepted",
     ["tests.test_print_bundle.BundleRules.test_pdf_page_count_must_match_the_full_bundle_mapping"]),
    (sheet, "measure", _reject_bundle_page_count, "every bundle PDF page count refused",
     ["tests.test_print_bundle.BundleRules.test_pdf_page_count_must_match_the_full_bundle_mapping"]),
    (job, "cutting_mat_errors", lambda *a: [], "every explicit cutting mat accepted",
     ["tests.test_send.TestMediaHandling.test_compatible_portrait_mat_allows_matching_sheet_and_refuses_wrong_size"]),
    (job, "cutting_mat_errors", lambda *a: ["wrong mat"], "every explicit cutting mat refused",
     ["tests.test_send.TestMediaHandling.test_compatible_portrait_mat_allows_matching_sheet_and_refuses_wrong_size"]),
    (testcut, "_check_geometry", lambda *a: None, "every test cut path accepted",
     ["tests.test_testcut.TestStudioPattern"]),
    (testcut, "_check_geometry", _refuse_testcut, "every test cut path refused",
     ["tests.test_testcut.TestStudioPattern"]),
    (corner_test, "_find_spot", _ignore_corner_obstacles, "corner placement ignores obstacles",
     ["tests.test_corner_cut.TestCornerTest"]),
    (corner_test, "_find_spot", _refuse_testcut, "every corner placement is refused",
     ["tests.test_corner_cut.TestCornerTest"]),
    (starting_guide.Guide, "refusal", lambda *a: "", "every guide repeat accepted",
     ["tests.test_starting_guide.TestStartingGuide"]),
    (starting_guide.Guide, "refusal", lambda *a: "blocked", "every guide repeat refused",
     ["tests.test_starting_guide.TestStartingGuide"]),
    (starting_guide.Guide, "can_cut", property(lambda *_: True), "guided repeats always allowed",
     ["tests.test_starting_guide.TestStartingGuide"]),
    (starting_guide.Guide, "can_cut", property(lambda *_: False), "guided repeats always refused",
     ["tests.test_starting_guide.TestStartingGuide"]),
    (starting_guide, "has_cutter_endpoint", lambda *_: True, "every material test cutter accepted",
     ["tests.test_starting_guide.TestStartingGuide.test_sending_requires_a_selected_cutter_endpoint"]),
    (starting_guide, "has_cutter_endpoint", lambda *_: False, "every material test cutter refused",
     ["tests.test_starting_guide.TestStartingGuide.test_sending_requires_a_selected_cutter_endpoint"]),
    (sheet.RegistrationDecision, "evaluate", classmethod(lambda *_: (True, "")), "registration decision always allows",
     ["tests.test_qt_frontend.TestQtFrontend.test_standalone_pdf_registration_check_gates_hardware_actions_in_qt",
      "tests.test_gui.TestDesignWorkspace.test_standalone_pdf_registration_check_gates_hardware_actions_in_gtk"]),
    (sheet.RegistrationDecision, "evaluate", classmethod(lambda *_: (False, "blocked")), "registration decision always refuses",
     ["tests.test_qt_frontend.TestQtFrontend.test_standalone_pdf_registration_check_gates_hardware_actions_in_qt",
      "tests.test_gui.TestDesignWorkspace.test_standalone_pdf_registration_check_gates_hardware_actions_in_gtk"]),
    (tooling, "depth_correction", lambda *a, **k: (None, ""), "every detected tool keeps automatic depth",
     ["tests.test_tooling.TestDepthCorrection"]),
    (tooling, "depth_correction", lambda *a, **k: (tooling.MANUAL_DEPTH, "manual"),
     "every detected tool forces manual depth",
     ["tests.test_tooling.TestDepthCorrection"]),
    (editor_model.TextSpec, "styled", property(lambda _spec: False),
     "styled text saved and opened as an older project version",
     ["tests.test_text_style.TestTextProjectVersion"]),
    (editor_model.TextSpec, "styled", property(lambda _spec: True),
     "plain text forced to project version 6",
     ["tests.test_text_style.TestTextProjectVersion"]),
    (starting_guide.Guide, "is_repeat", lambda *_: True, "every test pass cut without asking",
     ["tests.test_starting_guide.TestPassLog.test_only_an_identical_pass_skips_the_confirmation"]),
    (starting_guide.Guide, "is_repeat", lambda *_: False, "every repeat asks again",
     ["tests.test_starting_guide.TestPassLog.test_only_an_identical_pass_skips_the_confirmation"]),
    (starting_guide, "pass_runs", lambda log: ((log[0], len(log)),) if log else (),
     "every tested spot read as one setting", ["tests.test_starting_guide.TestPassLog"]),
    (starting_guide, "pass_runs", lambda log: tuple((entry, 1) for entry in log),
     "every tested spot read as mixed settings", ["tests.test_starting_guide.TestPassLog"]),
    (config, "_moved_forward", lambda new, old: new, "old settings never moved forward",
     ["tests.test_config.TestOldFoldersMoveForward"]),
    (config, "_moved_forward", lambda new, old: old, "settings always left in the old folder",
     ["tests.test_config.TestOldFoldersMoveForward"]),
    (editor_model, "has_locked", lambda *_: False, "locked object guard always allows edits",
     ["tests.test_guards.TestLockedObjectGuard"]),
    (editor_model, "has_locked", lambda *_: True, "locked object guard always blocks edits",
     ["tests.test_guards.TestLockedObjectGuard"]),
    (editor_model, "layer_refusal", lambda *_: None, "layer drop guard always allows",
     ["tests.test_guards.TestLayerDropGuard"]),
    (editor_model, "layer_refusal", lambda _project, name: f"{name} is locked.", "layer drop guard always refuses",
     ["tests.test_guards.TestLayerDropGuard"]),
    (importer, "_UNSAFE_XML_DTD", type("_Never", (), {"search": staticmethod(lambda _s: None)})(),
     "SVG XML DTD guard never rejects",
     ["tests.test_guards.TestPhase2SecurityAndStabilityGuards.test_svg_entity_declarations_and_exponential_use_clones_are_refused"]),
    (importer, "_UNSAFE_XML_DTD", type("_Always", (), {"search": staticmethod(lambda _s: True)})(),
     "SVG XML DTD guard rejects every SVG",
     ["tests.test_guards.TestPhase2SecurityAndStabilityGuards.test_svg_entity_declarations_and_exponential_use_clones_are_refused"]),
    (materials.Material, "autoblade_depth", property(lambda self: None if self.depth_mm is None else max(0, min(10, round(self.depth_mm * 10)))),
     "pen material emits AutoBlade depth",
     ["tests.test_guards.TestPhase1SafetyGuards.test_sketch_pen_emits_no_autoblade_tap_and_pen_depth_is_cleared"]),
    (materials.Material, "autoblade_depth", property(lambda self: None),
     "blade material never emits AutoBlade depth",
     ["tests.test_templates.TestPresets.test_the_vendor_presets_match_the_vendor_file"]),
    (twomf, "_installed_copy", lambda preset, name, *_: __import__("dataclasses").replace(preset, name=name),
     "package material keeps the origin it claims",
     ["tests.test_guards.TestPackageMaterialProvenance", "tests.test_guards.TestPresetFileImport"]),
    (twomf, "_installed_copy", lambda preset, name, *_: (_ for _ in ()).throw(twomf.TwoMFError("refused")),
     "package material is always refused",
     ["tests.test_guards.TestPackageMaterialProvenance"]),
    (studio3_export, "shape_problem", lambda *_: None, ".studio3 export never refuses an object",
     ["tests.test_guards.TestStudio3ExportRefusals"]),
    (studio3_export, "shape_problem", lambda *_: "refused", ".studio3 export refuses every object",
     ["tests.test_guards.TestStudio3ExportRefusals"]),
    (studio3_export, "mat_name", lambda _p: "12x12", ".studio3 export takes any mat",
     ["tests.test_guards.TestStudio3ExportRefusals"]),
    (studio3_export, "mat_name", lambda _p: (_ for _ in ()).throw(studio3_export.ExportError("no mat")),
     ".studio3 export refuses every mat", ["tests.test_guards.TestStudio3ExportRefusals"]),
    (twomf, "_in_range", lambda *_: True, ".2mf takes any material value",
     ["tests.test_guards.TestPackageMaterialRanges"]),
    (twomf, "_in_range", lambda *_: False, ".2mf refuses every material value",
     ["tests.test_guards.TestPackageMaterialRanges"]),
    (ble, "_is_not_supported_error", lambda _exc: False,
     "BLE not-supported fallback never triggers",
     ["tests.test_ble.TestBle"]),
    (ble, "_is_not_supported_error", lambda _exc: True,
     "BLE treats every error as not-supported",
     ["tests.test_ble.TestBle"]),
    (transport, "_parse_usbprint_vid_pid", lambda _path: None,
     "Windows usbprint parser never matches any cutter",
     ["tests.test_transport.TestWinUsbPrintTransport"]),
    (transport, "_parse_usbprint_vid_pid", lambda _path: (0x0B4D, 0x112F),
     "Windows usbprint parser matches every path as Cameo 3",
     ["tests.test_transport.TestWinUsbPrintTransport"]),
)

CASES += (
    (matrix_copy, "registration_errors", lambda _layout: [], "copies of a job that scans marks are cut",
     ["tests.test_guards.TestMatrixCopyRegistration"]),
    (matrix_copy, "registration_errors", lambda _layout: ["refused"], "every registered job refused as a copy",
     ["tests.test_guards.TestMatrixCopyRegistration"]),
    (emboss, "registration_errors", lambda _drawing: [], "a mirrored design cut to marks printed the other way round",
     ["tests.test_guards.TestEmbossGuards"]),
    (emboss, "registration_errors", lambda _drawing: ["refused"], "every registered design refused as mirrored",
     ["tests.test_guards.TestEmbossGuards"]),
    (insets, "MAX_RINGS", 1, "every emboss fill has too many lines", ["tests.test_guards.TestEmbossGuards"]),
    (nest_job, "registration_errors", lambda _layout: [], "a nested job that scans marks is cut",
     ["tests.test_guards.TestNestJobRegistration"]),
    (nest_job, "registration_errors", lambda _layout: ["refused"], "every registered job refused as nested",
     ["tests.test_guards.TestNestJobRegistration"]),
    (editor_model, "unsaveable", lambda *a: "", "every project written, whether it opens again or not",
     ["tests.test_guards.TestUnopenableProjectGuard"]),
    (editor_model, "unsaveable", lambda *a: "refused", "every project refused",
     ["tests.test_guards.TestUnopenableProjectGuard"]),
    (sketch, "_work", lambda *a: 0, "a sketch fill of any density is worked out",
     ["tests.test_guards.TestSketchFillDensity"]),
    (sketch, "_work", lambda *a: math.inf, "every sketch fill is refused",
     ["tests.test_guards.TestSketchFillDensity"]),
    (sketch, "MAX_LINES", math.inf, "a sketch fill of any number of dashes is worked out",
     ["tests.test_guards.TestSketchFillDensity"]),
    (sketch, "MAX_WAVE_POINTS", math.inf, "waves of any density are worked out",
     ["tests.test_guards.TestSketchFillDensity"]),
    (sketch, "MAX_WAVE_POINTS", 0, "every fill of waves is refused", ["tests.test_guards.TestSketchFillDensity"]),
    (insets, "MAX_RINGS", math.inf, "any number of concentric lines is worked out",
     ["tests.test_guards.TestSketchFillDensity"]),
    (sketch_edge, "problem", lambda *a: "", "an edge's dots may overlap",
     ["tests.test_guards.TestSketchEdgeDensity"]),
    (sketch_edge, "problem", lambda *a: sketch_edge.OVERLAP, "edge dots of any size are refused",
     ["tests.test_guards.TestSketchEdgeDensity"]),
    (sketch_edge, "MAX_DOTS", 0, "every dotted edge is refused", ["tests.test_guards.TestSketchEdgeDensity"]),
    (sketch_edge, "MAX_POINTS", 0, "every hand-drawn edge is refused", ["tests.test_guards.TestSketchEdgeDensity"]),
    (stipple, "estimate", lambda *a: math.inf, "every stipple fill has too many dots",
     ["tests.test_guards.TestStippleDensity"]),
    (stipple, "MAX_DOTS", math.inf, "a stipple fill of any density is worked out",
     ["tests.test_guards.TestStippleDensity"]),
    (stipple, "problem", lambda *a: "", "stipple dots may overlap", ["tests.test_guards.TestStippleDensity"]),
    (stipple, "problem", lambda *a: stipple.OVERLAP, "stipple dots of any size are refused",
     ["tests.test_guards.TestStippleDensity"]),
    (stencilcraft, "_not_written", lambda *a: [], "nothing ever named as left out of a StencilCraft save",
     ["tests.test_guards.TestStencilCraftSaveNotes"]),
    (stencilcraft, "_not_written", lambda *a: ["Something is not written."],
     "every StencilCraft save names something left out", ["tests.test_guards.TestStencilCraftSaveNotes"]),
    (stencilcraft, "_hidden_count", lambda *a: 0, "hidden contours never counted",
     ["tests.test_guards.TestHiddenContoursAreCounted"]),
    (stencilcraft, "_hidden_count", lambda *a: 1, "every shape counted as hiding a contour",
     ["tests.test_guards.TestHiddenContoursAreCounted"]),
)

try:
    from cutline import gui
except ImportError:
    gui = None
if gui is not None:
    CASES += (
        (gui, 'cut_refusal', lambda *a: '', 'GUI confirmation always allows',
         ['tests.test_gui.TestCutConfirmationGuard']),
        (gui, 'cut_refusal', lambda *a: 'blocked', 'GUI confirmation always refuses',
         ['tests.test_gui.TestCutConfirmationGuard']),
        (gui, 'sheet_request_current', lambda *a: True, 'PDF result guard always accepts',
         ['tests.test_gui.TestSheetRequestGuard']),
        (gui, 'sheet_request_current', lambda *a: False, 'PDF result guard always rejects',
         ['tests.test_gui.TestSheetRequestGuard']),
        (gui.Window, 'lock_job_controls', lambda self, locked: None,
         'a running job never locks its settings',
         ['tests.test_gui.TestDesignWorkspace.test_a_send_locks_the_settings_and_every_ending_unlocks_them']),
        (gui.Window, 'lock_job_controls', lambda self, locked: _lock_everything(self),
         'the settings stay locked after a job ends',
         ['tests.test_gui.TestDesignWorkspace.test_a_send_locks_the_settings_and_every_ending_unlocks_them']),
    )

try:
    from cutline import qt_gui
except ImportError:
    qt_gui = None
if qt_gui is not None:
    CASES += (
        (qt_gui.Window, 'lock_bundle_controls', lambda self, locked: None,
         'a matched bundle never locks its layout',
         ['tests.test_qt_frontend.TestQtFrontend.test_a_matched_bundle_keeps_its_layout_locked_across_a_rebuild']),
        (qt_gui.Window, 'lock_bundle_controls', lambda self, locked: _lock_bundle_always(self),
         'the bundle layout stays locked after the bundle is cleared',
         ['tests.test_qt_frontend.TestQtFrontend.test_a_matched_bundle_keeps_its_layout_locked_across_a_rebuild']),
    )


def _lock_everything(window):
    """Hardwire the GTK job lock on, whatever the job state is."""
    window._job_locked = True
    for widget in window.job_controls():
        widget.set_sensitive(False)


def _lock_bundle_always(window):
    """Hardwire the Qt bundle lock on, whatever the bundle state is."""
    window.bundle_locked = True
    window.update_enabled_fields()


class TestGuardsDiscriminate(unittest.TestCase):

    def test_each_hardwired_guard_is_noticed(self):
        clean = {}
        for module, attr, stub, description, classes in CASES:
            with self.subTest(guard=description):
                # Unhardwired first: a test that fails or errors on its own would count as a catch below.
                if tuple(classes) not in clean:
                    clean[tuple(classes)] = _run(classes)
                base = clean[tuple(classes)]
                self.assertFalse(base.failures or base.errors,
                                 f"{description}: its tests fail without the stub, so a failure under it proves nothing")
                real = getattr(module, attr)
                setattr(module, attr, stub)
                try:
                    result = _run(classes, failfast=True)
                finally:
                    setattr(module, attr, real)
                broken = len(result.failures) + len(result.errors)
                if result.testsRun and len(result.skipped) == result.testsRun:
                    # Its tests need a toolkit this machine lacks; they say why.
                    self.skipTest(f"{description}: every test that checks it was skipped here")
                self.assertGreater(
                    result.testsRun, 0,
                    f"no tests ran for {description}; the class path is "
                    f"probably wrong, which would make this vacuous")
                self.assertGreater(
                    broken, 0,
                    f"{description} - and every test still passed, so that "
                    f"guard's tests do not discriminate")

    def test_empty_design_handoff_discriminates(self):
        classes = ["tests.test_guards.TestEmptyDesignHandoff"]
        for verdict in (("empty", None), ("invalid", "No cut paths in this design.")):
            with self.subTest(verdict=verdict), mock.patch.object(editor_model, "send_handoff", return_value=verdict):
                result = _run(classes)
                self.assertGreater(len(result.failures), 0)

    def test_the_guards_are_restored_afterwards(self):
        # A discrimination run that leaked a stub would quietly disable a
        # guard for every test after it.
        self.assertFalse(
            getattr(regmarks.collisions, "__name__", "") == "<lambda>")
        self.assertEqual(regmarks.collisions.__name__, "collisions")

    def test_an_unguarded_case_would_be_reported(self):
        # Prove this file can fail: a guard nothing asserts on.
        real = regmarks.clamp
        regmarks.clamp = lambda i, l, t: (i, l, t)
        try:
            result = _run(["tests.test_guards.TestOpenTransportFires"])
        finally:
            regmarks.clamp = real
        # Port tests know nothing about clamp, so they stay green - which is
        # exactly the shape of "tested only one way" this file exists to
        # catch, and why each case above must name the right class.
        self.assertEqual(len(result.failures) + len(result.errors), 0)


if __name__ == "__main__":
    unittest.main()
