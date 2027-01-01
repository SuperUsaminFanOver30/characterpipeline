// Bulk Poiyomi preset applier for already-converted derived materials under Assets/VRChatMaterials/.
// Batch entry point: -executeMethod PoiyomiProfile.EditorTools.PoiyomiPresetApplier.ApplyPresetsBatch -poiyomiPresetJob <job.json>
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEngine;

namespace PoiyomiProfile.EditorTools
{
    [Serializable]
    public class PoiyomiPresetJob
    {
        public int schema_version = 1;
        public string kind = "poiyomi_preset_job";
        public string library_json = "";
        public string material_root = "Assets/VRChatMaterials";
        public string report_path = "Reports/poiyomi_profile/preset_apply.json";
    }

    public static class PoiyomiPresetApplier
    {
        private const string AllowedMaterialRoot = "Assets/VRChatMaterials";

        public static void ApplyPresetsBatch()
        {
            string jobPath = GetArg("-poiyomiPresetJob") ?? Environment.GetEnvironmentVariable("POIYOMI_PRESET_JOB") ?? "";
            PoiyomiPresetApplyReport report = new PoiyomiPresetApplyReport();
            report.unity_version = Application.unityVersion;
            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();
            string resolvedJobPath = "";
            try
            {
                if (string.IsNullOrEmpty(jobPath))
                    throw new InvalidOperationException("Missing -poiyomiPresetJob <path> argument (or POIYOMI_PRESET_JOB env).");
                resolvedJobPath = Path.GetFullPath(jobPath);
                if (!File.Exists(resolvedJobPath))
                    throw new FileNotFoundException("Preset job JSON not found: " + resolvedJobPath);

                PoiyomiPresetJob job = JsonUtility.FromJson<PoiyomiPresetJob>(File.ReadAllText(resolvedJobPath, Encoding.UTF8));
                if (job == null || job.schema_version != 1 || job.kind != "poiyomi_preset_job")
                    throw new InvalidOperationException("Preset job JSON must have schema_version=1 and kind='poiyomi_preset_job'.");
                if (string.IsNullOrEmpty(job.library_json))
                    throw new InvalidOperationException("Preset job library_json is empty.");
                PoiyomiPresetLibrary library = JsonUtility.FromJson<PoiyomiPresetLibrary>(job.library_json);
                if (library == null || library.schema_version != 1)
                    throw new InvalidOperationException("Embedded preset library is missing/not schema_version=1.");

                string projectRoot = Directory.GetParent(Application.dataPath).FullName;
                string materialRoot = (job.material_root ?? AllowedMaterialRoot).TrimEnd('/');
                if (materialRoot != AllowedMaterialRoot && !materialRoot.StartsWith(AllowedMaterialRoot + "/", StringComparison.Ordinal))
                    throw new InvalidOperationException("material_root must start with " + AllowedMaterialRoot + " (canonical exports are never modified): " + materialRoot);
                report.material_root = materialRoot;

                string reportPath = ResolveReportPath(projectRoot, job.report_path);
                try
                {
                    ApplyAll(materialRoot, library, report, warnings);
                }
                catch (Exception ex)
                {
                    errors.Add(ex.Message);
                    Debug.LogError("[PoiyomiPresetApplier] error: " + ex);
                }
                report.warnings = warnings.ToArray();
                report.errors = errors.ToArray();
                report.status = errors.Count == 0 ? "PASSED" : "FAILED";
                foreach (string w in warnings) Debug.LogWarning("[PoiyomiPresetApplier] " + w);
                WriteReport(reportPath, report);
                Debug.Log("[PoiyomiPresetApplier] status=" + report.status + " report=" + reportPath +
                          " materials_scanned=" + report.materials_scanned + " matched=" + report.materials_matched +
                          " assignments_applied=" + report.assignments_applied);
                if (Application.isBatchMode && errors.Count > 0)
                    EditorApplication.Exit(1);
            }
            catch (Exception ex)
            {
                errors.Add(ex.Message);
                report.warnings = warnings.ToArray();
                report.errors = errors.ToArray();
                report.status = "BLOCKED";
                string projectRoot = Directory.GetParent(Application.dataPath).FullName;
                string preferred = Path.Combine(projectRoot, "Reports", "poiyomi_profile", "last_preset_blocked_report.json");
                try { WriteReport(preferred, report); } catch { }
                foreach (string w in warnings) Debug.LogWarning("[PoiyomiPresetApplier] " + w);
                Debug.LogError("[PoiyomiPresetApplier] BLOCKED: " + ex.Message);
                if (Application.isBatchMode) EditorApplication.Exit(2);
            }
        }

        private static void ApplyAll(string materialRoot, PoiyomiPresetLibrary library,
                                     PoiyomiPresetApplyReport report, List<string> warnings)
        {
            string[] guids = AssetDatabase.FindAssets("t:Material", new[] { materialRoot });
            List<string> paths = new List<string>();
            foreach (string guid in guids)
            {
                string p = AssetDatabase.GUIDToAssetPath(guid);
                if (!string.IsNullOrEmpty(p) && p.StartsWith(materialRoot + "/", StringComparison.Ordinal) &&
                    p.EndsWith(".mat", StringComparison.OrdinalIgnoreCase))
                    paths.Add(p);
            }
            paths.Sort(StringComparer.Ordinal);

            List<PoiyomiPresetMaterialReport> materials = new List<PoiyomiPresetMaterialReport>();
            HashSet<string> usedPresets = new HashSet<string>(StringComparer.Ordinal);
            report.materials_scanned = paths.Count;
            if (paths.Count == 0)
                throw new InvalidOperationException("No derived materials found under " + materialRoot + " (run conversion first).");

            foreach (string path in paths)
            {
                string rel = path.Substring(materialRoot.Length).TrimStart('/');
                string[] parts = rel.Split('/');
                if (parts.Length < 3)
                {
                    warnings.Add("Skipping material not in <shared_id>/<variant>/<name>.mat layout: " + path);
                    continue;
                }
                string sharedId = parts[0];
                string variant = parts[1];
                string name = Path.GetFileNameWithoutExtension(parts[parts.Length - 1]);
                string low = name.ToLowerInvariant();
                string category = low.Contains("_cheek") ? "cheek" : (low.Contains("_mayu") ? "mayu" : "main");

                Material mat = AssetDatabase.LoadAssetAtPath<Material>(path);
                if (mat == null)
                {
                    warnings.Add("Could not load material: " + path);
                    continue;
                }
                PoiyomiPresetMaterialReport mr = new PoiyomiPresetMaterialReport();
                mr.material_path = path;
                mr.shared_id = sharedId;
                mr.variant = variant;
                mr.material_name = name;
                mr.category = category;

                List<string> applied = PoiyomiPresetRuntime.ApplyMatchingPresets(
                    library, sharedId, variant, name, category, mat, warnings);
                if (applied.Count > 0)
                {
                    mr.applied_presets = applied.ToArray();
                    mr.status = "APPLIED";
                    EditorUtility.SetDirty(mat);
                    report.materials_matched++;
                    report.assignments_applied += applied.Count;
                    foreach (string pname in applied) usedPresets.Add(pname);
                }
                materials.Add(mr);
            }
            report.materials = materials.ToArray();
            List<string> used = new List<string>(usedPresets);
            used.Sort(StringComparer.Ordinal);
            report.presets_used = used.ToArray();
            AssetDatabase.SaveAssets();
        }

        private static string ResolveReportPath(string projectRoot, string jobReportPath)
        {
            string candidate = string.IsNullOrEmpty(jobReportPath)
                ? Path.Combine(projectRoot, "Reports", "poiyomi_profile", "preset_apply.json")
                : jobReportPath;
            if (!Path.IsPathRooted(candidate))
                candidate = Path.Combine(projectRoot, candidate);
            string full = Path.GetFullPath(candidate);
            string reportsRoot = Path.GetFullPath(Path.Combine(projectRoot, "Reports")) + Path.DirectorySeparatorChar;
            if (!full.StartsWith(reportsRoot, StringComparison.Ordinal))
                throw new InvalidOperationException("Report path must be inside project Reports/: " + full);
            return full;
        }

        private static void WriteReport(string path, PoiyomiPresetApplyReport report)
        {
            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(path, JsonUtility.ToJson(report, true), new UTF8Encoding(false));
        }

        private static string GetArg(string name)
        {
            string[] args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++)
                if (string.Equals(args[i], name, StringComparison.Ordinal)) return args[i + 1];
            return null;
        }
    }
}
