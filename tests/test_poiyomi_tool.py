import json
import os
import re
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
POIYOMI_DIR = ROOT / "tools" / "character_pipeline" / "poiyomi"
sys.path.insert(0, str(POIYOMI_DIR))

import poiyomi_tool as pt  # noqa: E402


def strip_cs_comments_and_strings(text: str) -> str:
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\":
                    i += 2
                else:
                    i += 1
            i += 1
            out.append('""')
            continue
        if c == "'":
            i += 1
            while i < n and text[i] != "'":
                if text[i] == "\\":
                    i += 2
                else:
                    i += 1
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def make_fake_unity(directory: Path) -> Path:
    script = directory / "fake_unity.py"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys, time\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "mode = __import__('os').environ.get('FAKE_UNITY_MODE', 'pass')\n"
        "if mode == 'sleep':\n"
        "    time.sleep(30)\n"
        "    sys.exit(0)\n"
        "if mode == 'exit0_no_report':\n"
        "    sys.exit(0)\n"
        "if '-poiyomiJob' in args:\n"
        "    job = json.loads(Path(args[args.index('-poiyomiJob') + 1]).read_text())\n"
        "    rep = Path(job['report_path'])\n"
        "    payload = {'status': 'FAILED' if mode == 'bad_status' else 'PASSED'}\n"
        "elif '-poiyomiPresetJob' in args:\n"
        "    job = json.loads(Path(args[args.index('-poiyomiPresetJob') + 1]).read_text())\n"
        "    rep = Path(job['report_path'])\n"
        "    payload = {'status': 'FAILED' if mode == 'bad_status' else 'PASSED'}\n"
        "else:\n"
        "    rep = Path(args[args.index('--avatarSetupReport') + 1])\n"
        "    payload = {'overall_status': 'UNAVAILABLE' if mode == 'bad_status' else 'PASSED'}\n"
        "rep.parent.mkdir(parents=True, exist_ok=True)\n"
        "rep.write_text(json.dumps(payload))\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


class PoiyomiToolTests(unittest.TestCase):
    def make_fake_project(self, td: Path) -> tuple[Path, Path]:
        project = td / "unity_proj"
        (project / "Assets").mkdir(parents=True)
        (project / "ProjectSettings").mkdir()
        cfg_path = ROOT / "configs" / "abe_nana_154_100343_usamin_the_secret" / "approved.json"
        if not cfg_path.is_file():
            self.skipTest("Usamin approved config not present")
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        sid = pt.shared_costume_id(cfg)
        fbx_rel = f"{pt.EXPORTS_ROOT_REL}/{sid}/Models/{sid}_HQ.fbx"
        fbx = project / fbx_rel
        fbx.parent.mkdir(parents=True)
        fbx.write_bytes(b"fake-fbx-for-planning")
        return project, cfg_path

    def test_classify_shader(self):
        self.assertEqual(pt.classify_shader("Cygames/3DLive/Chara/CharaDefaultRich"), "main_toon")
        self.assertEqual(pt.classify_shader("Cygames/3DLive/Chara/CharaDefault"), "main_toon")
        self.assertEqual(pt.classify_shader("Cygames/3DLive/Chara/CharaDefaultNoOutLine"), "main_toon")
        self.assertEqual(pt.classify_shader("Cygames/3DLive/Chara/Transparent2Tex"), "cheek_overlay")
        self.assertEqual(pt.classify_shader("Cygames/3DLive/Chara/CharaMayu"), "eyebrow")
        self.assertEqual(pt.classify_shader("Cygames/3DLive/Chara/CharaMayuRich"), "eyebrow")
        self.assertEqual(pt.classify_shader("Cygames/3DLive/Chara/CharaTexColorBlend"), "special_fx")
        self.assertEqual(pt.classify_shader("Standard"), "builtin_standard")
        self.assertEqual(pt.classify_shader("Unlit/Texture"), "other_fallback")
        self.assertEqual(pt.classify_shader("Cygames/3DLive/Chara/BrandNewShader"), "unknown")
        self.assertEqual(pt.classify_shader(None), "unknown")

    def test_analyze_real_repo_configs_invariants(self):
        res = pt.analyze_configs(None, None)
        self.assertGreaterEqual(res["configs_loaded"], 100)
        self.assertEqual(res["load_errors"], [])
        existing = [c for c in res["candidates_by_tier"] if c["source_root_exists"]]
        # Every T1 candidate has only the three base categories and zero review markers.
        for c in res["candidates_by_tier"]:
            if c["pilot_tier"] == "T1_pure_base_toon":
                self.assertTrue(c["source_root_exists"])
                self.assertEqual(set(c["category_counts"]) - {"main_toon", "cheek_overlay", "eyebrow"}, set())
                self.assertEqual(c["unresolved_review_marker_count"], 0)
                self.assertEqual(c["variant_profile"], "standard")
        self.assertGreater(len(existing), 0)
        agg = {}
        for c in existing:
            for k, v in c["category_counts"].items():
                agg[k] = agg.get(k, 0) + v
        self.assertEqual(set(agg), {"main_toon", "cheek_overlay", "eyebrow", "special_fx", "builtin_standard"})
        # 95%+ of active materials sit in the three base toon/overlay/eyebrow archetypes.
        total = sum(agg.values())
        base = agg["main_toon"] + agg["cheek_overlay"] + agg["eyebrow"]
        self.assertGreater(base / total, 0.90)

    def test_analyze_existing_export_project(self):
        proj = ROOT / "projects" / "export_project"
        if not (proj / "Assets" / "CharacterExports").is_dir():
            self.skipTest("export_project not present")
        res = pt.analyze_export_project(proj)
        self.assertEqual(res["export_validation_status"], "PASSED")
        self.assertEqual(len(res["costumes"]), 5)
        for c in res["costumes"]:
            self.assertEqual(c["validation_status"], "PASSED")
            for v in c["variants"]:
                self.assertTrue(v["fbx_exists"])
                self.assertEqual(v["category_counts"].get("cheek_overlay", 0), 1)

    def test_plan_is_schema_valid_and_read_only_on_project(self):
        with tempfile.TemporaryDirectory(prefix="poiyomi_plan_") as td_s:
            td = Path(td_s)
            project, cfg_path = self.make_fake_project(td)
            before = sorted(str(p.relative_to(project)) for p in project.rglob("*"))
            out_dir = td / "jobs"
            rc = pt.main([
                "plan", "--config", str(cfg_path), "--project", str(project),
                "--out-dir", str(out_dir), "--allow-missing-fbx",
            ])
            self.assertEqual(rc, 0)
            after = sorted(str(p.relative_to(project)) for p in project.rglob("*"))
            self.assertEqual(before, after, "plan must not write into the Unity project")

            plan = pt.load_json_file(out_dir / "conversion_plan.json")
            kinds = [s["kind"] for s in plan["steps"]]
            self.assertEqual(kinds, ["humanoid", "convert", "vrchat"])
            validator = pt.import_module_from_path("sv_test", pt.STATIC_VALIDATE_PATH)
            schema = pt.load_json_file(pt.SCHEMA_PATH)
            for name in ("AvatarSetupConfig_HQ_Humanoid.json", "AvatarSetupConfig_HQ_VRChat.json"):
                cfg = pt.load_json_file(out_dir / name)
                self.assertEqual(validator.validate_schema(cfg, schema), [])
                self.assertEqual(cfg["target"]["root_resolution"], "auto_unique_child")
                self.assertFalse(cfg["target"]["create_prefab_if_missing"])
            job = pt.load_json_file(Path(plan["variants"][0]["job_path"]))
            self.assertTrue(job["material_output_dir"].startswith("Assets/VRChatMaterials/"))
            self.assertTrue(job["prefab_path"].startswith("Assets/VRChatAvatars/"))
            self.assertIn("Assets/CharacterExports/", job["fbx_path"])

    def test_out_dir_under_assets_rejected(self):
        with tempfile.TemporaryDirectory(prefix="poiyomi_assets_guard_") as td_s:
            td = Path(td_s)
            project, cfg_path = self.make_fake_project(td)
            rc = pt.main([
                "plan", "--config", str(cfg_path), "--project", str(project),
                "--out-dir", str(project / "Assets" / "Jobs"),
            ])
            self.assertEqual(rc, 1)
            self.assertFalse((project / "Assets" / "Jobs").exists())

    def test_install_safety_and_idempotence(self):
        with tempfile.TemporaryDirectory(prefix="poiyomi_install_") as td_s:
            td = Path(td_s)
            project, _ = self.make_fake_project(td)

            # Dry-run writes nothing.
            dry = pt.cmd_install(pt.build_parser().parse_args(["install", "--project", str(project), "--dry-run"]))
            self.assertTrue(dry["dry_run"])
            self.assertFalse((project / "Assets" / "PoiyomiProfile").exists())

            # Real install.
            real = pt.cmd_install(pt.build_parser().parse_args(["install", "--project", str(project)]))
            self.assertFalse(real["dry_run"])
            cs = project / "Assets/PoiyomiProfile/Editor/PoiyomiMaterialConverter.cs"
            self.assertTrue(cs.is_file())
            meta1 = Path(str(cs) + ".meta").read_text(encoding="utf-8")
            self.assertTrue((project / "Assets/UnityAvatarSetup/Editor/AvatarSetupAutomation.cs").is_file())

            second = pt.cmd_install(pt.build_parser().parse_args(["install", "--project", str(project)]))
            for item in second["poiyomi_editor_actions"]:
                self.assertEqual(item["action"], "unchanged", item)
            self.assertEqual(Path(str(cs) + ".meta").read_text(encoding="utf-8"), meta1)

            # Shared project refusal.
            (project / "Pipeline").mkdir()
            (project / "Pipeline" / "shared_project.json").write_text("{}", encoding="utf-8")
            rc = pt.main(["install", "--project", str(project)])
            self.assertEqual(rc, 1)

        # Repo projects/ mutation refusal (disposable copy required).
        self.assertEqual(pt.main(["install", "--project", str(ROOT / "projects" / "export_project")]), 1)

        # Lockfile refusal.
        with tempfile.TemporaryDirectory(prefix="poiyomi_lock_") as td_s:
            project = Path(td_s) / "p"
            (project / "Assets").mkdir(parents=True)
            (project / "ProjectSettings").mkdir()
            (project / "Temp").mkdir()
            (project / "Temp" / "UnityLockfile").write_text("", encoding="utf-8")
            self.assertEqual(pt.main(["install", "--project", str(project)]), 1)

    def test_run_unity_fake_executor_and_report_guards(self):
        with tempfile.TemporaryDirectory(prefix="poiyomi_run_") as td_s:
            td = Path(td_s)
            project, cfg_path = self.make_fake_project(td)
            out_dir = td / "jobs"
            pt.main([
                "plan", "--config", str(cfg_path), "--project", str(project),
                "--out-dir", str(out_dir), "--allow-missing-fbx",
            ])
            plan = pt.load_json_file(out_dir / "conversion_plan.json")
            fake_unity = make_fake_unity(td)

            old_mode = os.environ.get("FAKE_UNITY_MODE")
            try:
                # 1. All pass. Default runner enables -force-vulkan.
                os.environ["FAKE_UNITY_MODE"] = "pass"
                summary = pt.run_unity_steps(project, plan["steps"], str(fake_unity), 20.0, False, False)
                self.assertTrue(summary["all_passed"], summary)
                self.assertEqual(summary["steps_executed"], 3)
                self.assertIn("-force-vulkan", summary["steps"][0]["command"])

                # Explicit opt-out clamps the Unity command back to no -force-vulkan.
                no_vk = pt.run_unity_steps(project, plan["steps"][:1], str(fake_unity), 20.0, False, False, force_vulkan=False)
                self.assertTrue(no_vk["all_passed"], no_vk)
                self.assertNotIn("-force-vulkan", no_vk["steps"][0]["command"])
                parsed_default = pt.build_parser().parse_args(["run-unity", "--plan", "x.json"])
                self.assertTrue(parsed_default.force_vulkan)
                parsed_off = pt.build_parser().parse_args(["run-unity", "--plan", "x.json", "--no-force-vulkan"])
                self.assertFalse(parsed_off.force_vulkan)
                parsed_on = pt.build_parser().parse_args(["run-unity", "--plan", "x.json", "--force-vulkan"])
                self.assertTrue(parsed_on.force_vulkan)

                # 2. Exit code 0 but missing report -> MUST fail (regression guard for run_unity_batch.py flaw).
                os.environ["FAKE_UNITY_MODE"] = "exit0_no_report"
                summary2 = pt.run_unity_steps(project, plan["steps"][:1], str(fake_unity), 20.0, False, False)
                self.assertFalse(summary2["all_passed"])
                self.assertEqual(summary2["steps"][0]["status"], "FAILED")
                self.assertIn("missing", summary2["steps"][0]["error"])

                # 3. Non-zero report status -> fail.
                os.environ["FAKE_UNITY_MODE"] = "bad_status"
                summary3 = pt.run_unity_steps(project, plan["steps"], str(fake_unity), 20.0, False, False)
                self.assertFalse(summary3["all_passed"])
                self.assertEqual(summary3["steps_executed"], 1)  # stopped on first failure

                # 4. Timeout -> process group killed and no further steps started.
                os.environ["FAKE_UNITY_MODE"] = "sleep"
                t0 = time.monotonic()
                summary4 = pt.run_unity_steps(project, plan["steps"], str(fake_unity), 0.6, False, False)
                elapsed = time.monotonic() - t0
                self.assertFalse(summary4["all_passed"])
                self.assertTrue(summary4["steps"][0]["timed_out"])
                self.assertEqual(summary4["steps_executed"], 1)
                self.assertLess(elapsed, 10.0)
            finally:
                if old_mode is None:
                    os.environ.pop("FAKE_UNITY_MODE", None)
                else:
                    os.environ["FAKE_UNITY_MODE"] = old_mode

            # Dry-run does not execute or delete reports.
            report = Path(plan["steps"][0]["report_path"])
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text('{"overall_status":"PASSED"}', encoding="utf-8")
            dry = pt.run_unity_steps(project, plan["steps"], str(fake_unity), 1.0, True, False)
            self.assertTrue(dry["dry_run"])
            self.assertTrue(report.is_file())

            # Tampered method / forbidden flags refused.
            bad_method = dict(plan["steps"][0], method="SomeOther.Editor.Evil")
            with self.assertRaises(pt.ToolError):
                pt.validate_step(bad_method, project, project, project)
            bad_flag = dict(plan["steps"][0], extra_args=["-projectPath", str(td / "other")])
            with self.assertRaises(pt.ToolError):
                pt.validate_step(bad_flag, project, project, project)

            # Report path escaping Reports/ refused.
            bad_report = dict(plan["steps"][0], report_path=str(project / "Assets" / "report.json"))
            with self.assertRaises(pt.ToolError):
                pt.validate_step(bad_report, project, project, project)

    def test_shaders_scan_vpm_packages_with_multiple_versions(self):
        with tempfile.TemporaryDirectory(prefix="poiyomi_scan_") as td_s:
            project = Path(td_s) / "proj"
            (project / "Assets").mkdir(parents=True)
            pkg = project / "Packages" / "com.poiyomi.toon" / "_PoiyomiShaders" / "Shaders"
            files = {
                "9.3/Toon/Poiyomi Toon.shader": (".poiyomi/Poiyomi Toon", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
                "10.0/Toon/Poiyomi Toon.shader": (".poiyomi/Poiyomi Toon", "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"),
                "10.0/Toon/Poiyomi Toon Two Pass.shader": (".poiyomi/Poiyomi Toon Two Pass", "cccccccccccccccccccccccccccccccc"),
                "10.0/Extras/InvisStencil.shader": ("Hidden/Poiyomi InvisStencil", "dddddddddddddddddddddddddddddddd"),
            }
            for rel, (sname, guid) in files.items():
                f = pkg / rel
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(f'// test\nShader "{sname}"\n{{\n    SubShader {{}}\n}}\n', encoding="utf-8")
                Path(str(f) + ".meta").write_text(f"fileFormatVersion: 2\nguid: {guid}\n", encoding="utf-8")
            # Non-poiyomi shader must be ignored.
            other = project / "Assets" / "Other" / "Other.shader"
            other.parent.mkdir(parents=True, exist_ok=True)
            other.write_text('Shader "Other/Thing"\n{\n}\n', encoding="utf-8")

            out_json = Path(td_s) / "scan.json"
            rc = pt.main(["shaders", "--project", str(project), "--out", str(out_json)])
            self.assertEqual(rc, 0)
            res = pt.load_json_file(out_json)
            self.assertEqual(res["total_poiyomi_shaders"], 4)
            self.assertEqual(res["main_toon_candidate_count"], 2)
            guids = {c["guid"] for c in res["main_toon_candidates"]}
            self.assertEqual(guids, {"a" * 32, "b" * 32})
            versions = {c["version_hint"] for c in res["main_toon_candidates"]}
            self.assertEqual(versions, {"9.3", "10.0"})
            for c in res["all_poiyomi_shaders"]:
                self.assertTrue(c["relative_path"].startswith("Packages/"))
                self.assertTrue(c["has_meta"])
                self.assertTrue(c["shader_name"])

    def test_plan_from_export_project(self):
        proj = ROOT / "projects" / "export_project"
        if not (proj / "Assets" / "CharacterExports").is_dir():
            self.skipTest("export_project not present")
        with tempfile.TemporaryDirectory(prefix="poiyomi_from_exp_") as td_s:
            out_dir = Path(td_s) / "jobs"
            before = sorted(p.relative_to(proj).as_posix() for p in proj.rglob("*"))
            rc = pt.main([
                "plan", "--from-export-project", str(proj),
                "--export-costume-id", "takamori_aiko_reception_of_smiles",
                "--out-dir", str(out_dir),
            ])
            self.assertEqual(rc, 0)
            after = sorted(p.relative_to(proj).as_posix() for p in proj.rglob("*"))
            self.assertEqual(before, after)
            plan = pt.load_json_file(out_dir / "conversion_plan.json")
            self.assertEqual([v["label"] for v in plan["variants"]], ["HQ", "Base"])
            self.assertEqual(len(plan["steps"]), 6)

    def test_csharp_static_safety(self):
        cs_files = sorted(pt.POIYOMI_UNITY_DIR.glob("*.cs"))
        self.assertGreaterEqual(len(cs_files), 3)
        self.assertIn("PoiyomiMaterialConverter.cs", [p.name for p in cs_files])
        self.assertIn("PoiyomiPresetCore.cs", [p.name for p in cs_files])
        self.assertIn("PoiyomiPresetApplier.cs", [p.name for p in cs_files])
        for path in cs_files:
            src = path.read_text(encoding="utf-8")
            stripped = strip_cs_comments_and_strings(src)
            for open_c, close_c in (("{", "}"), ("(", ")"), ("[", "]")):
                self.assertEqual(stripped.count(open_c), stripped.count(close_c), f"{path.name}: unbalanced {open_c}{close_c}")
            self.assertNotIn("using VRC", src)
            self.assertNotIn("using Poiyomi", src)
            self.assertNotIn("CharacterPipeline.EditorTools", src)
        src = pt.POIYOMI_CS_SOURCE.read_text(encoding="utf-8")
        self.assertIn("Assets/VRChatMaterials/", src)
        self.assertIn("Assets/VRChatAvatars/", src)
        self.assertIn("Assets/CharacterExports/", src)
        self.assertIn("HasProperty(", src)
        self.assertIn("ShaderUtil.GetPropertyCount", src)
        self.assertIn("EditorApplication.Exit(1)", src)
        self.assertIn("PrefabUtility.SaveAsPrefabAsset", src)
        self.assertIn("ShaderUtil.allowAsyncCompilation", src)
        self.assertIn("AssetDatabase.GetAllAssetPaths", src)
        self.assertIn("AssetDatabase.FindAssets(\"t:Shader\", new[] { folder })", src)
        self.assertIn("ShaderUtil.GetShaderMessages", src)
        self.assertNotIn("lineNumber", src)
        self.assertIn("graphics_device_type", src)
        self.assertIn("discovered_poiyomi_shaders", src)
        self.assertIn("preset_library_json", src)
        core = (pt.POIYOMI_UNITY_DIR / "PoiyomiPresetCore.cs").read_text(encoding="utf-8")
        self.assertIn("PoiyomiPresetRuntime", core)
        self.assertIn("SetTextureScale", core)
        self.assertIn("Regex.IsMatch", core)
        applier = (pt.POIYOMI_UNITY_DIR / "PoiyomiPresetApplier.cs").read_text(encoding="utf-8")
        self.assertIn("ApplyPresetsBatch", applier)
        self.assertIn("Assets/VRChatMaterials", applier)
        self.assertIn("AssetDatabase.FindAssets(\"t:Material\"", applier)
        self.assertIn("AssetDatabase.SaveAssets", applier)

    def test_preset_validation_and_plan_embedding(self):
        with tempfile.TemporaryDirectory(prefix="poiyomi_presets_") as td_s:
            td = Path(td_s)
            project, cfg_path = self.make_fake_project(td)
            (project / "Assets" / "PoiyomiPresets").mkdir(parents=True)
            (project / "Assets" / "PoiyomiPresets" / "soft.mat").write_text("material", encoding="utf-8")
            lib = {
                "schema_version": 1,
                "kind": "poiyomi_preset_library",
                "presets": [
                    {"name": "soft_mat", "source": "material", "material_path": "Assets/PoiyomiPresets/soft.mat"},
                    {"name": "outline", "source": "inline",
                     "fixed_floats": [{"name": "_OutlineWidth", "value": 0.25}],
                     "fixed_colors": [{"name": "_Color", "value": [1, 1, 1, 1]}]},
                ],
                "assignments": [
                    {"preset": "soft_mat", "category": "main"},
                    {"preset": "outline", "category": "any", "material_regex": "^mt_"},
                ],
            }
            lib_path = td / "presets.json"
            lib_path.write_text(json.dumps(lib, indent=2), encoding="utf-8")
            out_dir = td / "jobs"
            rc = pt.main([
                "plan", "--config", str(cfg_path), "--project", str(project),
                "--out-dir", str(out_dir), "--allow-missing-fbx", "--presets", str(lib_path),
            ])
            self.assertEqual(rc, 0)
            job = pt.load_json_file(next(out_dir.glob("poiyomi_job_*.json")))
            embedded = json.loads(job["preset_library_json"])
            self.assertEqual(embedded["schema_version"], 1)
            soft = next(p for p in embedded["presets"] if p["name"] == "soft_mat")
            self.assertEqual(soft["preserve_properties"], ["_MainTex", "_Color"])
            outline = next(p for p in embedded["presets"] if p["name"] == "outline")
            self.assertEqual(outline["fixed_colors"][0]["value"], {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0})
            plan = pt.load_json_file(out_dir / "conversion_plan.json")
            self.assertTrue(plan["presets_file"].endswith("poiyomi_presets.json"))

            # Validation rejects missing preset reference, bad regex, missing material path.
            bad = json.loads(json.dumps(lib)); bad["assignments"][0]["preset"] = "missing"
            with self.assertRaises(pt.ToolError):
                pt.validate_preset_library(bad, project)
            bad2 = json.loads(json.dumps(lib)); bad2["assignments"][0]["material_regex"] = "["
            with self.assertRaises(pt.ToolError):
                pt.validate_preset_library(bad2, project)
            bad3 = json.loads(json.dumps(lib)); bad3["presets"][0]["material_path"] = "Assets/PoiyomiPresets/nope.mat"
            with self.assertRaises(pt.ToolError):
                pt.validate_preset_library(bad3, project)

    def test_apply_presets_bulk_preview_and_fake_unity(self):
        with tempfile.TemporaryDirectory(prefix="poiyomi_bulk_") as td_s:
            td = Path(td_s)
            project = td / "proj"
            (project / "Assets" / "VRChatMaterials" / "abe_nana_154_100343_usamin_the_secret" / "HQ").mkdir(parents=True)
            (project / "ProjectSettings").mkdir(parents=True)
            matdir = project / "Assets" / "VRChatMaterials" / "abe_nana_154_100343_usamin_the_secret" / "HQ"
            for name in ("mt_body1307_hq", "mt_chr0154_1307_hq", "mt_chr0154_1307_cheek"):
                (matdir / (name + ".mat")).write_text("%YAML 1.1\n", encoding="utf-8")
            (project / "Packages" / "com.poiyomi.toon" / "Presets").mkdir(parents=True)
            (project / "Packages" / "com.poiyomi.toon" / "Presets" / "Soft Toon.mat").write_text("material", encoding="utf-8")
            lib = {
                "schema_version": 1,
                "kind": "poiyomi_preset_library",
                "presets": [
                    {"name": "soft_body", "source": "material",
                     "material_path": "Packages/com.poiyomi.toon/Presets/Soft Toon.mat"},
                    {"name": "cheek_special", "source": "inline",
                     "fixed_floats": [{"name": "_ZWrite", "value": 0.0}],
                     "render_queue": 3000},
                ],
                "assignments": [
                    {"preset": "soft_body", "category": "main", "material_regex": "^mt_body"},
                    {"preset": "soft_body", "category": "main", "material_regex": "^mt_chr"},
                    {"preset": "cheek_special", "category": "cheek"},
                ],
            }
            lib_path = td / "presets.json"
            lib_path.write_text(json.dumps(lib, indent=2), encoding="utf-8")
            out_dir = td / "jobs"

            rc = pt.main(["apply-presets", "--project", str(project), "--presets", str(lib_path),
                          "--out-dir", str(out_dir), "--dry-run"])
            self.assertEqual(rc, 0)
            plan = pt.load_json_file(out_dir / "presets_plan.json")
            self.assertEqual(plan["kind"], "poiyomi_presets_plan")
            self.assertEqual(plan["preview"]["materials_scanned"], 3)
            self.assertEqual(plan["preview"]["materials_matched"], 3)
            matched = {m["material_name"]: m["matched_presets"] for m in plan["preview"]["materials"]}
            self.assertEqual(matched["mt_body1307_hq"], ["soft_body"])
            self.assertEqual(matched["mt_chr0154_1307_hq"], ["soft_body"])
            self.assertEqual(matched["mt_chr0154_1307_cheek"], ["cheek_special"])
            job = pt.load_json_file(out_dir / "poiyomi_preset_job.json")
            self.assertEqual(json.loads(job["library_json"])["schema_version"], 1)

            # run-unity accepts presets_plan.json (dry-run).
            rc2 = pt.main(["run-unity", "--plan", str(out_dir / "presets_plan.json"), "--dry-run"])
            self.assertEqual(rc2, 0)

            # Non-dry execution via fake Unity writes the expected report.
            fake_unity = make_fake_unity(td)
            old_mode = os.environ.get("FAKE_UNITY_MODE")
            os.environ["FAKE_UNITY_MODE"] = "pass"
            try:
                rc3 = pt.main(["apply-presets", "--project", str(project), "--presets", str(lib_path),
                               "--out-dir", str(out_dir), "--unity", str(fake_unity), "--timeout", "20"])
            finally:
                if old_mode is None:
                    os.environ.pop("FAKE_UNITY_MODE", None)
                else:
                    os.environ["FAKE_UNITY_MODE"] = old_mode
            self.assertEqual(rc3, 0)
            report = project / "Reports" / "poiyomi_profile" / "preset_apply.json"
            self.assertTrue(report.is_file())
            self.assertEqual(json.loads(report.read_text())["status"], "PASSED")
            summary = pt.load_json_file(next(out_dir.glob("poiyomi_preset_job.json")))
            self.assertEqual(summary["schema_version"], 1)


if __name__ == "__main__":
    unittest.main()
