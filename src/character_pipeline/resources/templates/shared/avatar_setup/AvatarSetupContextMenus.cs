using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace UnityAvatarSetup.Editor
{
    public static class AvatarSetupContextMenus
    {
        public const string SceneMenuPath = "Avatar Setup/Convert Selected Avatar(s)";
        public const string ProjectMenuPath = "Avatar Setup/Convert Selected Avatar Asset(s)";
        private const string ReportSubfolder = "Reports/avatar_setup/context_menu";

        private sealed class ResolvedContextConfig
        {
            public AvatarSetupConfig config;
            public string source = "temporary_in_memory";
            public string path = "";
            public bool temporary = true;
        }

        // ------------------------------------------------------------------
        // Menu items + validation

        [MenuItem(SceneMenuPath, false, 0)]
        public static void ConvertSelectedSceneAvatars()
        {
            RunHierarchyConversion();
        }

        [MenuItem(SceneMenuPath, true)]
        public static bool ValidateConvertSelectedSceneAvatars()
        {
            UnityEngine.Object[] selection = Selection.objects;
            if (selection == null || selection.Length == 0) return false;
            foreach (UnityEngine.Object obj in selection)
            {
                GameObject go = obj as GameObject;
                if (go == null || EditorUtility.IsPersistent(go) || !go.scene.IsValid()) continue;
                string kind;
                string error;
                if (ResolveSceneAvatarRootForSelection(go, out kind, out error) != null) return true;
            }
            return false;
        }

        [MenuItem(ProjectMenuPath, false, 1)]
        public static void ConvertSelectedProjectAssets()
        {
            RunProjectConversion();
        }

        [MenuItem(ProjectMenuPath, true)]
        public static bool ValidateConvertSelectedProjectAssets()
        {
            UnityEngine.Object[] selection = Selection.objects;
            if (selection == null || selection.Length == 0) return false;
            foreach (UnityEngine.Object obj in selection)
            {
                if (IsSupportedProjectAsset(obj)) return true;
            }
            return false;
        }

        // ------------------------------------------------------------------
        // Hierarchy / scene workflow

        private static void RunHierarchyConversion()
        {
            string projectRoot = Path.GetDirectoryName(Application.dataPath);
            string reportsDir = EnsureReportDirectory(projectRoot);
            UnityEngine.Object[] objects = Selection.objects ?? new UnityEngine.Object[0];
            List<AvatarSetupContextEntryReport> entries = new List<AvatarSetupContextEntryReport>();
            HashSet<int> processedRoots = new HashSet<int>();
            List<string> selectionKeys = new List<string>();
            int selectedObjects = 0;
            int duplicateSelections = 0;

            Undo.IncrementCurrentGroup();
            int undoGroup = Undo.GetCurrentGroup();
            Undo.SetCurrentGroupName("Avatar Setup: Convert Selected Avatar(s)");
            try
            {
                for (int i = 0; i < objects.Length; i++)
                {
                    selectedObjects++;
                    UnityEngine.Object obj = objects[i];
                    GameObject selected = obj as GameObject;
                    if (selected == null || EditorUtility.IsPersistent(selected) || !selected.scene.IsValid())
                    {
                        AvatarSetupContextEntryReport invalid = CreateEntry("HIERARCHY", obj != null ? obj.name : "<null>",
                            obj != null ? AssetDatabase.GetAssetPath(obj) : "", "INVALID_SELECTION");
                        invalid.errors = new[] { "Selected object is not a scene GameObject; select an avatar GameObject in the Hierarchy window." };
                        invalid.humanoid_status = AvatarSetupStatus.Skipped;
                        invalid.vrchat_status = AvatarSetupStatus.Skipped;
                        invalid.final_status = AvatarSetupStatus.Failed;
                        string invalidObjectKey = "hierarchy-invalid|" + invalid.selected_object_name + "|" + (obj != null ? obj.GetType().Name : "null") + "|" + i;
                        selectionKeys.Add(invalidObjectKey);
                        WriteEntryReport(invalid, reportsDir, "hierarchy_invalid", invalid.selected_object_name, invalidObjectKey);
                        entries.Add(invalid);
                        continue;
                    }

                    string selectedPath = GetHierarchyPath(selected.transform);
                    string resolutionKind;
                    string resolveError;
                    GameObject root = ResolveSceneAvatarRootForSelection(selected, out resolutionKind, out resolveError);
                    if (root == null)
                    {
                        AvatarSetupContextEntryReport invalid = CreateEntry("HIERARCHY", selected.name, selectedPath, "INVALID_SELECTION");
                        invalid.errors = new[] { resolveError };
                        invalid.humanoid_status = AvatarSetupStatus.Skipped;
                        invalid.vrchat_status = AvatarSetupStatus.Skipped;
                        invalid.final_status = resolveError != null && resolveError.IndexOf("Ambiguous", StringComparison.OrdinalIgnoreCase) >= 0
                            ? AvatarSetupStatus.RequiresReview : AvatarSetupStatus.Failed;
                        string invalidRootKey = "hierarchy-invalid|" + GetSceneLabel(selected) + "|" + selectedPath + "|" + i;
                        selectionKeys.Add(invalidRootKey);
                        WriteEntryReport(invalid, reportsDir, "hierarchy_invalid", selected.name, invalidRootKey);
                        entries.Add(invalid);
                        continue;
                    }

                    if (!processedRoots.Add(root.GetInstanceID()))
                    {
                        duplicateSelections++;
                        continue;
                    }

                    string classification = PrefabUtility.IsPartOfPrefabInstance(root) ? "PREFAB_INSTANCE" : "SCENE_OBJECT";
                    AvatarSetupContextEntryReport entry = CreateEntry("HIERARCHY", selected.name, selectedPath, classification);
                    entry.resolved_avatar_root = root.name;
                    entry.resolved_avatar_root_path = GetHierarchyPath(root.transform);
                    entry.scene_path = GetSceneLabel(root);
                    entry.prefab_instance_preserved = PrefabUtility.IsPartOfPrefabInstance(root);
                    entry.prefab_contents_unloaded = true;
                    string key = "hierarchy|" + GetSceneLabel(root) + "|" + entry.resolved_avatar_root_path;
                    selectionKeys.Add(key);

                    UpdateProgress(entries.Count, objects.Length, root.name, "Preparing", objects.Length > 1);
                    try
                    {
                        ProcessHierarchyEntry(entry, root, projectRoot, reportsDir, key, entries.Count, objects.Length);
                    }
                    catch (Exception ex)
                    {
                        entry.errors = Append(entry.errors, "Unhandled context-menu exception: " + ex.Message);
                        entry.final_status = AvatarSetupStatus.Failed;
                        if (entry.underlying_report == null) entry.underlying_report = new AvatarSetupReport();
                        entry.underlying_report.overall_status = entry.final_status;
                        entry.underlying_report.errors = Append(entry.underlying_report.errors, ex.Message);
                        entry.underlying_report.FreezeChecks();
                        WriteEntryReportIfNeeded(entry, reportsDir, "hierarchy", root.name, key);
                    }
                    entries.Add(entry);
                    UpdateProgress(entries.Count, objects.Length, root.name, "Done", objects.Length > 1);
                }
            }
            finally
            {
                Undo.CollapseUndoOperations(undoGroup);
                EditorUtility.ClearProgressBar();
            }

            AvatarSetupContextAggregateReport aggregate = BuildAggregate("HIERARCHY", entries, selectedObjects, duplicateSelections, reportsDir, selectionKeys);
            WriteAggregateReport(aggregate, reportsDir);
            AvatarSetupContextResultWindow.Show(aggregate);
        }

        private static void ProcessHierarchyEntry(AvatarSetupContextEntryReport entry, GameObject root, string projectRoot, string reportsDir, string key, int completed, int total)
        {
            AvatarSetupReport underlying = new AvatarSetupReport();
            entry.underlying_report = underlying;
            underlying.unity_version = Application.unityVersion;
            underlying.mode = "All";
            entry.unity_version = Application.unityVersion;

            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();
            List<string> modifiedAssets = new List<string>();

            Animator animator = root.GetComponent<Animator>();
            if (animator == null)
            {
                errors.Add("Resolved avatar root has no Animator.");
                entry.errors = errors.ToArray();
                entry.humanoid_status = AvatarSetupStatus.Failed;
                entry.vrchat_status = AvatarSetupStatus.Skipped;
                entry.final_status = AvatarSetupStatus.Failed;
                underlying.overall_status = entry.final_status;
                underlying.FreezeChecks();
                WriteEntryReport(entry, reportsDir, "hierarchy", root.name, key);
                return;
            }

            string prefabAssetPath = PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(root);
            if (!string.IsNullOrEmpty(prefabAssetPath)) prefabAssetPath = prefabAssetPath.Replace('\\', '/');
            string sourceFbx = ResolveSourceFbxForScene(root, animator, prefabAssetPath, warnings, out string fbxReason);
            if (string.IsNullOrEmpty(sourceFbx) && !string.IsNullOrEmpty(fbxReason)) warnings.Add(fbxReason);
            entry.source_fbx_path = sourceFbx;
            entry.target_prefab_path = !string.IsNullOrEmpty(prefabAssetPath) && prefabAssetPath.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase) ? prefabAssetPath : "";
            entry.selection_kind = PrefabUtility.IsPartOfPrefabInstance(root) ? "PREFAB_INSTANCE" : "SCENE_OBJECT";
            entry.asset_classification = entry.selection_kind;

            string configError;
            ResolvedContextConfig resolved = ResolveContextConfig(projectRoot, prefabAssetPath, sourceFbx, entry.target_prefab_path,
                entry.selection_kind, out configError);
            if (resolved == null)
            {
                errors.Add("Configuration resolution failed: " + configError);
                entry.errors = errors.ToArray();
                entry.humanoid_status = AvatarSetupStatus.Failed;
                entry.vrchat_status = AvatarSetupStatus.Skipped;
                entry.final_status = AvatarSetupStatus.Failed;
                underlying.errors = errors.ToArray();
                underlying.overall_status = entry.final_status;
                underlying.FreezeChecks();
                WriteEntryReport(entry, reportsDir, "hierarchy", root.name, key);
                return;
            }
            AvatarSetupConfig config = resolved.config;
            entry.config_source = resolved.source;
            entry.config_path = resolved.path;
            entry.config_temporary = resolved.temporary;
            bool dryRun = config.run.dry_run;
            entry.dry_run = dryRun;
            underlying.dry_run = dryRun;
            underlying.config_path = string.IsNullOrEmpty(resolved.path) ? "(temporary in-memory config)" : resolved.path;
            underlying.source_fbx_path = sourceFbx;
            underlying.target_prefab_path = entry.target_prefab_path;
            config.run.mode = "All";

            UpdateProgress(completed, total, root.name, "Humanoid", total > 1);
            string humanoidStage;
            if (IsValidHumanoidAvatar(animator))
            {
                AvatarSetupHumanoidReport existingReport = new AvatarSetupHumanoidReport();
                HumanoidAvatarConfigurator.PopulateReportFromExistingAvatar(animator.avatar, existingReport, root.transform, sourceFbx);
                underlying.humanoid = existingReport;
                underlying.humanoid_status = existingReport.status;
                humanoidStage = MapHumanoidStage(existingReport, false);
                if (existingReport.requires_review) humanoidStage = AvatarSetupStatus.RequiresReview;
            }
            else if (string.IsNullOrEmpty(sourceFbx))
            {
                AvatarSetupHumanoidReport missing = new AvatarSetupHumanoidReport();
                missing.status = AvatarSetupStatus.Failed;
                missing.source_fbx_path = "";
                missing.errors = new[] { "Scene Animator has no valid Humanoid Avatar and no source FBX relationship could be resolved." };
                underlying.humanoid = missing;
                underlying.humanoid_status = AvatarSetupStatus.Failed;
                errors.Add(missing.errors[0]);
                humanoidStage = AvatarSetupStatus.Failed;
            }
            else
            {
                config.source_fbx_path = sourceFbx;
                AvatarSetupHumanoidReport hr = HumanoidAvatarConfigurator.Configure(config, underlying, dryRun);
                humanoidStage = MapHumanoidStage(hr, dryRun);
                if (!dryRun && (humanoidStage == AvatarSetupStatus.Passed || humanoidStage == AvatarSetupStatus.AlreadyConfigured))
                {
                    Avatar generated = HumanoidAvatarConfigurator.FindGeneratedAvatar(sourceFbx);
                    bool animatorNeedsAvatar = generated != null && generated.isHuman && generated.isValid &&
                                               (animator.avatar != generated || !IsValidHumanoidAvatar(animator));
                    if (animatorNeedsAvatar)
                    {
                        Undo.RecordObject(animator, "Assign generated Humanoid Avatar");
                        animator.avatar = generated;
                        if (PrefabUtility.IsPartOfPrefabInstance(animator))
                            PrefabUtility.RecordPrefabInstancePropertyModifications(animator);
                        EditorUtility.SetDirty(animator);
                        EditorUtility.SetDirty(root);
                        if (root.scene.IsValid()) EditorSceneManager.MarkSceneDirty(root.scene);
                        entry.scene_modified = true;
                        entry.scene_dirty_marked = true;
                        entry.undo_recorded = true;
                        AddDistinct(modifiedAssets, GetSceneLabel(root));
                        warnings.Add("Scene Animator.avatar was missing/invalid; assigned generated Humanoid Avatar as a scene override.");
                        if (humanoidStage == AvatarSetupStatus.AlreadyConfigured) humanoidStage = AvatarSetupStatus.Passed;
                    }
                    else if (generated == null && !IsValidHumanoidAvatar(animator))
                    {
                        errors.Add("Humanoid FBX configuration completed but no valid generated Avatar could be bound to the scene Animator.");
                        humanoidStage = AvatarSetupStatus.Failed;
                        underlying.humanoid.status = AvatarSetupStatus.Failed;
                    }
                }
            }
            if (underlying.humanoid != null && underlying.humanoid.mapping_written_to_importer && !string.IsNullOrEmpty(sourceFbx))
                AddDistinct(modifiedAssets, sourceFbx);
            entry.humanoid_status = humanoidStage;
            FillHumanoidSummary(entry, underlying.humanoid, animator);

            if (humanoidStage == AvatarSetupStatus.Failed || humanoidStage == AvatarSetupStatus.RequiresReview ||
                humanoidStage == AvatarSetupStatus.Skipped)
            {
                AvatarSetupVRChatReport skipped = new AvatarSetupVRChatReport();
                skipped.status = AvatarSetupStatus.Skipped;
                skipped.dry_run = dryRun;
                skipped.scene_object = true;
                skipped.descriptor_type = config.vrchat.descriptor_type_full_name;
                skipped.errors = new[] { "VRChat descriptor configuration skipped because Humanoid stage status=" + humanoidStage };
                underlying.vrchat = skipped;
                underlying.vrchat_status = AvatarSetupStatus.Skipped;
                entry.vrchat_status = AvatarSetupStatus.Skipped;
            }
            else
            {
                UpdateProgress(completed, total, root.name, "VRChat descriptor", total > 1);
                AvatarSetupVRChatReport vr = VRChatAvatarDescriptorConfigurator.ConfigureSceneObject(config, underlying, root, dryRun, false);
                entry.vrchat_status = MapVrchatStage(vr, dryRun);
                if (vr.scene_marked_dirty)
                {
                    entry.scene_dirty_marked = true;
                    entry.scene_modified = true;
                }
                if (vr.undo_recorded)
                {
                    entry.undo_recorded = true;
                    entry.scene_modified = true;
                }
                if (!dryRun && (vr.descriptor_created || vr.descriptor_updated || vr.view_position_written))
                {
                    entry.scene_modified = true;
                    entry.scene_dirty_marked = true;
                    entry.undo_recorded = true;
                    AddDistinct(modifiedAssets, GetSceneLabel(root));
                }
            }

            entry.modified_assets = modifiedAssets.ToArray();
            entry.source_prefab_modified = false;
            entry.prefab_instance_preserved = PrefabUtility.IsPartOfPrefabInstance(root);
            bool importerModified = underlying.humanoid != null && underlying.humanoid.mapping_written_to_importer;
            entry.change_scope = CombineChangeScope(
                importerModified ? "MODEL_IMPORTER" : "",
                entry.scene_modified ? (entry.selection_kind == "PREFAB_INSTANCE" ? "SCENE_PREFAB_INSTANCE_OVERRIDES" : "SCENE_OBJECT") : "");
            entry.final_status = ComputeContextFinalStatus(entry.humanoid_status, entry.vrchat_status, dryRun, errors.Count > 0);
            FillVrchatSummary(entry, underlying.vrchat);
            CopyMessages(entry, underlying, warnings, errors);
            underlying.overall_status = entry.final_status;
            underlying.FreezeChecks();
            WriteEntryReport(entry, reportsDir, "hierarchy", root.name, key);
        }

        // ------------------------------------------------------------------
        // Project window / Content Browser workflow

        private static void RunProjectConversion()
        {
            string projectRoot = Path.GetDirectoryName(Application.dataPath);
            string reportsDir = EnsureReportDirectory(projectRoot);
            UnityEngine.Object[] objects = Selection.objects ?? new UnityEngine.Object[0];
            List<AvatarSetupContextEntryReport> entries = new List<AvatarSetupContextEntryReport>();
            HashSet<string> processedAssets = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            List<string> selectionKeys = new List<string>();
            int selectedObjects = 0;
            int duplicateSelections = 0;

            try
            {
                for (int i = 0; i < objects.Length; i++)
                {
                    selectedObjects++;
                    UnityEngine.Object obj = objects[i];
                    string assetPath = obj != null ? AssetDatabase.GetAssetPath(obj) : "";
                    assetPath = string.IsNullOrEmpty(assetPath) ? "" : assetPath.Replace('\\', '/');
                    string kind = ClassifyProjectAsset(obj, assetPath);
                    if (kind == "")
                    {
                        AvatarSetupContextEntryReport rejected = CreateEntry("PROJECT", obj != null ? obj.name : "<null>", assetPath, "UNSUPPORTED_ASSET");
                        rejected.errors = new[] { "Unsupported project asset type. Only FBX Model assets and existing avatar prefab assets are supported." };
                        rejected.humanoid_status = AvatarSetupStatus.Skipped;
                        rejected.vrchat_status = AvatarSetupStatus.Skipped;
                        rejected.final_status = AvatarSetupStatus.Skipped;
                        string unsupportedKey = "project-unsupported|" + assetPath + "|" + (obj != null ? obj.GetType().Name : "null") + "|" + i;
                        selectionKeys.Add(unsupportedKey);
                        WriteEntryReport(rejected, reportsDir, "project_unsupported", obj != null ? obj.name : "null", unsupportedKey);
                        entries.Add(rejected);
                        continue;
                    }
                    if (!processedAssets.Add(assetPath))
                    {
                        duplicateSelections++;
                        continue;
                    }
                    AvatarSetupContextEntryReport entry = CreateEntry("PROJECT", obj.name, assetPath, kind);
                    entry.asset_classification = kind;
                    entry.prefab_instance_preserved = false;
                    string key = "project|" + assetPath;
                    selectionKeys.Add(key);
                    UpdateProgress(entries.Count, objects.Length, obj.name, "Preparing", objects.Length > 1);
                    try
                    {
                        if (kind == "FBX_ASSET")
                            ProcessFbxAssetEntry(entry, assetPath, projectRoot, reportsDir, key, entries.Count, objects.Length);
                        else
                            ProcessPrefabAssetEntry(entry, assetPath, projectRoot, reportsDir, key, entries.Count, objects.Length);
                    }
                    catch (Exception ex)
                    {
                        entry.errors = Append(entry.errors, "Unhandled context-menu exception: " + ex.Message);
                        entry.final_status = AvatarSetupStatus.Failed;
                        if (entry.underlying_report == null) entry.underlying_report = new AvatarSetupReport();
                        entry.underlying_report.overall_status = entry.final_status;
                        entry.underlying_report.errors = Append(entry.underlying_report.errors, ex.Message);
                        entry.underlying_report.FreezeChecks();
                        WriteEntryReportIfNeeded(entry, reportsDir, "project", obj.name, key);
                    }
                    entries.Add(entry);
                    UpdateProgress(entries.Count, objects.Length, obj.name, "Done", objects.Length > 1);
                }
            }
            finally
            {
                EditorUtility.ClearProgressBar();
            }

            AvatarSetupContextAggregateReport aggregate = BuildAggregate("PROJECT", entries, selectedObjects, duplicateSelections, reportsDir, selectionKeys);
            WriteAggregateReport(aggregate, reportsDir);
            AvatarSetupContextResultWindow.Show(aggregate);
        }

        private static void ProcessFbxAssetEntry(AvatarSetupContextEntryReport entry, string fbxPath, string projectRoot, string reportsDir, string key, int completed, int total)
        {
            AvatarSetupReport underlying = new AvatarSetupReport();
            entry.underlying_report = underlying;
            underlying.unity_version = Application.unityVersion;
            underlying.mode = "All";
            entry.unity_version = Application.unityVersion;
            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();
            List<string> modifiedAssets = new List<string>();

            entry.source_fbx_path = fbxPath;
            entry.selection_kind = "FBX_ASSET";
            entry.asset_classification = "FBX_ASSET";

            string configError;
            ResolvedContextConfig resolved = ResolveContextConfig(projectRoot, fbxPath, fbxPath, "", "FBX_ASSET", out configError);
            if (resolved == null)
            {
                errors.Add("Configuration resolution failed: " + configError);
                entry.errors = errors.ToArray();
                entry.humanoid_status = AvatarSetupStatus.Failed;
                entry.vrchat_status = AvatarSetupStatus.Skipped;
                entry.final_status = AvatarSetupStatus.Failed;
                underlying.errors = errors.ToArray();
                underlying.overall_status = entry.final_status;
                underlying.FreezeChecks();
                WriteEntryReport(entry, reportsDir, "project", entry.selected_object_name, key);
                return;
            }
            AvatarSetupConfig config = resolved.config;
            config.source_fbx_path = fbxPath;
            entry.config_source = resolved.source;
            entry.config_path = resolved.path;
            entry.config_temporary = resolved.temporary;
            bool dryRun = config.run.dry_run;
            entry.dry_run = dryRun;
            underlying.dry_run = dryRun;
            underlying.config_path = string.IsNullOrEmpty(resolved.path) ? "(temporary in-memory config)" : resolved.path;
            underlying.source_fbx_path = fbxPath;
            config.run.mode = "All";

            string rootPreflightError;
            bool rootPreflightRequiresReview;
            if (!VRChatAvatarDescriptorConfigurator.PreflightPrefabRootStructure(config, out rootPreflightError, out rootPreflightRequiresReview))
            {
                errors.Add(rootPreflightError);
                AvatarSetupHumanoidReport skippedHumanoid = new AvatarSetupHumanoidReport();
                skippedHumanoid.status = AvatarSetupStatus.Skipped;
                skippedHumanoid.source_fbx_path = fbxPath;
                skippedHumanoid.errors = new[] { "Humanoid stage skipped because prefab avatar root preflight failed: " + rootPreflightError };
                underlying.humanoid = skippedHumanoid;
                underlying.humanoid_status = AvatarSetupStatus.Skipped;
                entry.humanoid_status = AvatarSetupStatus.Skipped;
                AvatarSetupVRChatReport skippedVrchat = new AvatarSetupVRChatReport();
                skippedVrchat.status = AvatarSetupStatus.Skipped;
                skippedVrchat.dry_run = dryRun;
                skippedVrchat.descriptor_type = config.vrchat.descriptor_type_full_name;
                skippedVrchat.errors = new[] { "VRChat descriptor configuration skipped because prefab avatar root preflight failed: " + rootPreflightError };
                underlying.vrchat = skippedVrchat;
                underlying.vrchat_status = AvatarSetupStatus.Skipped;
                entry.vrchat_status = AvatarSetupStatus.Skipped;
                entry.final_status = rootPreflightRequiresReview ? AvatarSetupStatus.RequiresReview : AvatarSetupStatus.Failed;
                FillVrchatSummary(entry, skippedVrchat);
                CopyMessages(entry, underlying, warnings, errors);
                underlying.overall_status = entry.final_status;
                underlying.errors = errors.ToArray();
                underlying.FreezeChecks();
                WriteEntryReport(entry, reportsDir, "project", entry.selected_object_name, key);
                return;
            }

            UpdateProgress(completed, total, entry.selected_object_name, "Humanoid", total > 1);
            AvatarSetupHumanoidReport hr = HumanoidAvatarConfigurator.Configure(config, underlying, dryRun);
            string humanoidStage = MapHumanoidStage(hr, dryRun);
            entry.humanoid_status = humanoidStage;
            if (hr != null && hr.mapping_written_to_importer) AddDistinct(modifiedAssets, fbxPath);
            FillHumanoidSummary(entry, hr, null);

            if (humanoidStage == AvatarSetupStatus.Failed || humanoidStage == AvatarSetupStatus.RequiresReview ||
                humanoidStage == AvatarSetupStatus.Skipped)
            {
                AvatarSetupVRChatReport skipped = new AvatarSetupVRChatReport();
                skipped.status = AvatarSetupStatus.Skipped;
                skipped.dry_run = dryRun;
                skipped.descriptor_type = config.vrchat.descriptor_type_full_name;
                skipped.errors = new[] { "VRChat descriptor configuration skipped because Humanoid stage status=" + humanoidStage };
                underlying.vrchat = skipped;
                underlying.vrchat_status = AvatarSetupStatus.Skipped;
                entry.vrchat_status = AvatarSetupStatus.Skipped;
            }
            else
            {
                UpdateProgress(completed, total, entry.selected_object_name, "VRChat descriptor", total > 1);
                AvatarSetupVRChatReport vr = VRChatAvatarDescriptorConfigurator.Configure(config, underlying, dryRun, false);
                entry.vrchat_status = MapVrchatStage(vr, dryRun);
                if (!string.IsNullOrEmpty(vr.prefab_path))
                {
                    entry.target_prefab_path = vr.prefab_path;
                    underlying.target_prefab_path = vr.prefab_path;
                }
                bool prefabCreated = vr.prefab_resolution != null && vr.prefab_resolution.IndexOf("+created_from_fbx", StringComparison.OrdinalIgnoreCase) >= 0;
                if (!dryRun && (vr.descriptor_created || vr.descriptor_updated || prefabCreated) && !string.IsNullOrEmpty(vr.prefab_path))
                {
                    AddDistinct(modifiedAssets, vr.prefab_path);
                    entry.source_prefab_modified = true;
                }
                entry.prefab_contents_unloaded = true;
            }

            entry.modified_assets = modifiedAssets.ToArray();
            entry.change_scope = CombineChangeScope(
                entry.humanoid_status != AvatarSetupStatus.AlreadyConfigured && hr != null && hr.mapping_written_to_importer ? "MODEL_IMPORTER" : "",
                entry.source_prefab_modified ? "PREFAB_ASSET" : "");
            entry.final_status = ComputeContextFinalStatus(entry.humanoid_status, entry.vrchat_status, dryRun, errors.Count > 0);
            FillVrchatSummary(entry, underlying.vrchat);
            CopyMessages(entry, underlying, warnings, errors);
            underlying.overall_status = entry.final_status;
            underlying.FreezeChecks();
            WriteEntryReport(entry, reportsDir, "project", entry.selected_object_name, key);
        }

        private static void ProcessPrefabAssetEntry(AvatarSetupContextEntryReport entry, string prefabPath, string projectRoot, string reportsDir, string key, int completed, int total)
        {
            AvatarSetupReport underlying = new AvatarSetupReport();
            entry.underlying_report = underlying;
            underlying.unity_version = Application.unityVersion;
            underlying.mode = "All";
            entry.unity_version = Application.unityVersion;
            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();
            List<string> modifiedAssets = new List<string>();

            entry.target_prefab_path = prefabPath;
            entry.selection_kind = "PREFAB_ASSET";
            entry.asset_classification = "PREFAB_ASSET";
            entry.prefab_instance_preserved = false;

            string fbxReason;
            string sourceFbx = AvatarSetupAutomation.FindSingleFbxDependency(prefabPath, out fbxReason);
            if (!string.IsNullOrEmpty(fbxReason)) warnings.Add(fbxReason);
            entry.source_fbx_path = sourceFbx;

            string configError;
            ResolvedContextConfig resolved = ResolveContextConfig(projectRoot, prefabPath, sourceFbx, prefabPath, "PREFAB_ASSET", out configError);
            if (resolved == null)
            {
                errors.Add("Configuration resolution failed: " + configError);
                entry.errors = errors.ToArray();
                entry.humanoid_status = AvatarSetupStatus.Failed;
                entry.vrchat_status = AvatarSetupStatus.Skipped;
                entry.final_status = AvatarSetupStatus.Failed;
                underlying.errors = errors.ToArray();
                underlying.overall_status = entry.final_status;
                underlying.FreezeChecks();
                WriteEntryReport(entry, reportsDir, "project", entry.selected_object_name, key);
                return;
            }
            AvatarSetupConfig config = resolved.config;
            config.target.prefab_path = prefabPath;
            config.target.auto_locate_prefab = false;
            config.target.create_prefab_if_missing = false;
            entry.config_source = resolved.source;
            entry.config_path = resolved.path;
            entry.config_temporary = resolved.temporary;
            bool dryRun = config.run.dry_run;
            entry.dry_run = dryRun;
            underlying.dry_run = dryRun;
            underlying.config_path = string.IsNullOrEmpty(resolved.path) ? "(temporary in-memory config)" : resolved.path;
            underlying.target_prefab_path = prefabPath;
            config.run.mode = "All";

            bool existingAvatarValid = false;
            AvatarSetupHumanoidReport existingAvatarReport = null;
            string avatarRootName = "";
            string avatarRootPath = "";
            bool prefabContentsUnloaded = false;
            string prefabRootError = "";
            bool prefabRootRequiresReview = false;
            GameObject prefabRoot = PrefabUtility.LoadPrefabContents(prefabPath);
            try
            {
                if (prefabRoot == null)
                {
                    errors.Add("PrefabUtility.LoadPrefabContents returned null for: " + prefabPath);
                }
                else
                {
                    VRChatAvatarDescriptorConfigurator.AvatarRootResolution rootResolution =
                        VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(prefabRoot, config, false);
                    GameObject avatarRoot = rootResolution.root;
                    if (avatarRoot == null)
                    {
                        prefabRootError = rootResolution.error;
                        prefabRootRequiresReview = rootResolution.requiresReview;
                        errors.Add(rootResolution.error);
                    }
                    else
                    {
                        avatarRootName = avatarRoot.name;
                        avatarRootPath = AvatarSetupTransformUtil.GetRelativePath(prefabRoot.transform, avatarRoot.transform);
                        List<string> inspectWarnings = new List<string>();
                        string resolvedFbx = ResolveSourceFbxForScene(avatarRoot, avatarRoot.GetComponent<Animator>(), prefabPath, inspectWarnings, out string inspectReason);
                        AddUnique(warnings, inspectWarnings);
                        if (!string.IsNullOrEmpty(resolvedFbx))
                        {
                            sourceFbx = resolvedFbx;
                            entry.source_fbx_path = sourceFbx;
                        }
                        else if (string.IsNullOrEmpty(sourceFbx) && string.IsNullOrEmpty(inspectReason))
                        {
                            inspectReason = fbxReason;
                        }
                        if (!string.IsNullOrEmpty(inspectReason) && string.IsNullOrEmpty(resolvedFbx)) warnings.Add(inspectReason);
                        Animator animator = avatarRoot.GetComponent<Animator>();
                        if (IsValidHumanoidAvatar(animator))
                        {
                            existingAvatarValid = true;
                            existingAvatarReport = new AvatarSetupHumanoidReport();
                            HumanoidAvatarConfigurator.PopulateReportFromExistingAvatar(animator.avatar, existingAvatarReport, avatarRoot.transform, sourceFbx);
                        }
                    }
                }
            }
            finally
            {
                if (prefabRoot != null) PrefabUtility.UnloadPrefabContents(prefabRoot);
                prefabContentsUnloaded = true;
            }
            entry.prefab_contents_unloaded = prefabContentsUnloaded;
            entry.resolved_avatar_root = avatarRootName;
            entry.resolved_avatar_root_path = avatarRootPath;
            underlying.source_fbx_path = sourceFbx;

            if (sourceFbx == "" && !string.IsNullOrEmpty(config.source_fbx_path) && File.Exists(Path.Combine(projectRoot, config.source_fbx_path.Replace('/', Path.DirectorySeparatorChar))))
            {
                sourceFbx = config.source_fbx_path;
                entry.source_fbx_path = sourceFbx;
                warnings.Add("Using source FBX from configuration because no single FBX dependency was resolved: " + sourceFbx);
            }

            if (!string.IsNullOrEmpty(prefabRootError))
            {
                AvatarSetupHumanoidReport skippedHumanoid = new AvatarSetupHumanoidReport();
                skippedHumanoid.status = AvatarSetupStatus.Skipped;
                skippedHumanoid.source_fbx_path = sourceFbx;
                skippedHumanoid.errors = new[] { "Humanoid stage skipped because prefab avatar root resolution failed: " + prefabRootError };
                underlying.humanoid = skippedHumanoid;
                underlying.humanoid_status = AvatarSetupStatus.Skipped;
                entry.humanoid_status = AvatarSetupStatus.Skipped;
                AvatarSetupVRChatReport skippedVrchat = new AvatarSetupVRChatReport();
                skippedVrchat.status = AvatarSetupStatus.Skipped;
                skippedVrchat.dry_run = dryRun;
                skippedVrchat.descriptor_type = config.vrchat.descriptor_type_full_name;
                skippedVrchat.errors = new[] { "VRChat descriptor configuration skipped because prefab avatar root resolution failed: " + prefabRootError };
                underlying.vrchat = skippedVrchat;
                underlying.vrchat_status = AvatarSetupStatus.Skipped;
                entry.vrchat_status = AvatarSetupStatus.Skipped;
                entry.final_status = prefabRootRequiresReview ? AvatarSetupStatus.RequiresReview : AvatarSetupStatus.Failed;
                CopyMessages(entry, underlying, warnings, errors);
                underlying.overall_status = entry.final_status;
                underlying.errors = errors.ToArray();
                underlying.FreezeChecks();
                WriteEntryReport(entry, reportsDir, "project", entry.selected_object_name, key);
                return;
            }

            UpdateProgress(completed, total, entry.selected_object_name, "Humanoid", total > 1);
            string humanoidStage;
            if (existingAvatarValid && existingAvatarReport != null)
            {
                underlying.humanoid = existingAvatarReport;
                underlying.humanoid_status = existingAvatarReport.status;
                humanoidStage = MapHumanoidStage(existingAvatarReport, false);
                if (existingAvatarReport.requires_review) humanoidStage = AvatarSetupStatus.RequiresReview;
            }
            else if (string.IsNullOrEmpty(sourceFbx))
            {
                AvatarSetupHumanoidReport missing = new AvatarSetupHumanoidReport();
                missing.status = AvatarSetupStatus.Failed;
                missing.errors = new[] { "Prefab Animator has no valid Humanoid Avatar and no single source FBX dependency could be resolved." };
                underlying.humanoid = missing;
                underlying.humanoid_status = AvatarSetupStatus.Failed;
                errors.Add(missing.errors[0]);
                humanoidStage = AvatarSetupStatus.Failed;
            }
            else
            {
                config.source_fbx_path = sourceFbx;
                AvatarSetupHumanoidReport configuredHr = HumanoidAvatarConfigurator.Configure(config, underlying, dryRun);
                humanoidStage = MapHumanoidStage(configuredHr, dryRun);
                if (configuredHr != null && configuredHr.mapping_written_to_importer) AddDistinct(modifiedAssets, sourceFbx);
                if (!dryRun && (humanoidStage == AvatarSetupStatus.Passed || humanoidStage == AvatarSetupStatus.AlreadyConfigured))
                {
                    // Re-open prefab contents only to verify whether the regenerated FBX Avatar is present on its intended Animator.
                    GameObject verifyRoot = PrefabUtility.LoadPrefabContents(prefabPath);
                    try
                    {
                        if (verifyRoot != null)
                        {
                            VRChatAvatarDescriptorConfigurator.AvatarRootResolution verifyResolution =
                                VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(verifyRoot, config, true);
                            Animator verifyAnimator = verifyResolution.root != null ? verifyResolution.root.GetComponent<Animator>() : null;
                            if (verifyAnimator != null && verifyAnimator.avatar != null && verifyAnimator.avatar.isHuman && verifyAnimator.avatar.isValid)
                            {
                                existingAvatarValid = true;
                            }
                        }
                    }
                    finally
                    {
                        if (verifyRoot != null) PrefabUtility.UnloadPrefabContents(verifyRoot);
                        prefabContentsUnloaded = true;
                    }
                    if (!existingAvatarValid && !dryRun)
                    {
                        warnings.Add("Generated FBX Humanoid Avatar was not yet visible on the prefab Animator during context validation; VRChat stage will validate the current prefab state.");
                    }
                }
            }
            entry.humanoid_status = humanoidStage;
            FillHumanoidSummary(entry, underlying.humanoid, null);

            if (humanoidStage == AvatarSetupStatus.Failed || humanoidStage == AvatarSetupStatus.RequiresReview ||
                humanoidStage == AvatarSetupStatus.Skipped)
            {
                AvatarSetupVRChatReport skipped = new AvatarSetupVRChatReport();
                skipped.status = AvatarSetupStatus.Skipped;
                skipped.dry_run = dryRun;
                skipped.descriptor_type = config.vrchat.descriptor_type_full_name;
                skipped.errors = new[] { "VRChat descriptor configuration skipped because Humanoid stage status=" + humanoidStage };
                underlying.vrchat = skipped;
                underlying.vrchat_status = AvatarSetupStatus.Skipped;
                entry.vrchat_status = AvatarSetupStatus.Skipped;
            }
            else
            {
                UpdateProgress(completed, total, entry.selected_object_name, "VRChat descriptor", total > 1);
                AvatarSetupVRChatReport vr = VRChatAvatarDescriptorConfigurator.Configure(config, underlying, dryRun, false);
                entry.vrchat_status = MapVrchatStage(vr, dryRun);
                entry.prefab_contents_unloaded = prefabContentsUnloaded;
                if (!dryRun && (vr.descriptor_created || vr.descriptor_updated || vr.view_position_written))
                {
                    AddDistinct(modifiedAssets, prefabPath);
                    entry.source_prefab_modified = true;
                }
            }

            entry.modified_assets = modifiedAssets.ToArray();
            bool prefabImporterModified = underlying.humanoid != null && underlying.humanoid.mapping_written_to_importer;
            entry.change_scope = CombineChangeScope(
                prefabImporterModified ? "MODEL_IMPORTER" : "",
                entry.source_prefab_modified ? "PREFAB_ASSET" : "");
            entry.final_status = ComputeContextFinalStatus(entry.humanoid_status, entry.vrchat_status, dryRun, errors.Count > 0);
            FillVrchatSummary(entry, underlying.vrchat);
            CopyMessages(entry, underlying, warnings, errors);
            underlying.overall_status = entry.final_status;
            underlying.FreezeChecks();
            WriteEntryReport(entry, reportsDir, "project", entry.selected_object_name, key);
        }

        // ------------------------------------------------------------------
        // Selection / classification helpers

        internal static GameObject ResolveSceneAvatarRootForSelection(GameObject selected, out string resolutionKind, out string error)
        {
            resolutionKind = "";
            error = "";
            if (selected == null)
            {
                resolutionKind = "invalid_null";
                error = "Selected GameObject is null.";
                return null;
            }
            if (selected.GetComponent<Animator>() != null)
            {
                resolutionKind = "selected_root_has_animator";
                return selected;
            }
            List<GameObject> ancestorAnimators = new List<GameObject>();
            Transform current = selected.transform.parent;
            while (current != null)
            {
                if (current.GetComponent<Animator>() != null) ancestorAnimators.Add(current.gameObject);
                current = current.parent;
            }
            if (ancestorAnimators.Count == 1)
            {
                resolutionKind = "unique_nearest_ancestor_animator";
                return ancestorAnimators[0];
            }
            if (ancestorAnimators.Count == 0)
            {
                resolutionKind = "invalid_no_animator";
                error = "No Animator was found on the selected GameObject or any ancestor; cannot resolve an avatar root for '" + selected.name + "'.";
                return null;
            }
            resolutionKind = "ambiguous_multiple_ancestor_animators";
            error = "Ambiguous avatar root for '" + selected.name + "': multiple ancestor Animators found (" +
                    string.Join(", ", ancestorAnimators.Select(a => GetHierarchyPath(a.transform)).ToArray()) +
                    "). Select the intended avatar root explicitly.";
            return null;
        }

        private static bool IsSupportedProjectAsset(UnityEngine.Object obj)
        {
            if (obj == null) return false;
            string path = AssetDatabase.GetAssetPath(obj);
            return ClassifyProjectAsset(obj, path) != "";
        }

        private static string ClassifyProjectAsset(UnityEngine.Object obj, string assetPath)
        {
            if (obj == null || string.IsNullOrEmpty(assetPath)) return "";
            if (!(obj is GameObject) || !AssetDatabase.IsMainAsset(obj)) return "";
            string normalized = assetPath.Replace('\\', '/');
            if (normalized.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase))
            {
                return AssetImporter.GetAtPath(normalized) is ModelImporter ? "FBX_ASSET" : "";
            }
            if (normalized.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase))
            {
                return AssetDatabase.LoadAssetAtPath<GameObject>(normalized) != null ? "PREFAB_ASSET" : "";
            }
            return "";
        }

        private static string ResolveSourceFbxForScene(GameObject root, Animator animator, string prefabAssetPath, List<string> warnings, out string reason)
        {
            reason = "";
            List<string> candidates = new List<string>();
            if (animator != null && animator.avatar != null)
            {
                string avatarPath = AssetDatabase.GetAssetPath(animator.avatar);
                if (!string.IsNullOrEmpty(avatarPath) && avatarPath.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase))
                    AddDistinct(candidates, avatarPath.Replace('\\', '/'));
            }
            if (root != null)
            {
                foreach (Renderer renderer in root.GetComponentsInChildren<Renderer>(true))
                {
                    Mesh mesh = null;
                    SkinnedMeshRenderer skinned = renderer as SkinnedMeshRenderer;
                    if (skinned != null) mesh = skinned.sharedMesh;
                    else
                    {
                        MeshFilter filter = renderer.GetComponent<MeshFilter>();
                        if (filter != null) mesh = filter.sharedMesh;
                    }
                    if (mesh == null) continue;
                    string meshPath = AssetDatabase.GetAssetPath(mesh);
                    if (!string.IsNullOrEmpty(meshPath) && meshPath.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase))
                        AddDistinct(candidates, meshPath.Replace('\\', '/'));
                }
            }
            if (!string.IsNullOrEmpty(prefabAssetPath))
            {
                string normalized = prefabAssetPath.Replace('\\', '/');
                if (normalized.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase))
                {
                    AddDistinct(candidates, normalized);
                }
                else if (normalized.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase))
                {
                    string depReason;
                    string dependencyFbx = AvatarSetupAutomation.FindSingleFbxDependency(normalized, out depReason);
                    if (!string.IsNullOrEmpty(dependencyFbx)) AddDistinct(candidates, dependencyFbx);
                    else if (!string.IsNullOrEmpty(depReason)) warnings.Add(depReason);
                }
            }
            candidates.Sort(StringComparer.Ordinal);
            if (candidates.Count == 1)
            {
                reason = "";
                return candidates[0];
            }
            if (candidates.Count > 1)
            {
                reason = "Multiple source FBX candidates resolved for avatar hierarchy: " + string.Join(", ", candidates.ToArray());
                warnings.Add(reason);
                return "";
            }
            reason = "No source FBX relationship could be resolved from Animator Avatar, mesh assets, or prefab dependencies.";
            return "";
        }

        // ------------------------------------------------------------------
        // Configuration resolution (never writes persistent config files)

        private static ResolvedContextConfig ResolveContextConfig(string projectRoot, string associationAssetPath, string sourceFbxPath,
            string targetPrefabPath, string selectionKind, out string error)
        {
            error = "";
            if (!string.IsNullOrEmpty(associationAssetPath) && associationAssetPath.StartsWith("Assets/", StringComparison.Ordinal))
            {
                string basePath = Path.Combine(projectRoot, associationAssetPath.Replace('/', Path.DirectorySeparatorChar));
                string directory = Path.GetDirectoryName(basePath);
                string baseName = Path.GetFileNameWithoutExtension(basePath);
                List<string> sidecars = new List<string>();
                AddIfFile(sidecars, Path.Combine(directory, baseName + ".avatar_setup.json"));
                AddIfFile(sidecars, Path.Combine(directory, baseName + ".AvatarSetupConfig.json"));
                foreach (string sidecar in sidecars)
                {
                    try
                    {
                        AvatarSetupConfig sidecarConfig = AvatarSetupConfig.LoadFromFile(sidecar);
                        AdaptConfigForSelection(sidecarConfig, sourceFbxPath, targetPrefabPath, selectionKind, true);
                        return new ResolvedContextConfig { config = sidecarConfig, source = "associated_sidecar_config", path = sidecar, temporary = false };
                    }
                    catch (Exception ex)
                    {
                        error = "Associated config failed to load (" + sidecar + "): " + ex.Message;
                        return null;
                    }
                }
            }

            List<string> projectConfigs = DiscoverContextConfigFiles(projectRoot);
            foreach (string candidate in projectConfigs)
            {
                try
                {
                    AvatarSetupConfig candidateConfig = AvatarSetupConfig.LoadFromFile(candidate);
                    bool matchSource = !string.IsNullOrEmpty(sourceFbxPath) && PathEquals(candidateConfig.source_fbx_path, sourceFbxPath);
                    bool matchTarget = !string.IsNullOrEmpty(targetPrefabPath) && PathEquals(candidateConfig.target.prefab_path, targetPrefabPath);
                    if (matchSource || matchTarget)
                    {
                        AdaptConfigForSelection(candidateConfig, sourceFbxPath, targetPrefabPath, selectionKind, matchSource);
                        return new ResolvedContextConfig { config = candidateConfig, source = "associated_config_by_path", path = candidate, temporary = false };
                    }
                }
                catch
                {
                    // A different malformed config candidate should not block unless it is the project-level config chosen below.
                }
            }

            string projectConfigPath = "";
            string rootConfig = Path.Combine(projectRoot, "AvatarSetupConfig.json");
            if (File.Exists(rootConfig)) projectConfigPath = rootConfig;
            else
            {
                string assetsConfig = Path.Combine(projectRoot, "Assets", "AvatarSetupConfig.json");
                if (File.Exists(assetsConfig)) projectConfigPath = assetsConfig;
                else if (projectConfigs.Count > 0) projectConfigPath = projectConfigs[0];
            }
            if (!string.IsNullOrEmpty(projectConfigPath))
            {
                try
                {
                    AvatarSetupConfig projectConfig = AvatarSetupConfig.LoadFromFile(projectConfigPath);
                    AdaptConfigForSelection(projectConfig, sourceFbxPath, targetPrefabPath, selectionKind, false);
                    return new ResolvedContextConfig { config = projectConfig, source = "project_config", path = projectConfigPath, temporary = false };
                }
                catch (Exception ex)
                {
                    error = "Project-level config failed to load (" + projectConfigPath + "): " + ex.Message;
                    return null;
                }
            }

            AvatarSetupConfig temp = new AvatarSetupConfig();
            temp.Normalize();
            if (!string.IsNullOrEmpty(sourceFbxPath)) temp.source_fbx_path = sourceFbxPath;
            if (selectionKind == "PREFAB_ASSET" && !string.IsNullOrEmpty(targetPrefabPath))
            {
                temp.target.prefab_path = targetPrefabPath;
                temp.target.auto_locate_prefab = false;
                temp.target.create_prefab_if_missing = false;
            }
            else if (selectionKind == "FBX_ASSET")
            {
                temp.target.prefab_path = "";
                temp.target.auto_locate_prefab = true;
            }
            temp.run.mode = "All";
            temp.run.report_path = "";
            return new ResolvedContextConfig { config = temp, source = "temporary_in_memory", path = "", temporary = true };
        }

        private static void AdaptConfigForSelection(AvatarSetupConfig config, string sourceFbxPath, string targetPrefabPath,
            string selectionKind, bool keepTargetPrefab)
        {
            if (config == null) return;
            config.Normalize();
            if (!string.IsNullOrEmpty(sourceFbxPath)) config.source_fbx_path = sourceFbxPath;
            if (selectionKind == "PREFAB_ASSET" && !string.IsNullOrEmpty(targetPrefabPath))
            {
                config.target.prefab_path = targetPrefabPath;
                config.target.auto_locate_prefab = false;
                config.target.create_prefab_if_missing = false;
            }
            else if (selectionKind == "FBX_ASSET")
            {
                if (!keepTargetPrefab)
                {
                    config.target.prefab_path = "";
                    config.target.auto_locate_prefab = true;
                }
            }
            config.run.mode = "All";
            config.run.report_path = "";
        }

        private static List<string> DiscoverContextConfigFiles(string projectRoot)
        {
            List<string> files = new List<string>();
            AddIfFile(files, Path.Combine(projectRoot, "AvatarSetupConfig.json"));
            string assetsRoot = Path.Combine(projectRoot, "Assets");
            if (Directory.Exists(assetsRoot))
            {
                try
                {
                    foreach (string p in Directory.GetFiles(assetsRoot, "AvatarSetupConfig*.json", SearchOption.AllDirectories))
                        AddIfFile(files, p);
                    string toolConfigs = Path.Combine(assetsRoot, "unity_avatar_setup", "configs");
                    if (Directory.Exists(toolConfigs))
                    {
                        foreach (string p in Directory.GetFiles(toolConfigs, "*.json", SearchOption.TopDirectoryOnly))
                        {
                            string name = Path.GetFileName(p).ToLowerInvariant();
                            if (name == "avatar_setup.schema.json" || name.IndexOf("example", StringComparison.Ordinal) >= 0 ||
                                name.IndexOf("override", StringComparison.Ordinal) >= 0) continue;
                            AddIfFile(files, p);
                        }
                    }
                }
                catch
                {
                    // Discovery is best-effort; temporary in-memory config remains available.
                }
            }
            files.Sort(StringComparer.Ordinal);
            return files;
        }

        private static void AddIfFile(List<string> list, string path)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path)) return;
            string full = Path.GetFullPath(path);
            if (!list.Contains(full)) list.Add(full);
        }

        private static bool PathEquals(string a, string b)
        {
            if (string.IsNullOrEmpty(a) || string.IsNullOrEmpty(b)) return false;
            return string.Equals(a.Replace('\\', '/').Trim(), b.Replace('\\', '/').Trim(), StringComparison.OrdinalIgnoreCase);
        }

        // ------------------------------------------------------------------
        // Status mapping / report summaries

        internal static string MapHumanoidStage(AvatarSetupHumanoidReport hr, bool dryRun)
        {
            if (hr == null) return AvatarSetupStatus.Skipped;
            if (hr.requires_review || hr.status == AvatarSetupStatus.RequiresReview) return AvatarSetupStatus.RequiresReview;
            if (hr.status == AvatarSetupStatus.Failed) return AvatarSetupStatus.Failed;
            if (hr.status == AvatarSetupStatus.DryRun) return AvatarSetupStatus.DryRun;
            if (hr.preserved_existing_mapping && !hr.mapping_applied && !hr.mapping_written_to_importer)
                return AvatarSetupStatus.AlreadyConfigured;
            if (hr.status == AvatarSetupStatus.Passed) return AvatarSetupStatus.Passed;
            if (dryRun && hr.status == AvatarSetupStatus.NotTested) return AvatarSetupStatus.DryRun;
            return hr.status;
        }

        internal static string MapVrchatStage(AvatarSetupVRChatReport vr, bool dryRun)
        {
            if (vr == null) return AvatarSetupStatus.Skipped;
            if (vr.status == AvatarSetupStatus.Unavailable) return AvatarSetupStatus.Unavailable;
            if (vr.status == AvatarSetupStatus.DryRun) return AvatarSetupStatus.DryRun;
            if (vr.status == AvatarSetupStatus.RequiresReview) return AvatarSetupStatus.RequiresReview;
            if (vr.status == AvatarSetupStatus.Failed || vr.status == AvatarSetupStatus.Blocked) return AvatarSetupStatus.Failed;
            if (vr.status == AvatarSetupStatus.Passed)
            {
                if (vr.descriptor_created || vr.descriptor_updated || vr.view_position_written) return AvatarSetupStatus.Passed;
                if (vr.descriptor_view_preserved || vr.descriptor_existed_before) return AvatarSetupStatus.AlreadyConfigured;
                return AvatarSetupStatus.Passed;
            }
            if (vr.status == AvatarSetupStatus.Skipped) return AvatarSetupStatus.Skipped;
            return vr.status;
        }

        internal static string ComputeContextFinalStatus(string humanoid, string vrchat, bool dryRun, bool hasErrors)
        {
            if (hasErrors && humanoid != AvatarSetupStatus.RequiresReview && humanoid != AvatarSetupStatus.AlreadyConfigured)
            {
                // Entry-level errors can be non-blocking warnings; rely on stage statuses unless humanoid failed/skipped.
            }
            bool humanoidOk = humanoid == AvatarSetupStatus.Passed || humanoid == AvatarSetupStatus.AlreadyConfigured;
            bool vrchatOk = vrchat == AvatarSetupStatus.Passed || vrchat == AvatarSetupStatus.AlreadyConfigured;
            if (dryRun)
            {
                if (humanoid == AvatarSetupStatus.RequiresReview || vrchat == AvatarSetupStatus.RequiresReview) return AvatarSetupStatus.RequiresReview;
                if (humanoid == AvatarSetupStatus.Failed || vrchat == AvatarSetupStatus.Failed) return AvatarSetupStatus.Failed;
                if (humanoidOk && vrchatOk && humanoid == AvatarSetupStatus.AlreadyConfigured && vrchat == AvatarSetupStatus.AlreadyConfigured)
                    return AvatarSetupStatus.AlreadyConfigured;
                return AvatarSetupStatus.DryRun;
            }
            if (humanoid == AvatarSetupStatus.RequiresReview) return AvatarSetupStatus.RequiresReview;
            if (humanoid == AvatarSetupStatus.Failed || humanoid == AvatarSetupStatus.Skipped) return AvatarSetupStatus.Failed;
            if (humanoidOk && vrchatOk)
            {
                if (humanoid == AvatarSetupStatus.AlreadyConfigured && vrchat == AvatarSetupStatus.AlreadyConfigured)
                    return AvatarSetupStatus.AlreadyConfigured;
                return AvatarSetupStatus.Passed;
            }
            if (humanoidOk && vrchat == AvatarSetupStatus.RequiresReview) return AvatarSetupStatus.RequiresReview;
            if (humanoidOk) return AvatarSetupStatus.Partial;
            return AvatarSetupStatus.Failed;
        }

        private static void FillHumanoidSummary(AvatarSetupContextEntryReport entry, AvatarSetupHumanoidReport hr, Animator sceneAnimator)
        {
            if (hr != null)
            {
                entry.avatar_is_human = hr.avatar_is_human;
                entry.avatar_is_valid = hr.avatar_is_valid;
                entry.chest_status = hr.chest_status ?? "";
                entry.upper_chest_status = hr.upper_chest_status ?? "";
                entry.chest_source_path = hr.chest_source_path ?? "";
                entry.upper_chest_source_path = hr.upper_chest_source_path ?? "";
            }
            if (sceneAnimator != null && IsValidHumanoidAvatar(sceneAnimator))
            {
                entry.avatar_is_human = true;
                entry.avatar_is_valid = true;
                if (string.IsNullOrEmpty(entry.chest_status) || entry.chest_status == "NOT_AVAILABLE")
                    entry.chest_status = "EXISTING_SCENE_AVATAR";
            }
        }

        private static void FillVrchatSummary(AvatarSetupContextEntryReport entry, AvatarSetupVRChatReport vr)
        {
            if (vr == null) return;
            entry.sdk_status = vr.sdk_status ?? "";
            entry.descriptor_type = vr.descriptor_type ?? "";
            entry.descriptor_existed_before = vr.descriptor_existed_before;
            entry.descriptor_created = vr.descriptor_created;
            entry.descriptor_updated = vr.descriptor_updated;
            entry.descriptor_view_preserved = vr.descriptor_view_preserved;
            entry.avatar_root_resolution = vr.avatar_root_resolution ?? "";
            entry.prefab_root_has_animator = vr.prefab_root_has_animator;
            entry.animator_candidate_count = vr.animator_candidate_count;
            entry.animator_candidate_paths = vr.animator_candidate_paths != null ? vr.animator_candidate_paths : new string[0];
            entry.animator_candidates = vr.animator_candidates != null ? vr.animator_candidates : new AvatarSetupAnimatorCandidate[0];
            if (entry.selection_kind == "FBX_ASSET" || entry.selection_kind == "PREFAB_ASSET")
            {
                if (!string.IsNullOrEmpty(vr.avatar_root_name)) entry.resolved_avatar_root = vr.avatar_root_name;
                if (!string.IsNullOrEmpty(vr.avatar_root_path)) entry.resolved_avatar_root_path = vr.avatar_root_path;
            }
            entry.head_bone_path = vr.head_bone_path ?? "";
            entry.head_bone_valid = vr.head_bone_valid;
            entry.eye_bones_used = vr.eye_bones_used;
            entry.left_eye_bone_path = vr.left_eye_bone_path ?? "";
            entry.right_eye_bone_path = vr.right_eye_bone_path ?? "";
            entry.viewpoint_source = vr.viewpoint_source ?? "";
            entry.view_position_coordinate_space = string.IsNullOrEmpty(vr.view_position_coordinate_space)
                ? "avatar_root_local" : vr.view_position_coordinate_space;
            entry.view_position_local = vr.view_position_local != null ? vr.view_position_local : new float[3];
            entry.head_position_local = vr.head_position_local != null ? vr.head_position_local : new float[3];
            entry.avatar_bounds_min_local = vr.avatar_bounds_min_local != null ? vr.avatar_bounds_min_local : new float[3];
            entry.avatar_bounds_max_local = vr.avatar_bounds_max_local != null ? vr.avatar_bounds_max_local : new float[3];
            entry.avatar_height_local = vr.avatar_height_local;
            entry.view_position_finite = vr.view_position_finite;
            entry.view_position_within_bounds = vr.view_position_within_bounds;
            entry.view_position_relative_to_head = vr.view_position_relative_to_head;
            entry.existing_descriptor_settings_evaluated = vr.existing_descriptor_settings_evaluated;
            entry.existing_descriptor_settings_preserved = vr.existing_descriptor_settings_preserved;
            entry.changed_descriptor_fields = vr.changed_descriptor_fields != null ? vr.changed_descriptor_fields : new string[0];
            if (entry.eye_bones_used == false && vr.eye_bones_used) entry.eye_bones_used = true;
        }

        private static void CopyMessages(AvatarSetupContextEntryReport entry, AvatarSetupReport underlying,
            List<string> contextWarnings, List<string> contextErrors)
        {
            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();
            if (contextWarnings != null) warnings.AddRange(contextWarnings);
            if (contextErrors != null) errors.AddRange(contextErrors);
            if (underlying != null)
            {
                if (underlying.warnings != null) warnings.AddRange(underlying.warnings);
                if (underlying.errors != null) errors.AddRange(underlying.errors);
                if (underlying.humanoid != null)
                {
                    if (underlying.humanoid.warnings != null) warnings.AddRange(underlying.humanoid.warnings);
                    if (underlying.humanoid.errors != null) errors.AddRange(underlying.humanoid.errors);
                }
                if (underlying.vrchat != null)
                {
                    if (underlying.vrchat.warnings != null) warnings.AddRange(underlying.vrchat.warnings);
                    if (underlying.vrchat.errors != null) errors.AddRange(underlying.vrchat.errors);
                }
            }
            entry.warnings = warnings.Where(v => !string.IsNullOrEmpty(v)).Distinct().ToArray();
            entry.errors = errors.Where(v => !string.IsNullOrEmpty(v)).Distinct().ToArray();
        }

        // ------------------------------------------------------------------
        // Report writing / aggregate / window

        private static AvatarSetupContextEntryReport CreateEntry(string origin, string selectedName, string selectedPath, string kind)
        {
            AvatarSetupContextEntryReport entry = new AvatarSetupContextEntryReport();
            entry.unity_version = Application.unityVersion;
            entry.selection_origin = origin;
            entry.selected_object_name = selectedName ?? "";
            entry.selected_asset_path = selectedPath ?? "";
            entry.selection_kind = kind ?? "";
            entry.asset_classification = kind ?? "";
            entry.underlying_report = new AvatarSetupReport();
            entry.underlying_report.unity_version = Application.unityVersion;
            return entry;
        }

        private static string EnsureReportDirectory(string projectRoot)
        {
            string dir = Path.Combine(projectRoot, ReportSubfolder.Replace('/', Path.DirectorySeparatorChar));
            Directory.CreateDirectory(dir);
            return dir;
        }

        private static string BuildEntryReportPath(string reportsDir, string prefix, string displayName, string key)
        {
            return Path.Combine(reportsDir, prefix + "_" + SanitizeFileName(displayName) + "_" + StableHash(key) + ".json");
        }

        private static string BuildAggregateReportPath(string reportsDir, string origin, List<string> keys)
        {
            keys.Sort(StringComparer.Ordinal);
            string hash = StableHash(string.Join("|", keys.ToArray()));
            return Path.Combine(reportsDir, "aggregate_" + origin.ToLowerInvariant() + "_" + hash + ".json");
        }

        private static void WriteEntryReport(AvatarSetupContextEntryReport entry, string reportsDir, string prefix, string displayName, string key)
        {
            string reportPath = BuildEntryReportPath(reportsDir, prefix, displayName, key);
            WriteEntryReportToPath(entry, reportPath);
        }

        private static void WriteEntryReportIfNeeded(AvatarSetupContextEntryReport entry, string reportsDir, string prefix, string displayName, string key)
        {
            if (string.IsNullOrEmpty(entry.report_path)) WriteEntryReport(entry, reportsDir, prefix, displayName, key);
        }

        private static void WriteEntryReportToPath(AvatarSetupContextEntryReport entry, string reportPath)
        {
            entry.report_path = reportPath;
            if (entry.underlying_report != null)
            {
                entry.underlying_report.overall_status = entry.final_status;
                entry.underlying_report.FreezeChecks();
            }
            Directory.CreateDirectory(Path.GetDirectoryName(reportPath));
            File.WriteAllText(reportPath, JsonUtility.ToJson(entry, true), new UTF8Encoding(false));
        }

        private static AvatarSetupContextAggregateReport BuildAggregate(string origin, List<AvatarSetupContextEntryReport> entries,
            int selectedObjects, int duplicateSelections, string reportsDir, List<string> selectionKeys)
        {
            AvatarSetupContextAggregateReport aggregate = new AvatarSetupContextAggregateReport();
            aggregate.unity_version = Application.unityVersion;
            aggregate.selection_origin = origin;
            aggregate.selected_objects = selectedObjects;
            aggregate.duplicate_selections = duplicateSelections;
            aggregate.entries = entries.ToArray();
            aggregate.total_entries = entries.Count;
            aggregate.report_directory = reportsDir;
            aggregate.dry_run = entries.Count > 0 && entries.All(e => e.dry_run);
            foreach (AvatarSetupContextEntryReport entry in entries)
            {
                switch (entry.final_status)
                {
                    case AvatarSetupStatus.Passed: aggregate.passed++; break;
                    case AvatarSetupStatus.AlreadyConfigured: aggregate.already_configured++; break;
                    case AvatarSetupStatus.Partial: aggregate.partial++; break;
                    case AvatarSetupStatus.RequiresReview: aggregate.requires_review++; break;
                    case AvatarSetupStatus.Failed: aggregate.failed++; break;
                    case AvatarSetupStatus.Skipped: aggregate.skipped++; break;
                    case AvatarSetupStatus.Unavailable: aggregate.unavailable++; break;
                    case AvatarSetupStatus.DryRun: aggregate.dry_run_entries++; break;
                    default: aggregate.failed++; break;
                }
            }
            if (entries.Count == 0) aggregate.overall_status = AvatarSetupStatus.Failed;
            else if (entries.All(e => e.final_status == AvatarSetupStatus.Passed)) aggregate.overall_status = AvatarSetupStatus.Passed;
            else if (entries.All(e => e.final_status == AvatarSetupStatus.AlreadyConfigured)) aggregate.overall_status = AvatarSetupStatus.AlreadyConfigured;
            else if (entries.All(e => e.final_status == AvatarSetupStatus.DryRun)) aggregate.overall_status = AvatarSetupStatus.DryRun;
            else if (entries.All(e => e.final_status == AvatarSetupStatus.Failed)) aggregate.overall_status = AvatarSetupStatus.Failed;
            else if (entries.All(e => e.final_status == AvatarSetupStatus.RequiresReview)) aggregate.overall_status = AvatarSetupStatus.RequiresReview;
            else if (entries.All(e => e.final_status == AvatarSetupStatus.Skipped)) aggregate.overall_status = AvatarSetupStatus.Skipped;
            else aggregate.overall_status = AvatarSetupStatus.Partial;
            List<string> allModified = new List<string>();
            List<string> allErrors = new List<string>();
            foreach (AvatarSetupContextEntryReport entry in entries)
            {
                if (entry.modified_assets != null)
                {
                    foreach (string asset in entry.modified_assets) AddDistinct(allModified, asset);
                }
                if (entry.errors != null)
                {
                    foreach (string err in entry.errors) if (!string.IsNullOrEmpty(err)) AddDistinct(allErrors, entry.selected_object_name + ": " + err);
                }
            }
            aggregate.modified_assets = allModified.ToArray();
            aggregate.errors = allErrors.ToArray();
            if (duplicateSelections > 0)
                aggregate.warnings = new[] { "Deduplicated " + duplicateSelections + " duplicate selection(s) resolving to the same avatar/asset." };
            else aggregate.warnings = new string[0];
            aggregate.aggregate_report_path = BuildAggregateReportPath(reportsDir, origin, new List<string>(selectionKeys));
            return aggregate;
        }

        private static void WriteAggregateReport(AvatarSetupContextAggregateReport aggregate, string reportsDir)
        {
            if (string.IsNullOrEmpty(aggregate.aggregate_report_path))
                aggregate.aggregate_report_path = BuildAggregateReportPath(reportsDir, aggregate.selection_origin ?? "ALL", new List<string>());
            aggregate.report_directory = reportsDir;
            Directory.CreateDirectory(Path.GetDirectoryName(aggregate.aggregate_report_path));
            File.WriteAllText(aggregate.aggregate_report_path, JsonUtility.ToJson(aggregate, true), new UTF8Encoding(false));
        }

        // ------------------------------------------------------------------
        // Small helpers

        private static bool IsValidHumanoidAvatar(Animator animator)
        {
            return animator != null && animator.avatar != null && animator.avatar.isHuman && animator.avatar.isValid;
        }

        private static string GetHierarchyPath(Transform transform)
        {
            if (transform == null) return "";
            List<string> parts = new List<string>();
            Transform current = transform;
            while (current != null)
            {
                parts.Add(current.name);
                current = current.parent;
            }
            parts.Reverse();
            return string.Join("/", parts.ToArray());
        }

        private static string GetSceneLabel(GameObject go)
        {
            if (go == null) return "";
            return !string.IsNullOrEmpty(go.scene.path) ? go.scene.path : go.scene.name;
        }

        private static string SanitizeFileName(string value)
        {
            if (string.IsNullOrEmpty(value)) return "unnamed";
            StringBuilder sb = new StringBuilder();
            foreach (char c in value)
            {
                if (char.IsLetterOrDigit(c) || c == '_' || c == '-') sb.Append(c);
                else sb.Append('_');
            }
            string result = sb.ToString();
            if (result.Length > 80) result = result.Substring(0, 80);
            return string.IsNullOrEmpty(result) ? "unnamed" : result;
        }

        private static string StableHash(string value)
        {
            // FNV-1a 32-bit: deterministic across sessions (unlike string.GetHashCode).
            uint hash = 2166136261u;
            foreach (char c in value ?? "")
            {
                hash ^= c;
                hash *= 16777619u;
            }
            return hash.ToString("x8");
        }

        private static void UpdateProgress(int completed, int total, string avatar, string stage, bool show)
        {
            if (!show) return;
            int safeTotal = Mathf.Max(total, 1);
            float progress = Mathf.Clamp01((float)completed / safeTotal);
            int displayIndex = Mathf.Clamp(completed + 1, 1, safeTotal);
            EditorUtility.DisplayProgressBar("Avatar Setup", "Converting " + avatar + " (" + displayIndex + "/" + safeTotal + "): " + stage, progress);
        }

        private static string CombineChangeScope(string first, string second)
        {
            List<string> parts = new List<string>();
            if (!string.IsNullOrEmpty(first)) parts.Add(first);
            if (!string.IsNullOrEmpty(second)) parts.Add(second);
            return parts.Count == 0 ? "NONE" : string.Join("+", parts.ToArray());
        }

        private static void AddDistinct(List<string> list, string value)
        {
            if (string.IsNullOrEmpty(value)) return;
            if (!list.Contains(value)) list.Add(value);
        }

        private static void AddUnique(List<string> target, List<string> values)
        {
            if (values == null) return;
            foreach (string v in values)
            {
                if (!string.IsNullOrEmpty(v) && !target.Contains(v)) target.Add(v);
            }
        }

        private static string[] Append(string[] array, string value)
        {
            List<string> list = new List<string>();
            if (array != null) list.AddRange(array);
            if (!string.IsNullOrEmpty(value) && !list.Contains(value)) list.Add(value);
            return list.ToArray();
        }
    }

    public sealed class AvatarSetupContextResultWindow : EditorWindow
    {
        private AvatarSetupContextAggregateReport _report;

        public static void Show(AvatarSetupContextAggregateReport report)
        {
            AvatarSetupContextResultWindow window = GetWindow<AvatarSetupContextResultWindow>();
            window.titleContent = new GUIContent("Avatar Setup Results");
            window._report = report;
            window.minSize = new Vector2(620f, 240f);
            window.Show();
            window.Focus();
            window.Repaint();
        }

        private void OnGUI()
        {
            if (_report == null)
            {
                EditorGUILayout.LabelField("No Avatar Setup context-menu report available.");
                return;
            }
            EditorGUILayout.LabelField("Avatar Setup — " + _report.selection_origin + " conversion results", EditorStyles.boldLabel);
            EditorGUILayout.LabelField("Overall: " + _report.overall_status + "    Entries: " + _report.total_entries +
                "    Deduplicated selections: " + _report.duplicate_selections);
            if (_report.entries == null || _report.entries.Length == 0)
            {
                EditorGUILayout.HelpBox("No avatar entries were processed.", MessageType.Warning);
            }
            else
            {
                EditorGUILayout.BeginHorizontal(EditorStyles.toolbar);
                GUILayout.Label("Avatar", EditorStyles.toolbarButton, GUILayout.Width(180f));
                GUILayout.Label("Humanoid", EditorStyles.toolbarButton, GUILayout.Width(150f));
                GUILayout.Label("VRChat Descriptor", EditorStyles.toolbarButton, GUILayout.Width(150f));
                GUILayout.Label("Result", EditorStyles.toolbarButton, GUILayout.Width(150f));
                GUILayout.Label("Report", EditorStyles.toolbarButton, GUILayout.Width(80f));
                EditorGUILayout.EndHorizontal();
                foreach (AvatarSetupContextEntryReport entry in _report.entries)
                {
                    EditorGUILayout.BeginHorizontal();
                    GUILayout.Label(string.IsNullOrEmpty(entry.selected_object_name) ? entry.selected_asset_path : entry.selected_object_name, GUILayout.Width(180f));
                    GUILayout.Label(MessagePrefix(entry.humanoid_status) + entry.humanoid_status, GUILayout.Width(150f));
                    GUILayout.Label(MessagePrefix(entry.vrchat_status) + entry.vrchat_status, GUILayout.Width(150f));
                    GUILayout.Label(MessagePrefix(entry.final_status) + entry.final_status, GUILayout.Width(150f));
                    if (GUILayout.Button("Open", GUILayout.Width(80f)))
                    {
                        if (!string.IsNullOrEmpty(entry.report_path) && File.Exists(entry.report_path))
                            EditorUtility.RevealInFinder(entry.report_path);
                        else
                            Debug.LogWarning("[UnityAvatarSetup] Report file not found: " + entry.report_path);
                    }
                    EditorGUILayout.EndHorizontal();
                    if (entry.errors != null && entry.errors.Length > 0)
                    {
                        EditorGUILayout.HelpBox(string.Join("\n", entry.errors), MessageType.Error);
                    }
                    else if (entry.warnings != null && entry.warnings.Length > 0)
                    {
                        EditorGUILayout.HelpBox(string.Join("\n", entry.warnings), MessageType.Warning);
                    }
                }
            }
            EditorGUILayout.Space();
            EditorGUILayout.BeginHorizontal();
            if (!string.IsNullOrEmpty(_report.aggregate_report_path))
            {
                EditorGUILayout.SelectableLabel("Aggregate report: " + _report.aggregate_report_path, GUILayout.Height(18f));
                if (GUILayout.Button("Open Aggregate Report", GUILayout.Width(180f)))
                    EditorUtility.RevealInFinder(_report.aggregate_report_path);
            }
            if (!string.IsNullOrEmpty(_report.report_directory) && GUILayout.Button("Open Reports Folder", GUILayout.Width(180f)))
                EditorUtility.RevealInFinder(_report.report_directory);
            EditorGUILayout.EndHorizontal();
        }

        private static string MessagePrefix(string status)
        {
            if (status == AvatarSetupStatus.Failed || status == AvatarSetupStatus.RequiresReview) return "✖ ";
            if (status == AvatarSetupStatus.Partial || status == AvatarSetupStatus.Unavailable || status == AvatarSetupStatus.Skipped) return "⚠ ";
            if (status == AvatarSetupStatus.Passed || status == AvatarSetupStatus.AlreadyConfigured) return "✔ ";
            return "";
        }
    }
}
