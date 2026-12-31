using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;

namespace UnityAvatarSetup.Editor
{
    public static class AvatarSetupAutomation
    {
        private const string ConfigArg = "--avatarSetupConfig";
        private const string ModeArg = "--avatarSetupMode";
        private const string DryRunArg = "--avatarSetupDryRun";
        private const string ReportArg = "--avatarSetupReport";
        private const string FbxArg = "--avatarSetupFbx";
        private const string PrefabArg = "--avatarSetupPrefab";

        [MenuItem("Avatar Setup/Configure Humanoid Avatar")]
        public static void ConfigureHumanoidMenu()
        {
            RunFromConfig(null, "Humanoid", null, null, false);
        }

        [MenuItem("Avatar Setup/Configure VRChat Avatar Descriptor")]
        public static void ConfigureVRChatMenu()
        {
            RunFromConfig(null, "VRChat", null, null, false);
        }

        [MenuItem("Avatar Setup/Run Unified Avatar Setup")]
        public static void RunAllMenu()
        {
            RunFromConfig(null, "All", null, null, false);
        }

        [MenuItem("Avatar Setup/Run Editor Self Tests")]
        public static void RunSelfTestsMenu()
        {
            AvatarSetupSelfTests.RunAndWriteDefaultReport(false);
        }

        public static void ConfigureHumanoidBatch()
        {
            RunFromConfig(null, "Humanoid", null, null, true);
        }

        public static void ConfigureVRChatBatch()
        {
            RunFromConfig(null, "VRChat", null, null, true);
        }

        public static void RunAllBatch()
        {
            RunFromConfig(null, "All", null, null, true);
        }

        public static void RunSelfTestsBatch()
        {
            AvatarSetupSelfTests.RunAndWriteDefaultReport(true);
        }

        // Programmatic APIs for existing automation workflows (no Editor UI / menu interaction required).
        public static AvatarSetupReport RunHumanoid(string configPath, bool? dryRunOverride, string reportPathOverride)
        {
            return RunFromConfig(configPath, "Humanoid", dryRunOverride, reportPathOverride, false);
        }

        public static AvatarSetupReport RunVRChat(string configPath, bool? dryRunOverride, string reportPathOverride)
        {
            return RunFromConfig(configPath, "VRChat", dryRunOverride, reportPathOverride, false);
        }

        public static AvatarSetupReport RunUnified(string configPath, bool? dryRunOverride, string reportPathOverride)
        {
            return RunFromConfig(configPath, "All", dryRunOverride, reportPathOverride, false);
        }

        public static AvatarSetupReport RunFromConfig(string configPathArg, string modeOverride, bool? dryRunOverride, string reportPathOverride, bool batch)
        {
            string projectRoot = Path.GetDirectoryName(Application.dataPath);
            string mode = string.IsNullOrEmpty(modeOverride) ? GetArg(ModeArg, "-avatarSetupMode") : modeOverride;
            bool? dryRun = dryRunOverride;
            if (!dryRun.HasValue && HasFlag(DryRunArg, "-avatarSetupDryRun")) dryRun = true;
            string reportOverride = string.IsNullOrEmpty(reportPathOverride) ? GetArg(ReportArg, "-avatarSetupReport") : reportPathOverride;

            AvatarSetupReport report = new AvatarSetupReport();
            report.unity_version = Application.unityVersion;
            report.config_path = "";
            string configPath = "";
            AvatarSetupConfig config = null;
            try
            {
                configPath = ResolveOrCreateConfigPath(projectRoot, configPathArg);
                report.config_path = configPath;
                config = AvatarSetupConfig.LoadFromFile(configPath);
                if (!string.IsNullOrEmpty(mode)) config.run.mode = mode;
                if (dryRun.HasValue) config.run.dry_run = dryRun.Value;
                List<string> validationErrors = config.Validate();
                if (validationErrors.Count > 0)
                {
                    foreach (string e in validationErrors) report.errors = Append(report.errors, e);
                    report.overall_status = AvatarSetupStatus.Failed;
                    report.AddCheck("config_validation", AvatarSetupStatus.Failed, string.Join("; ", validationErrors.ToArray()));
                    report.FreezeChecks();
                    WriteReport(report, projectRoot, reportOverride, config, configPath);
                    Debug.LogError("[UnityAvatarSetup] Configuration validation failed: " + string.Join("; ", validationErrors.ToArray()));
                    if (batch) EditorApplication.Exit(2);
                    return report;
                }
                report.AddCheck("config_validation", AvatarSetupStatus.Passed, "Configuration loaded and schema-validated: " + configPath);
            }
            catch (Exception ex)
            {
                report.overall_status = AvatarSetupStatus.Failed;
                report.errors = Append(report.errors, "Configuration load failed: " + ex.Message);
                report.AddCheck("config_validation", AvatarSetupStatus.Failed, ex.Message);
                report.FreezeChecks();
                WriteReport(report, projectRoot, reportOverride, null, configPath ?? "");
                Debug.LogError("[UnityAvatarSetup] Failed to load configuration: " + ex.Message);
                if (batch) EditorApplication.Exit(2);
                return report;
            }

            report.mode = config.run.mode;
            report.dry_run = config.run.dry_run;
            report.config_path = configPath;
            report.source_fbx_path = config.source_fbx_path;
            report.target_prefab_path = config.target.prefab_path;

            string normalizedMode = NormalizeMode(config.run.mode);
            bool isDryRun = config.run.dry_run;

            if (normalizedMode == "All" || normalizedMode == "Humanoid")
            {
                HumanoidAvatarConfigurator.Configure(config, report, isDryRun);
            }
            else
            {
                report.humanoid = new AvatarSetupHumanoidReport { status = AvatarSetupStatus.Skipped, source_fbx_path = config.source_fbx_path, dry_run = isDryRun };
                report.humanoid_status = AvatarSetupStatus.Skipped;
                report.AddCheck("humanoid", AvatarSetupStatus.Skipped, "Skipped in mode " + normalizedMode);
            }

            if (normalizedMode == "Humanoid")
            {
                report.vrchat = new AvatarSetupVRChatReport { status = AvatarSetupStatus.Skipped, dry_run = isDryRun };
                report.vrchat_status = AvatarSetupStatus.Skipped;
                report.AddCheck("vrchat", AvatarSetupStatus.Skipped, "Skipped in Humanoid-only mode");
            }
            else
            {
                bool humanoidPrerequisiteFailed = report.humanoid_status == AvatarSetupStatus.Failed ||
                                                  report.humanoid_status == AvatarSetupStatus.RequiresReview ||
                                                  report.humanoid_status == AvatarSetupStatus.Blocked ||
                                                  report.humanoid_status == AvatarSetupStatus.Unavailable;
                if (normalizedMode == "All" && humanoidPrerequisiteFailed)
                {
                    report.vrchat = new AvatarSetupVRChatReport
                    {
                        status = AvatarSetupStatus.Blocked,
                        dry_run = isDryRun,
                        prefab_path = config.target.prefab_path,
                        descriptor_type = config.vrchat.descriptor_type_full_name,
                        errors = new[] { "VRChat descriptor configuration blocked because Humanoid configuration did not complete successfully." }
                    };
                    report.vrchat_status = AvatarSetupStatus.Blocked;
                    report.AddCheck("vrchat", AvatarSetupStatus.Blocked, "Blocked by Humanoid stage status=" + report.humanoid_status);
                }
                else
                {
                    VRChatAvatarDescriptorConfigurator.Configure(config, report, isDryRun, normalizedMode == "VRChat");
                }

                if (normalizedMode == "All" && isDryRun && report.humanoid_status == AvatarSetupStatus.DryRun &&
                    report.vrchat_status == AvatarSetupStatus.Failed)
                {
                    // Humanoid was only previewed, so a fresh prefab may not yet have a valid Avatar for VRChat dry-run.
                    report.vrchat_status = AvatarSetupStatus.Blocked;
                    if (report.vrchat != null)
                    {
                        report.vrchat.status = AvatarSetupStatus.Blocked;
                        report.vrchat.warnings = Append(report.vrchat.warnings, "VRChat dry-run could not resolve a valid Humanoid Avatar because Humanoid configuration was only previewed.");
                    }
                    report.AddCheck("vrchat_dry_run_dependency", AvatarSetupStatus.Blocked,
                        "VRChat dry-run requires an already-configured valid Humanoid Avatar on the prefab; run non-dry-run unified setup or Humanoid stage first.");
                }
            }

            DetermineOverallStatus(report, config, normalizedMode, isDryRun);
            report.FreezeChecks();
            string writtenPath = WriteReport(report, projectRoot, reportOverride, config, configPath);
            Debug.Log("[UnityAvatarSetup] Report written: " + writtenPath + " overall=" + report.overall_status +
                      " humanoid=" + report.humanoid_status + " vrchat=" + report.vrchat_status);

            if (batch)
            {
                int exitCode = ExitCodeFor(report, config, normalizedMode);
                if (exitCode != 0) EditorApplication.Exit(exitCode);
            }
            return report;
        }

        private static void DetermineOverallStatus(AvatarSetupReport report, AvatarSetupConfig config, string mode, bool dryRun)
        {
            report.requires_review = report.humanoid != null && report.humanoid.requires_review;
            if (dryRun)
            {
                if (report.humanoid_status == AvatarSetupStatus.Failed || report.humanoid_status == AvatarSetupStatus.RequiresReview)
                {
                    report.overall_status = report.humanoid_status;
                    return;
                }
                if (mode == "VRChat" && report.vrchat_status != AvatarSetupStatus.DryRun && report.vrchat_status != AvatarSetupStatus.Passed)
                {
                    report.overall_status = report.vrchat_status == AvatarSetupStatus.Unavailable ? AvatarSetupStatus.Unavailable : report.vrchat_status;
                    return;
                }
                if (mode == "All" && report.vrchat_status == AvatarSetupStatus.Unavailable)
                {
                    report.overall_status = AvatarSetupStatus.Unavailable;
                    report.warnings = Append(report.warnings, "VRChat SDK unavailable during dry-run.");
                    return;
                }
                report.overall_status = AvatarSetupStatus.DryRun;
                return;
            }

            if (mode == "Humanoid")
            {
                report.overall_status = report.humanoid_status;
                return;
            }
            if (mode == "VRChat")
            {
                report.overall_status = report.vrchat_status;
                return;
            }

            // All
            if (report.humanoid_status != AvatarSetupStatus.Passed)
            {
                report.overall_status = report.humanoid_status;
                return;
            }
            if (report.vrchat_status == AvatarSetupStatus.Passed)
            {
                report.overall_status = AvatarSetupStatus.Passed;
                return;
            }
            if (report.vrchat_status == AvatarSetupStatus.Unavailable)
            {
                if (config.run.require_vrchat_sdk)
                {
                    report.overall_status = AvatarSetupStatus.Failed;
                    report.errors = Append(report.errors, "VRChat SDK is unavailable and run.require_vrchat_sdk=true.");
                }
                else
                {
                    report.overall_status = AvatarSetupStatus.Partial;
                    report.warnings = Append(report.warnings, "Humanoid configuration completed; VRChat SDK unavailable so VRChat stage was not applied.");
                }
                return;
            }
            if (report.vrchat_status == AvatarSetupStatus.Blocked)
            {
                report.overall_status = AvatarSetupStatus.Partial;
                return;
            }
            report.overall_status = AvatarSetupStatus.Failed;
        }

        private static int ExitCodeFor(AvatarSetupReport report, AvatarSetupConfig config, string mode)
        {
            if (report.overall_status == AvatarSetupStatus.Passed ||
                report.overall_status == AvatarSetupStatus.DryRun ||
                report.overall_status == AvatarSetupStatus.Partial) return 0;
            if (report.overall_status == AvatarSetupStatus.Unavailable) return 2;
            return 1;
        }

        private static string WriteReport(AvatarSetupReport report, string projectRoot, string reportOverride, AvatarSetupConfig config, string configPath)
        {
            string path = ResolveReportPath(projectRoot, reportOverride, config, configPath, report.mode);
            try
            {
                string dir = Path.GetDirectoryName(path);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                File.WriteAllText(path, JsonUtility.ToJson(report, true), new UTF8Encoding(false));
            }
            catch (Exception ex)
            {
                Debug.LogError("[UnityAvatarSetup] Failed to write report " + path + ": " + ex.Message);
            }
            return path;
        }

        private static string ResolveReportPath(string projectRoot, string reportOverride, AvatarSetupConfig config, string configPath, string mode)
        {
            string configured = !string.IsNullOrEmpty(reportOverride) ? reportOverride : (config != null && config.run != null ? config.run.report_path : "");
            if (!string.IsNullOrEmpty(configured)) return ResolveProjectPath(projectRoot, configured);
            string baseName = "avatar_setup";
            if (config != null && !string.IsNullOrEmpty(config.source_fbx_path))
                baseName = Path.GetFileNameWithoutExtension(config.source_fbx_path);
            else if (!string.IsNullOrEmpty(configPath))
                baseName = Path.GetFileNameWithoutExtension(configPath);
            string safeMode = string.IsNullOrEmpty(mode) ? "All" : mode;
            return Path.Combine(projectRoot, "Reports", "avatar_setup", baseName + "_" + safeMode + ".json");
        }

        private static string ResolveOrCreateConfigPath(string projectRoot, string configPathArg)
        {
            string explicitValue = configPathArg;
            if (string.IsNullOrEmpty(explicitValue)) explicitValue = GetArg(ConfigArg, "-avatarSetupConfig");
            if (string.IsNullOrEmpty(explicitValue)) explicitValue = Environment.GetEnvironmentVariable("AVATAR_SETUP_CONFIG");
            if (!string.IsNullOrEmpty(explicitValue))
            {
                string explicitPath = ResolveProjectPath(projectRoot, explicitValue);
                if (!File.Exists(explicitPath))
                {
                    throw new FileNotFoundException(
                        "Avatar setup configuration not found: " + explicitPath +
                        ". Create it from tools/unity_avatar_setup/configs/example.config.json or omit --avatarSetupConfig to auto-discover/generate AvatarSetupConfig.json.",
                        explicitPath);
                }
                return explicitPath;
            }

            string defaultPath = Path.Combine(projectRoot, "AvatarSetupConfig.json");
            if (File.Exists(defaultPath)) return defaultPath;

            List<string> candidates = new List<string>();
            AddCandidatePath(candidates, Path.Combine(projectRoot, "Assets", "AvatarSetupConfig.json"));
            AddCandidatePath(candidates, Path.Combine(projectRoot, "Assets", "AvatarSetup", "AvatarSetupConfig.json"));
            AddCandidatePath(candidates, Path.Combine(projectRoot, "Assets", "AvatarSetup", "avatar_setup.config.json"));
            string assetsRoot = Path.Combine(projectRoot, "Assets");
            if (Directory.Exists(assetsRoot))
            {
                try
                {
                    foreach (string p in Directory.GetFiles(assetsRoot, "AvatarSetupConfig*.json", SearchOption.AllDirectories))
                        AddCandidatePath(candidates, p);
                    string toolConfigs = Path.Combine(assetsRoot, "unity_avatar_setup", "configs");
                    if (Directory.Exists(toolConfigs))
                    {
                        foreach (string p in Directory.GetFiles(toolConfigs, "*.json", SearchOption.TopDirectoryOnly))
                        {
                            string name = Path.GetFileName(p).ToLowerInvariant();
                            if (name == "avatar_setup.schema.json" || name.IndexOf("example", StringComparison.Ordinal) >= 0 || name.IndexOf("override", StringComparison.Ordinal) >= 0) continue;
                            AddCandidatePath(candidates, p);
                        }
                    }
                }
                catch
                {
                    // Directory scanning is best-effort; explicit error below includes all supported paths.
                }
            }
            candidates.Sort(StringComparer.Ordinal);
            foreach (string candidate in candidates)
            {
                try
                {
                    AvatarSetupConfig parsed = AvatarSetupConfig.LoadFromFile(candidate);
                    if (parsed != null && !string.IsNullOrEmpty(parsed.source_fbx_path) &&
                        File.Exists(Path.Combine(projectRoot, parsed.source_fbx_path.Replace('/', Path.DirectorySeparatorChar))))
                    {
                        Debug.Log("[UnityAvatarSetup] Using discovered configuration: " + candidate);
                        return candidate;
                    }
                }
                catch
                {
                    // Ignore unusable candidate and keep searching.
                }
            }
            if (candidates.Count == 1)
            {
                Debug.Log("[UnityAvatarSetup] Using discovered configuration: " + candidates[0]);
                return candidates[0];
            }

            string reason;
            AvatarSetupConfig generated = BuildDefaultConfigFromContext(projectRoot, out reason);
            if (generated != null)
            {
                generated.Normalize();
                string reportDir = Path.GetDirectoryName(defaultPath);
                if (!string.IsNullOrEmpty(reportDir)) Directory.CreateDirectory(reportDir);
                File.WriteAllText(defaultPath, JsonUtility.ToJson(generated, true), new UTF8Encoding(false));
                Debug.LogWarning("[UnityAvatarSetup] No configuration file existed; generated default configuration at " +
                                 defaultPath + " from auto-detected asset (" + generated.source_fbx_path + ").");
                return defaultPath;
            }
            throw new FileNotFoundException(
                "No AvatarSetupConfig.json found at " + defaultPath + " and no default configuration could be generated" +
                (string.IsNullOrEmpty(reason) ? "." : ": " + reason) +
                " Create AvatarSetupConfig.json (see tools/unity_avatar_setup/configs/example.config.json and avatar_setup.schema.json), " +
                "pass --avatarSetupConfig <path>, select an FBX/prefab in the Project window, or pass --avatarSetupFbx Assets/...fbx.",
                defaultPath);
        }

        private static void AddCandidatePath(List<string> list, string path)
        {
            if (!File.Exists(path)) return;
            string full = Path.GetFullPath(path);
            if (!list.Contains(full)) list.Add(full);
        }

        private static AvatarSetupConfig BuildDefaultConfigFromContext(string projectRoot, out string reason)
        {
            reason = "";
            string fbxArg = GetArg(FbxArg, "-avatarSetupFbx");
            string prefabArg = GetArg(PrefabArg, "-avatarSetupPrefab");
            string fbxPath = NormalizeSelectedAssetPath(projectRoot, fbxArg, ".fbx");
            string prefabPath = NormalizeSelectedAssetPath(projectRoot, prefabArg, ".prefab");
            if (!string.IsNullOrEmpty(prefabPath) && string.IsNullOrEmpty(fbxPath))
            {
                fbxPath = FindSingleFbxDependency(prefabPath, out reason);
            }

            if (string.IsNullOrEmpty(fbxPath))
            {
                UnityEngine.Object selected = Selection.activeObject;
                if (selected != null)
                {
                    string selectedPath = AssetDatabase.GetAssetPath(selected);
                    if (!string.IsNullOrEmpty(selectedPath))
                    {
                        selectedPath = selectedPath.Replace('\\', '/');
                        if (selectedPath.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase))
                        {
                            fbxPath = selectedPath;
                        }
                        else if (selectedPath.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase))
                        {
                            if (string.IsNullOrEmpty(prefabPath)) prefabPath = selectedPath;
                            fbxPath = FindSingleFbxDependency(selectedPath, out reason);
                        }
                    }
                }
            }

            if (string.IsNullOrEmpty(fbxPath))
            {
                string[] modelGuids = AssetDatabase.FindAssets("t:Model", new[] { "Assets" });
                List<string> fbxModels = new List<string>();
                foreach (string guid in modelGuids)
                {
                    string path = AssetDatabase.GUIDToAssetPath(guid);
                    if (!string.IsNullOrEmpty(path) && path.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase))
                        fbxModels.Add(path.Replace('\\', '/'));
                }
                fbxModels.Sort(StringComparer.Ordinal);
                fbxModels = fbxModels.Distinct().ToList();
                if (fbxModels.Count == 1)
                {
                    fbxPath = fbxModels[0];
                }
                else if (fbxModels.Count > 1)
                {
                    reason = "multiple FBX models exist in Assets (" + string.Join(", ", fbxModels.Take(20).ToArray()) + "); select one or specify a config";
                    return null;
                }
                else
                {
                    reason = "no FBX model found under Assets";
                    return null;
                }
            }

            if (!fbxPath.StartsWith("Assets/", StringComparison.Ordinal) || AssetDatabase.LoadAssetAtPath<GameObject>(fbxPath) == null)
            {
                reason = "auto-detected FBX path is not a valid project asset: " + fbxPath;
                return null;
            }

            AvatarSetupConfig config = new AvatarSetupConfig();
            config.Normalize();
            config.source_fbx_path = AvatarSetupConfig.NormalizeAssetPath(fbxPath);
            config.target.prefab_path = string.IsNullOrEmpty(prefabPath) ? "" : AvatarSetupConfig.NormalizeAssetPath(prefabPath);
            config.target.auto_locate_prefab = string.IsNullOrEmpty(config.target.prefab_path);
            config.target.create_prefab_if_missing = string.IsNullOrEmpty(config.target.prefab_path);
            config.run.mode = "All";
            config.run.dry_run = false;
            config.run.require_vrchat_sdk = false;
            config.run.report_path = "";
            return config;
        }

        private static string NormalizeSelectedAssetPath(string projectRoot, string raw, string extension)
        {
            if (string.IsNullOrEmpty(raw)) return "";
            string value = raw.Trim().Replace('\\', '/');
            if (!value.StartsWith("Assets/", StringComparison.Ordinal))
            {
                if (Path.IsPathRooted(value))
                {
                    string full = Path.GetFullPath(value);
                    string rootFull = Path.GetFullPath(projectRoot).Replace('\\', '/').TrimEnd('/') + "/";
                    string normalizedFull = full.Replace('\\', '/');
                    if (normalizedFull.StartsWith(rootFull, StringComparison.OrdinalIgnoreCase))
                        value = normalizedFull.Substring(rootFull.Length);
                }
                else
                {
                    value = value.TrimStart('.', '/');
                }
            }
            value = value.TrimStart('/');
            if (!value.StartsWith("Assets/", StringComparison.Ordinal))
            {
                value = "Assets/" + value;
            }
            if (!value.EndsWith(extension, StringComparison.OrdinalIgnoreCase)) value += extension;
            return AvatarSetupConfig.NormalizeAssetPath(value);
        }

        internal static string FindSingleFbxDependency(string prefabPath, out string reason)
        {
            reason = "";
            if (string.IsNullOrEmpty(prefabPath)) return "";
            string[] deps = AssetDatabase.GetDependencies(prefabPath, true);
            List<string> fbx = new List<string>();
            foreach (string dep in deps)
            {
                if (!string.IsNullOrEmpty(dep) && dep.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase))
                    fbx.Add(dep.Replace('\\', '/'));
            }
            fbx.Sort(StringComparer.Ordinal);
            fbx = fbx.Distinct().ToList();
            if (fbx.Count == 1) return fbx[0];
            if (fbx.Count == 0) reason = "prefab " + prefabPath + " has no FBX dependency";
            else reason = "prefab " + prefabPath + " references multiple FBX models: " + string.Join(", ", fbx.ToArray());
            return "";
        }

        private static string ResolveProjectPath(string projectRoot, string value)
        {
            if (string.IsNullOrEmpty(value)) return value;
            if (Path.IsPathRooted(value)) return Path.GetFullPath(value);
            string cwdPath = Path.GetFullPath(value);
            if (File.Exists(cwdPath)) return cwdPath;
            return Path.GetFullPath(Path.Combine(projectRoot, value));
        }

        private static string NormalizeMode(string mode)
        {
            if (string.Equals(mode, "Humanoid", StringComparison.OrdinalIgnoreCase)) return "Humanoid";
            if (string.Equals(mode, "VRChat", StringComparison.OrdinalIgnoreCase)) return "VRChat";
            return "All";
        }

        private static string GetArg(params string[] names)
        {
            string[] args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length; i++)
            {
                foreach (string name in names)
                {
                    if (string.Equals(args[i], name, StringComparison.OrdinalIgnoreCase) && i + 1 < args.Length)
                    {
                        return args[i + 1];
                    }
                    string prefix = name + "=";
                    if (args[i].StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                        return args[i].Substring(prefix.Length);
                }
            }
            return "";
        }

        private static bool HasFlag(params string[] names)
        {
            string[] args = Environment.GetCommandLineArgs();
            foreach (string arg in args)
            {
                foreach (string name in names)
                {
                    if (string.Equals(arg, name, StringComparison.OrdinalIgnoreCase)) return true;
                }
            }
            return false;
        }

        private static string[] Append(string[] array, string value)
        {
            List<string> list = new List<string>();
            if (array != null) list.AddRange(array);
            if (!string.IsNullOrEmpty(value) && !list.Contains(value)) list.Add(value);
            return list.ToArray();
        }
    }
}
