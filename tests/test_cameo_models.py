"""Cross-model verification for every Silhouette Cameo and Portrait cutter."""

from __future__ import annotations

from pathlib import Path
import unittest
from unittest import mock

from cutline import bluetooth, cutters, graphtec, importer, job, transport, verify

ROOT = Path(__file__).resolve().parent.parent


def _square_import(width_mm: float, height_mm: float) -> importer.Imported:
    path = importer.CutPath(
        ((40.0, 40.0), (100.0, 40.0), (100.0, 100.0), (40.0, 100.0), (40.0, 40.0)),
        closed=True,
    )
    return importer.Imported(
        paths=(path,),
        width_mm=width_mm,
        height_mm=height_mm,
        source="synthetic-model-test.svg",
        scale_note="explicit mm",
        page_size_mm=(width_mm, height_mm),
    )


class TestAllCutterModels(unittest.TestCase):
    def test_every_known_model_builds_and_passes_verifier_and_liveness(self):
        """PASSES ON BASE: a sweep over every model in graphtec.DEVICES; each already built and
        verified before this merge. It guards upstream's reworked model and mat tables (4033ab0)."""
        for device in graphtec.DEVICES:
            narrow = device.width_mm < 210.0
            portrait = device.width_mm < 279.0
            imported = _square_import(180.0, 250.0) if narrow else None
            base_kwargs = (
                {"imported": imported, "use_document_page": True}
                if narrow
                else {"sheet": "Letter", "portrait": portrait}
            )

            cases = [
                ("registered", {"registration": True, "depth": 3 if device.autoblade else None}),
                ("unregistered", {"registration": False, "depth": None}),
                ("pen", {"registration": True, "blade_options": {"blade_diameter_mm": 0.0}, "depth": None}),
                ("return_start", {"registration": True, "end_position": "start", "depth": None}),
            ]
            if device.two_tools:
                cases.append(("holder2", {"registration": True, "blade_options": {"holder": 2}, "depth": None}))
            if device.quad_regmarks:
                cases.append(("quad", {"registration": True, "pattern": "four", "depth": None}))

            for label, opts in cases:
                with self.subTest(device=device.name, case=label):
                    built = job.build(
                        cutter=device.name,
                        force=min(20, device.max_pressure),
                        speed=min(5, device.max_speed),
                        depth=opts.get("depth"),
                        registration=opts["registration"],
                        pattern=opts.get("pattern", "three"),
                        end_position=opts.get("end_position", "below"),
                        blade_options=opts.get("blade_options"),
                        **base_kwargs,
                    )
                    self.assertFalse(built.blocked, f"{device.name} [{label}] blocked: {built.rows} / {built.liveness_failures}")
                    self.assertEqual(built.liveness_failures, [])
                    self.assertTrue(all(row.ok for row in built.rows))

    def test_automatic_mat_selection_across_all_cameo_and_portrait_models(self):
        cases = (
            ("Silhouette Portrait", 180.0, 250.0, None),
            ("Silhouette Portrait 2", 180.0, 250.0, None),
            ("Silhouette Portrait 3", 180.0, 250.0, ("TG3", "Z6096,4064")),
            ("Silhouette Portrait 4", 215.9, 279.4, ("TG11", "Z6096,4318")),
            ("Silhouette Cameo", 279.4, 215.9, None),
            ("Silhouette Cameo 2", 279.4, 215.9, None),
            ("Silhouette Cameo 3", 279.4, 215.9, ("TG1", "Z6096,6096")),
            ("Silhouette Cameo 3", 279.4, 431.8, ("TG2", "Z12192,6096")),
            ("Silhouette Cameo 4", 279.4, 215.9, ("TG1", "Z6096,6096")),
            ("Silhouette Cameo 4 Plus", 279.4, 215.9, ("TG1", "Z6096,6096")),
            ("Silhouette Cameo 4 Plus", 279.4, 431.8, ("TG2", "Z12192,6096")),
            ("Silhouette Cameo 4 Plus", 350.0, 350.0, ("TG8", "Z7620,7620")),
            ("Silhouette Cameo 5", 279.4, 215.9, ("TG1", "Z6096,6096")),
            ("Silhouette Cameo 5 Plus", 350.0, 350.0, ("TG8", "Z7620,7620")),
            ("Silhouette Cameo 5 Alpha", 279.4, 215.9, ("TG1", "Z6096,6096")),
            ("Silhouette Cameo 5 Alpha Plus", 350.0, 350.0, ("TG8", "Z7620,7620")),
            ("Silhouette Cameo 4 Pro", 420.0, 297.0, ("TG9", "Z12192,12192")),
            ("Silhouette Cameo Pro MK-II", 420.0, 297.0, ("TG9", "Z12192,12192")),
        )
        for name, width_mm, height_mm, expected in cases:
            with self.subTest(name=name, width_mm=width_mm, height_mm=height_mm):
                device = graphtec.device_by_name(name)
                cmds = graphtec.registration_mat_commands(device, width_mm, height_mm)
                if expected is None:
                    self.assertEqual(cmds, ())
                else:
                    self.assertEqual(cmds[0], expected[0])
                    self.assertEqual(cmds[1:4], ("FN0", "TB50,0", r"\0,0"))
                    self.assertEqual(cmds[4], expected[1])

    def test_cameo3_wire_sequence_pen_mode_and_diagnostics(self):
        built = job.build(
            sheet="Letter",
            portrait=False,
            cutter="Silhouette Cameo 3",
            force=18,
            speed=6,
            depth=4,
            blade_options={"track_enhancing": False},
        )
        self.assertFalse(built.blocked)
        decoded = verify.decode(built.stream)
        self.assertEqual(
            decoded.commands[:16],
            [
                "TG1", "FN0", "TB50,0", r"\0,0", "Z6096,6096",
                "J1", "!6,1", "FX18,1", "FE1,1", "FF0,0,1", "FF0,0,1",
                "FC0,1,1", "FC18,1,1", "TF4,1",
                "TB50,0", "TB99",
            ],
        )
        self.assertEqual(decoded.scan_command, "TB123")

        # Pen mode on Cameo 3 emits FC0,1,1 once (matching inkscape-silhouette).
        pen_built = job.build(
            sheet="Letter",
            portrait=False,
            cutter="Silhouette Cameo 3",
            force=10,
            speed=5,
            depth=None,
            blade_options={"blade_diameter_mm": 0.0, "track_enhancing": False},
        )
        self.assertFalse(pen_built.blocked)
        pen_cmds = verify.decode(pen_built.stream).commands
        self.assertEqual([c for c in pen_cmds if c.startswith("FC")], ["FC0,1,1"])

        # Diagnostics on Cameo 3 query FG, TB71, FA, and TC (matching cameo3 capture).
        link = transport.Transport()
        link.device = graphtec.device_by_name("Silhouette Cameo 3")
        link.can_read = True
        written = []
        link.write = mock.Mock(side_effect=lambda data: written.append(data) or len(data))
        link.read = mock.Mock(side_effect=[
            b"CAMEO 3 V1.60    \x03",
            b"    0,    0\x03",
            b"    0,    0\x03",
            b"    0,    0\x03",
        ])
        diag = link.diagnostics()
        self.assertEqual(written, [b"FG\x03", b"TB71\x03", b"FA\x03", b"TC\x03"])
        self.assertEqual(diag[0], ("Firmware", "CAMEO 3 V1.60"))
        self.assertEqual([k for k, _ in diag], ["Firmware", "TB71", "FA", "TC"])

    def test_model_specs_and_legacy_dialects_match_reference(self):
        for name in ("Silhouette Portrait 3", "Silhouette Portrait 4", "Silhouette Cameo Pro MK-II"):
            self.assertEqual(graphtec.device_by_name(name).length_mm, 18290.0)

        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        self.assertTrue(cameo3.cameo3_on)
        self.assertTrue(cameo3.two_tools)
        self.assertTrue(cameo3.autoblade)
        self.assertEqual(cameo3.max_speed, 10)
        self.assertFalse(cameo3.detects_tools)

        # Portrait 2 sends J1 immediately before TF for AutoBlade depth.
        p2 = job.build(
            imported=_square_import(180.0, 250.0),
            use_document_page=True,
            cutter="Silhouette Portrait 2",
            force=15,
            speed=5,
            depth=3,
            registration=False,
            blade_options={"track_enhancing": False},
        )
        self.assertFalse(p2.blocked)
        p2_cmds = verify.decode(p2.stream).commands
        tf_idx = p2_cmds.index("TF3,1")
        self.assertEqual(p2_cmds[tf_idx - 1], "J1")

        # Legacy Cameo 2 returns to start with H.
        c2 = job.build(
            sheet="Letter",
            portrait=False,
            cutter="Silhouette Cameo 2",
            force=15,
            speed=5,
            end_position="start",
            blade_options={"track_enhancing": False},
        )
        self.assertFalse(c2.blocked)
        self.assertEqual(verify.decode(c2.stream).commands[-1], "H")

        # Cameo 5 Alpha supports force 40 and TB124 quad registration.
        c5a = job.build(
            sheet="Letter",
            portrait=False,
            cutter="Silhouette Cameo 5 Alpha",
            force=40,
            speed=10,
            pattern="four",
        )
        self.assertFalse(c5a.blocked)
        c5a_decoded = verify.decode(c5a.stream)
        self.assertEqual(c5a_decoded.force, 40)
        self.assertEqual(c5a_decoded.scan_command, "TB124")

    def test_udev_rules_include_every_known_usb_id(self):
        script = (ROOT / "packaging/install-cutline.sh").read_text(encoding="utf-8")
        for device in graphtec.DEVICES:
            self.assertIn(f"{device.vendor_id:04x}", script)
            self.assertIn(f"{device.product_id:04x}", script)
        # Silhouette SD 2 (0b4d:111d) matches inkscape-silhouette udev rules.
        self.assertIn("111d", script)

    def test_untested_models_degrade_cleanly_on_status_tools_diagnostics_and_discovery(self):
        # Tool detection failure during Check Status must not break status reporting,
        # while tool_codes() itself stays strict for AutoBlade checks before cutting.
        for name in ("Silhouette Portrait 3", "Silhouette Portrait 4", "Silhouette Cameo 5 Alpha"):
            with self.subTest(model=name):
                link = transport.Transport()
                link.device = graphtec.device_by_name(name)
                link.can_read = True
                link.write = mock.Mock(side_effect=len)
                link.read = mock.Mock(side_effect=[b"0\x03", transport.TransportError("timeout")])
                text, codes = link.status_and_tools()
                self.assertEqual(text, "ready · tool detection unavailable")
                self.assertIsNone(codes)

                link.read = mock.Mock(side_effect=transport.TransportError("timeout"))
                with self.assertRaises(transport.TransportError):
                    link.tool_codes()

        # Optional calibration diagnostics (TB71/FA/TC) must not crash when unanswered.
        link = transport.Transport()
        link.device = graphtec.device_by_name("Silhouette Cameo 3")
        link.can_read = True
        link.write = mock.Mock(side_effect=len)
        link.read = mock.Mock(side_effect=[
            b"CAMEO 3 V1.60    \x03",
            transport.TransportError("timeout"),
            b"    0,    0\x03",
            transport.TransportError("timeout"),
        ])
        self.assertEqual(
            link.diagnostics(),
            [("Firmware", "CAMEO 3 V1.60"), ("TB71", "unavailable"), ("FA", "0,    0"), ("TC", "unavailable")],
        )

        # Bluetooth advertised names with underscores, Greek alpha, or MK2 aliases resolve cleanly.
        for raw, expected in (
            ("Cameo3_12AB", "Silhouette Cameo 3"),
            ("Portrait4_ABCD", "Silhouette Portrait 4"),
            ("Cameo Pro MK2", "Silhouette Cameo Pro MK-II"),
            ("Cameo 5 α", "Silhouette Cameo 5 Alpha"),
            ("Cameo 5 Alpha Plus-99FF", "Silhouette Cameo 5 Alpha Plus"),
        ):
            with self.subTest(advertised=raw):
                self.assertEqual(bluetooth.advertised_model(raw).name, expected)

        # Unknown / legacy USB models and string usbprint paths never crash discovery helpers.
        usbprint_path = r"\\?\usb#vid_0b4d&pid_112f#serial#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}"
        cameo3 = graphtec.device_by_name("Silhouette Cameo 3")
        with mock.patch.object(
            transport, "usb_endpoints",
            side_effect=lambda include_unknown=False: (
                [((0x0B4D, 0x112C), "bulk endpoints only", (1, 9)),
                 ((0x0B4D, 0x1199), "bulk endpoints only", (1, 10))]
                if include_unknown else []
            ),
        ):
            choices = cutters.usb_choices()
            self.assertEqual(choices[(1, 9)], "Silhouette Curio · USB 1:9")
            self.assertEqual(choices[(1, 10)], "Unknown cutter 0b4d:1199 · USB 1:10")
            self.assertIsNone(cutters.detected_choice(choices, None))

        with mock.patch.object(
            transport, "usb_endpoints",
            return_value=[(cameo3, "USB Printing Support", usbprint_path)],
        ):
            self.assertEqual(cutters.auto_model(usbprint_path, "Silhouette Cameo 3 · USB"), cameo3)
            self.assertEqual(cutters.detected_choice({usbprint_path: "Silhouette Cameo 3 · USB"}, None), usbprint_path)
