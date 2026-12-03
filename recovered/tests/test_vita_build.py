"""Tests for scripts/vita/build.py's options and the pack's vita section. Nothing is built, staged or run.

    python -I -m unittest discover -s recovered/tests -v

- --run takes no stages, no build options and no --no-stage; --frames, --env, --input, --clear-saves and --keep-cache
  are for --run only. Both are refused before Radical is looked for.
- --arch and --game are the wrapper's: any spelling of them after -- is refused, so the stage step and the build step
  always get the same game and the build is always armv7.
- The pack's vita section names the title ID, title and data folder that stage_data.py stages to and the VPK reads.
- The texture pack is built with --reuse and --radical set to the checkout the wrapper took (review finding 4).
"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))

_spec = importlib.util.spec_from_file_location("t2d_vita_build", REPO / "scripts" / "vita" / "build.py")
vita_build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vita_build)


class Options(unittest.TestCase):
    def refused(self, argv, text):
        with mock.patch.object(vita_build, "build") as b, mock.patch.object(vita_build, "run") as r:
            with self.assertRaises(SystemExit) as e:
                vita_build.main(argv)
            b.assert_not_called()
            r.assert_not_called()
        self.assertIn(text, str(e.exception.code))

    def test_run_takes_no_build_options(self):
        self.refused(["--run", "vpk"], "--run takes no stages")
        self.refused(["--run", "--no-stage"], "--run takes no stages")
        self.refused(["--run", "--no-livearea"], "--run takes no stages")
        self.refused(["--run", "--no-trophies"], "--run takes no stages")
        self.refused(["--run", "--", "--vita-jobs", "4"], "--run takes no stages")

    def test_run_options_need_run(self):
        self.refused(["--frames", "10"], "are for --run")
        self.refused(["--env", "RADICAL_FIXED_DT=1"], "are for --run")
        self.refused(["--keep-cache"], "are for --run")
        self.refused(["--input", "x.txt"], "are for --run")
        self.refused(["--clear-saves"], "are for --run")

    def test_owned_options_not_forwarded(self):
        for rest in (["--arch", "x64"], ["--arch=x64"], ["--ar", "x64"], ["--game", "C:/other"], ["--game=C:/other"],
                     ["--gam", "x"], ["--vita-jobs", "4", "--arch", "x86"]):
            with self.subTest(rest=rest):
                self.refused(["vpk", "--", *rest], "are this wrapper's")
        # Options that only start with the same letters are passed on.
        with mock.patch.object(vita_build, "build") as b:
            vita_build.main(["--", "--vita-jobs", "4", "--gate-only"])
        self.assertEqual(b.call_args[0][1], ["--vita-jobs", "4", "--gate-only"])

    def test_passes_stages_and_rest(self):
        with mock.patch.object(vita_build, "build") as b:
            vita_build.main(["--no-stage", "link", "vpk", "--", "--vita-jobs", "4"])
        a, rest = b.call_args[0]
        self.assertEqual((a.stages, a.no_stage, rest), (["link", "vpk"], True, ["--vita-jobs", "4"]))

    def test_backend_dn2cpp_option_and_vpk_path(self):
        self.refused(["vpk", "--", "--backend", "dn2cpp"], "are this wrapper's")
        with mock.patch.object(vita_build, "build") as b:
            vita_build.main(["--backend", "dn2cpp", "--no-stage", "vpk"])
        a, _rest = b.call_args[0]
        self.assertEqual(a.backend, "dn2cpp")
        self.assertTrue(str(vita_build.vpk_path("dn2cpp")).replace("\\", "/").endswith("armv7-dn2cpp/vpk/radical_vita_game.vpk"))
        self.assertEqual(vita_build.vpk_path("il2cpp"), vita_build.VPK)


class PackCommand(unittest.TestCase):
    def test_reuse_and_radical(self):
        cmd = vita_build.pack_command(Path("C:/radical-here"), ["--game", "C:/game"])
        self.assertIn("--reuse", cmd)
        self.assertEqual(cmd[cmd.index("--radical") + 1], str(Path("C:/radical-here")))
        self.assertEqual(cmd[cmd.index("--out") + 1], str(vita_build.TEXTURE_PACK.parent))
        self.assertEqual(cmd[-2:], ["--game", "C:/game"])

    def test_build_always_asks_the_packer(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return type("R", (), {"returncode": 0})()

        a = vita_build.argparse.Namespace(game=None, stages=[], no_stage=False, no_texture_pack=False,
                                          no_livearea=False, no_trophies=False)
        with mock.patch.object(vita_build.locate, "radical", return_value=Path("C:/radical-here")) as loc, \
                mock.patch.object(vita_build, "generate_vita_assets",
                                  return_value=(vita_build.LIVEAREA_DIR, vita_build.TROPHY_TRP)) as gen, \
                mock.patch.object(vita_build.subprocess, "run", run):
            vita_build.build(a, ["--rewind-output", "C:/prev"])
        loc.assert_called_once_with(needs=("pipeline", "vita_target", "texture_pack", "web_builder"), exe=True)
        gen.assert_called_once_with(Path("C:/radical-here"), None, want_livearea=True, want_trophies=True)
        # Full build splits into pre-vpk (recover..package) -> generate -> vpk (without --rewind-output).
        build_calls = [c for c in calls if any("recovered" in str(x) and "build.py" in str(x) for x in c)]
        self.assertEqual(len(build_calls), 2)
        self.assertIn("recover", build_calls[0])
        self.assertNotIn("vpk", build_calls[0])
        self.assertIn("--rewind-output", build_calls[0])
        self.assertIn("vpk", build_calls[1])
        self.assertNotIn("--rewind-output", build_calls[1])
        self.assertIn("--vita-livearea", build_calls[1])
        self.assertEqual(build_calls[1][build_calls[1].index("--vita-livearea") + 1], str(vita_build.LIVEAREA_DIR))
        self.assertIn("--vita-trophy", build_calls[1])
        self.assertEqual(build_calls[1][build_calls[1].index("--vita-trophy") + 1],
                         f"{vita_build.TROPHY_COMM_ID}={vita_build.TROPHY_TRP}")
        packers = [c for c in calls if any("pack.py" in str(x) for x in c)]
        self.assertEqual(len(packers), 1)
        self.assertIn("--reuse", packers[0])

    def test_build_no_exe_required_without_texture_pack(self):
        for no_stage, no_texture_pack in ((True, False), (False, True), (True, True)):
            with self.subTest(no_stage=no_stage, no_texture_pack=no_texture_pack):
                a = vita_build.argparse.Namespace(game=None, stages=["vpk"], no_stage=no_stage,
                                                  no_texture_pack=no_texture_pack,
                                                  no_livearea=True, no_trophies=True)
                with mock.patch.object(vita_build.locate, "radical", return_value=Path("C:/radical-here")) as loc, \
                        mock.patch.object(vita_build.subprocess, "run", return_value=mock.Mock(returncode=0)):
                    vita_build.build(a, [])
                loc.assert_called_once_with(needs=("pipeline", "vita_target", "texture_pack"), exe=False)

    def test_build_livearea_and_trophies_flags_and_overrides(self):
        # 1. stages=["vpk"] runs generate_vita_assets directly before single vpk call.
        calls = []
        a = vita_build.argparse.Namespace(game="C:/t2d", stages=["vpk"], no_stage=True, no_texture_pack=True,
                                          no_livearea=False, no_trophies=False)
        with mock.patch.object(vita_build.locate, "radical", return_value=Path("C:/rad")), \
                mock.patch.object(vita_build, "generate_vita_assets",
                                  return_value=(vita_build.LIVEAREA_DIR, vita_build.TROPHY_TRP)) as gen, \
                mock.patch.object(vita_build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            vita_build.build(a, [])
        gen.assert_called_once_with(Path("C:/rad"), "C:/t2d", want_livearea=True, want_trophies=True)
        self.assertEqual(len(calls), 1)
        self.assertIn("--vita-livearea", calls[0])
        self.assertIn("--vita-trophy", calls[0])

        # 2. --no-livearea skips LiveArea but keeps trophies; --no-trophies skips trophies but keeps LiveArea.
        for no_la, no_trp in ((True, False), (False, True), (True, True)):
            with self.subTest(no_livearea=no_la, no_trophies=no_trp):
                calls.clear()
                a2 = vita_build.argparse.Namespace(game=None, stages=["vpk"], no_stage=True, no_texture_pack=True,
                                                   no_livearea=no_la, no_trophies=no_trp)
                ret_pair = (None if no_la else vita_build.LIVEAREA_DIR, None if no_trp else vita_build.TROPHY_TRP)
                with mock.patch.object(vita_build.locate, "radical", return_value=Path("C:/rad")), \
                        mock.patch.object(vita_build, "generate_vita_assets", return_value=ret_pair) as gen, \
                        mock.patch.object(vita_build.subprocess, "run",
                                          side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
                    vita_build.build(a2, [])
                if no_la and no_trp:
                    gen.assert_not_called()
                else:
                    gen.assert_called_once_with(Path("C:/rad"), None, want_livearea=not no_la, want_trophies=not no_trp)
                self.assertEqual("--vita-livearea" in calls[0], not no_la)
                self.assertEqual("--vita-trophy" in calls[0], not no_trp)

        # 3. User override in rest suppresses auto-generation for that artifact without clobbering user's flag.
        calls.clear()
        a3 = vita_build.argparse.Namespace(game=None, stages=["vpk"], no_stage=True, no_texture_pack=True,
                                           no_livearea=False, no_trophies=False)
        with mock.patch.object(vita_build.locate, "radical", return_value=Path("C:/rad")), \
                mock.patch.object(vita_build, "generate_vita_assets",
                                  return_value=(None, vita_build.TROPHY_TRP)) as gen, \
                mock.patch.object(vita_build.subprocess, "run",
                                  side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
            vita_build.build(a3, ["--vita-livearea", "C:/custom-la"])
        gen.assert_called_once_with(Path("C:/rad"), None, want_livearea=False, want_trophies=True)
        self.assertEqual(calls[0].count("--vita-livearea"), 1)
        self.assertEqual(calls[0][calls[0].index("--vita-livearea") + 1], "C:/custom-la")
        self.assertIn("--vita-trophy", calls[0])

    def test_build_forwards_dn2cpp_backend_and_checks_radical_support(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            rad = Path(td)
            bdir = rad / "tools" / "recovered"
            bdir.mkdir(parents=True)
            # Without --backend in Radical's build.py, --backend dn2cpp is refused clearly.
            (bdir / "build.py").write_text("ap.add_argument('--arch')\n", encoding="utf-8")
            a = vita_build.argparse.Namespace(game=None, stages=["vpk"], no_stage=True,
                                              no_texture_pack=False, backend="dn2cpp",
                                              no_livearea=True, no_trophies=True)
            with mock.patch.object(vita_build.locate, "radical", return_value=rad):
                with self.assertRaises(SystemExit) as ctx:
                    vita_build.build(a, [])
            self.assertIn("--backend dn2cpp", str(ctx.exception.code))

            # With --backend supported in Radical's build.py, build() forwards --backend dn2cpp.
            (bdir / "build.py").write_text("ap.add_argument('--arch')\nap.add_argument('--backend')\n", encoding="utf-8")
            calls = []
            with mock.patch.object(vita_build.locate, "radical", return_value=rad), \
                    mock.patch.object(vita_build.subprocess, "run",
                                      side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
                vita_build.build(a, ["--vita-jobs", "4"])
            self.assertEqual(len(calls), 1)
            cmd = calls[0]
            self.assertIn("--arch", cmd)
            self.assertEqual(cmd[cmd.index("--backend") + 1], "dn2cpp")
            self.assertEqual(cmd[-3:], ["vpk", "--vita-jobs", "4"])

            # Default il2cpp omits --backend.
            calls.clear()
            a_il2 = vita_build.argparse.Namespace(game=None, stages=["vpk"], no_stage=True,
                                                  no_texture_pack=False, backend="il2cpp",
                                                  no_livearea=True, no_trophies=True)
            with mock.patch.object(vita_build.locate, "radical", return_value=rad), \
                    mock.patch.object(vita_build.subprocess, "run",
                                      side_effect=lambda cmd, **kw: (calls.append(cmd), mock.Mock(returncode=0))[1]):
                vita_build.build(a_il2, [])
            self.assertNotIn("--backend", calls[0])


class Pack(unittest.TestCase):
    def test_vita_section(self):
        v = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))["vita"]
        self.assertRegex(v["title_id"], r"^[A-Z]{4}[0-9]{5}$")
        self.assertEqual(v["title"], "Terminator 2D: NO FATE")
        self.assertEqual(v["short_title"], "T2D NO FATE")
        self.assertEqual(v["data"], "ux0:radical-data/t2d/Data")
        self.assertEqual(v["platform"], "WindowsPlayer")

    def test_texture_pack_folder_names_the_packers_format(self):
        """The VPK names a folder for the manifest format the packer writes, so a VPK built before a newer format
        keeps its own folder (stage_data.endpoint_format)."""
        v = json.loads((REPO / "recovered" / "game-pack.json").read_text(encoding="utf-8"))["vita"]
        folder = v["texture_pack"].rsplit("/", 1)[0]
        self.assertTrue(folder.endswith("-f8"), folder)
        packer = (REPO / "tools" / "atlas-repack" / "pack.py").read_text(encoding="utf-8")
        self.assertIn("MAGIC, VERSION = b'RDTXPACK', 8", packer)


class VpkPack(unittest.TestCase):
    """build.py --run holds the texture pack the VPK names, not the one the game pack names now."""

    def vpk(self, text, meta=None):
        import zipfile
        d = REPO / "work" / "tests" / "vita-build"
        d.mkdir(parents=True, exist_ok=True)
        f = d / "test.vpk"
        with zipfile.ZipFile(f, "w") as z:
            if text is not None:
                z.writestr("radical-game.txt", text)
            if meta is not None:
                z.writestr("il2cpp_data/Metadata/global-metadata.dat", meta)
        return f

    def test_vpk_has_full_screen(self):
        spec = importlib.util.spec_from_file_location("t2d_vita_save_test", REPO / "coverage" / "vita_save_test.py")
        vst = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(vst)
        old_vpk = self.vpk("platform WindowsPlayer\n", meta=b"\x00Utils\x00initUtils\x00")
        self.assertTrue(vst.vpk_has_full_screen(old_vpk))
        new_vpk = self.vpk("platform WindowsPlayer\n", meta=b"\x00Utils\x00ApplyHostTarget\x00")
        self.assertFalse(vst.vpk_has_full_screen(new_vpk))
        android_vpk = self.vpk("platform Android\n", meta=b"\x00Utils\x00initUtils\x00")
        self.assertFalse(vst.vpk_has_full_screen(android_vpk))

    def test_reads_radical_game_txt(self):
        f = self.vpk("# config\ntitle_id TNFR00001\ntexture_pack ux0:radical-data/t2d/texture-pack/manifest.bin\n")
        self.assertEqual(vita_build.vpk_texture_pack(f), "ux0:radical-data/t2d/texture-pack/manifest.bin")
        self.assertEqual(vita_build.vpk_texture_pack(self.vpk("title_id TNFR00001\n")), "")
        with self.assertRaises(SystemExit):
            vita_build.vpk_texture_pack(self.vpk(None))

    def test_run_holds_the_vpks_pack(self):
        f = self.vpk("texture_pack ux0:radical-data/t2d/texture-pack/manifest.bin\n")
        held = []

        class Stage:
            @staticmethod
            def hold_texture_pack(pack=None, vita_path=None):
                import contextlib
                held.append(vita_path)
                return contextlib.nullcontext(None)

        with mock.patch.object(vita_build, "VPK", f), mock.patch.object(vita_build, "stage_data", lambda: Stage), \
                mock.patch.object(vita_build.locate, "radical", return_value=REPO), \
                mock.patch.object(vita_build.shutil, "which", return_value="bash"), \
                mock.patch.object(vita_build.subprocess, "run", return_value=mock.Mock(returncode=0)):
            with self.assertRaises(SystemExit):
                vita_build.main(["--run", "--frames", "1"])
        self.assertEqual(held, ["ux0:radical-data/t2d/texture-pack/manifest.bin"])


if __name__ == "__main__":
    unittest.main()
