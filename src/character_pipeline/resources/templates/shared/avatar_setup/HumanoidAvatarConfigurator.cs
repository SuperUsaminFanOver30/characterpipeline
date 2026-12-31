using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace UnityAvatarSetup.Editor
{
    public static class HumanoidAvatarConfigurator
    {
        private const string CheckPrefix = "humanoid_";

        public static AvatarSetupHumanoidReport Configure(AvatarSetupConfig config, AvatarSetupReport report, bool dryRun)
        {
            AvatarSetupHumanoidReport hr = new AvatarSetupHumanoidReport();
            hr.source_fbx_path = config.source_fbx_path;
            hr.dry_run = dryRun;
            report.humanoid = hr;
            report.source_fbx_path = config.source_fbx_path;

            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();
            List<AvatarSetupOverrideRecord> overrideRecords = new List<AvatarSetupOverrideRecord>();
            List<AvatarSetupResolvedBone> resolvedBones = new List<AvatarSetupResolvedBone>();
            List<string> missingRequired = new List<string>();
            List<string> ambiguous = new List<string>();

            string fbxPath = config.source_fbx_path;
            string projectRoot = Path.GetDirectoryName(Application.dataPath);
            hr.fbx_guid = AssetDatabase.AssetPathToGUID(fbxPath);

            GameObject modelAsset = AssetDatabase.LoadAssetAtPath<GameObject>(fbxPath);
            if (modelAsset == null)
            {
                errors.Add("Source FBX asset not found or not imported as a GameObject: " + fbxPath);
                hr.status = AvatarSetupStatus.Failed;
                hr.errors = errors.ToArray();
                report.humanoid_status = hr.status;
                report.AddCheck(CheckPrefix + "source_fbx", AvatarSetupStatus.Failed, errors[0]);
                return hr;
            }
            ModelImporter importer = AssetImporter.GetAtPath(fbxPath) as ModelImporter;
            if (importer == null)
            {
                errors.Add("Asset is not a ModelImporter (FBX): " + fbxPath);
                hr.status = AvatarSetupStatus.Failed;
                hr.errors = errors.ToArray();
                report.humanoid_status = hr.status;
                report.AddCheck(CheckPrefix + "model_importer", AvatarSetupStatus.Failed, errors[0]);
                return hr;
            }

            hr.animation_type_before = importer.animationType.ToString();
            hr.avatar_setup_before = importer.avatarSetup.ToString();
            bool vrchatMeshSettingsChanged = false;
            if (!dryRun)
            {
                vrchatMeshSettingsChanged = EnforceVRChatMeshImportSettings(importer);
                if (vrchatMeshSettingsChanged)
                {
                    warnings.Add("Enabled VRChat-required mesh import settings: Read/Write Enabled and Legacy Blendshape Normals.");
                }
            }

            GameObject clone = UnityEngine.Object.Instantiate(modelAsset);
            clone.hideFlags = HideFlags.HideAndDontSave;
            try
            {
                Transform modelRoot = clone.transform;

                List<Avatar> existingAvatars = LoadAvatars(fbxPath);
                Avatar existingAvatar = SelectAvatar(existingAvatars);
                bool existingHumanType = importer.animationType == ModelImporterAnimationType.Human;
                bool existingHasHumanEntries = importer.humanDescription.human != null && importer.humanDescription.human.Length > 0;
                bool existingAvatarUsable = existingAvatar != null && existingAvatar.isHuman && existingAvatar.isValid;
                bool existingMappingValid = existingHumanType && existingAvatarUsable && existingHasHumanEntries &&
                                             IsHumanDescriptionUsable(importer.humanDescription, modelRoot);
                bool explicitOverridesRequested = HasExplicitOverrides(config);

                if (existingMappingValid && !config.humanoid.overwrite_existing_mapping)
                {
                    if (explicitOverridesRequested)
                    {
                        hr.requires_review = true;
                        hr.review_reason = "Explicit Humanoid overrides are configured but humanoid.overwrite_existing_mapping is false; refusing to silently overwrite an existing valid mapping.";
                        hr.status = AvatarSetupStatus.RequiresReview;
                        hr.errors = new[] { hr.review_reason };
                        report.humanoid_status = hr.status;
                        FinishExistingMappingReport(hr, importer.humanDescription, modelRoot, resolvedBones, overrideRecords, warnings);
                        hr.warnings = warnings.ToArray();
                        report.AddCheck(CheckPrefix + "preserve_existing", AvatarSetupStatus.RequiresReview, hr.review_reason);
                        return hr;
                    }
                    if (vrchatMeshSettingsChanged)
                    {
                        EditorUtility.SetDirty(importer);
                        importer.SaveAndReimport();
                        existingAvatars = LoadAvatars(fbxPath);
                        existingAvatar = SelectAvatar(existingAvatars);
                    }
                    hr.preserved_existing_mapping = true;
                    hr.mapping_applied = false;
                    hr.avatar_exists = existingAvatar != null;
                    hr.avatar_is_human = existingAvatar != null && existingAvatar.isHuman;
                    hr.avatar_is_valid = existingAvatar != null && existingAvatar.isValid;
                    hr.avatar_asset_path = existingAvatar != null ? AssetDatabase.GetAssetPath(existingAvatar) : "";
                    hr.avatar_name = existingAvatar != null ? existingAvatar.name : "";
                    DropTemplateMappingFields(hr);
                    hr.status = dryRun ? AvatarSetupStatus.DryRun : AvatarSetupStatus.Passed;
                    FinishExistingMappingReport(hr, importer.humanDescription, modelRoot, resolvedBones, overrideRecords, warnings);
                    hr.warnings = warnings.ToArray();
                    report.humanoid_status = hr.status;
                    report.AddCheck(CheckPrefix + "existing_mapping_preserved", AvatarSetupStatus.Passed,
                        "Existing valid Humanoid mapping preserved; overwrite_existing_mapping=false. Avatar=" + hr.avatar_name);
                    report.AddCheck(CheckPrefix + "chest_mapping", AvatarSetupStatus.Passed,
                        "Existing Chest mapping = " + hr.chest_source_path);
                    if (vrchatMeshSettingsChanged)
                    {
                        report.AddCheck(CheckPrefix + "vrchat_mesh_import_settings", AvatarSetupStatus.Passed,
                            "Enabled Read/Write Enabled and Legacy Blendshape Normals on FBX import.");
                    }
                    return hr;
                }

                if (existingHumanType && (existingHasHumanEntries || existingAvatar != null) && !existingMappingValid && !config.humanoid.overwrite_existing_mapping)
                {
                    string reason = "Existing Humanoid mapping/avatar is invalid or does not contain a valid dedicated Chest mapping; refusing to overwrite without humanoid.overwrite_existing_mapping=true.";
                    hr.requires_review = true;
                    hr.review_reason = reason;
                    hr.status = AvatarSetupStatus.RequiresReview;
                    hr.errors = new[] { reason };
                    report.humanoid_status = hr.status;
                    hr.explicit_overrides = overrideRecords.ToArray();
                    report.AddCheck(CheckPrefix + "existing_mapping_invalid", AvatarSetupStatus.RequiresReview, reason);
                    return hr;
                }

                List<AvatarSetupPresetEntry> presetEntries = new List<AvatarSetupPresetEntry>();
                if (!string.IsNullOrEmpty(config.humanoid.preset_path))
                {
                    string presetFullPath = ResolveProjectPath(projectRoot, config.humanoid.preset_path);
                    presetEntries = AvatarSetupPresetCodec.Load(presetFullPath, warnings, errors);
                }

                AvatarSetupMappingResult mapping = HumanoidBoneMapper.Map(modelRoot, config, presetEntries);
                AppendUnique(warnings, mapping.warnings);
                AppendUnique(errors, mapping.errors);
                overrideRecords.AddRange(mapping.explicitOverrides);
                missingRequired.AddRange(mapping.missingRequiredBones);
                ambiguous.AddRange(mapping.ambiguousBones);

                resolvedBones.AddRange(BuildResolvedBonesFromMapping(mapping, modelRoot));
                hr.chest_status = mapping.chestStatus;
                hr.upper_chest_status = mapping.upperChestStatus;
                Transform mappedChest;
                Transform mappedSpine;
                Transform mappedUpperChest;
                Transform mappedNeck;
                Transform mappedHead;
                Transform mappedHips;
                mapping.mappedTransforms.TryGetValue(HumanBodyBones.Chest, out mappedChest);
                mapping.mappedTransforms.TryGetValue(HumanBodyBones.Spine, out mappedSpine);
                mapping.mappedTransforms.TryGetValue(HumanBodyBones.UpperChest, out mappedUpperChest);
                mapping.mappedTransforms.TryGetValue(HumanBodyBones.Neck, out mappedNeck);
                mapping.mappedTransforms.TryGetValue(HumanBodyBones.Head, out mappedHead);
                mapping.mappedTransforms.TryGetValue(HumanBodyBones.Hips, out mappedHips);
                hr.chest_source_path = mappedChest != null ? AvatarSetupTransformUtil.GetRelativePath(modelRoot, mappedChest) : "";
                hr.spine_source_path = mappedSpine != null ? AvatarSetupTransformUtil.GetRelativePath(modelRoot, mappedSpine) : "";
                hr.upper_chest_source_path = mappedUpperChest != null ? AvatarSetupTransformUtil.GetRelativePath(modelRoot, mappedUpperChest) : "";
                hr.neck_source_path = mappedNeck != null ? AvatarSetupTransformUtil.GetRelativePath(modelRoot, mappedNeck) : "";
                hr.head_source_path = mappedHead != null ? AvatarSetupTransformUtil.GetRelativePath(modelRoot, mappedHead) : "";
                hr.hips_source_path = mappedHips != null ? AvatarSetupTransformUtil.GetRelativePath(modelRoot, mappedHips) : "";
                hr.requires_review = mapping.requiresReview;
                hr.review_reason = mapping.reviewReason;

                PopulateReportArrays(hr, resolvedBones, overrideRecords, missingRequired, ambiguous, warnings, errors);

                if (!mapping.success || mapping.requiresReview)
                {
                    bool failed = !mapping.success && errors.Count > 0 && !mapping.requiresReview;
                    if (mapping.requiresReview)
                    {
                        hr.status = AvatarSetupStatus.RequiresReview;
                        report.AddCheck(CheckPrefix + "chest_mapping", AvatarSetupStatus.RequiresReview,
                            string.IsNullOrEmpty(mapping.reviewReason) ? "Mapping requires review." : mapping.reviewReason);
                    }
                    else
                    {
                        hr.status = AvatarSetupStatus.Failed;
                        report.AddCheck(CheckPrefix + "bone_mapping", AvatarSetupStatus.Failed, string.Join("; ", errors.ToArray()));
                    }
                    report.humanoid_status = hr.status;
                    return hr;
                }

                report.AddCheck(CheckPrefix + "chest_mapping", AvatarSetupStatus.Passed,
                    "Chest -> " + hr.chest_source_path + " (" + mapping.chestStatus + "); UpperChest -> " +
                    (string.IsNullOrEmpty(hr.upper_chest_source_path) ? "NOT_AVAILABLE (" + mapping.upperChestStatus + ")" : hr.upper_chest_source_path + " (" + mapping.upperChestStatus + ")"));

                HumanDescription chosenDescription;
                string chosenConvention;
                bool testAvatarValid;
                bool testAvatarBuilt = BuildBestHumanDescription(importer, modelRoot, mapping, config, out chosenDescription, out chosenConvention, out testAvatarValid);
                hr.bone_naming_convention = chosenConvention;
                hr.test_avatar_built = testAvatarBuilt;
                hr.test_avatar_valid = testAvatarValid;
                if (!testAvatarValid)
                {
                    warnings.Add("AvatarBuilder preflight did not return a valid test Avatar for the chosen naming convention; continuing to ModelImporter reimport for authoritative validation.");
                    hr.warnings = Deduplicate(warnings);
                }

                if (dryRun)
                {
                    hr.animation_type_after = ModelImporterAnimationType.Human.ToString();
                    hr.avatar_setup_after = ModelImporterAvatarSetup.CreateFromThisModel.ToString();
                    hr.mapping_applied = false;
                    hr.status = AvatarSetupStatus.DryRun;
                    report.humanoid_status = hr.status;
                    report.AddCheck(CheckPrefix + "dry_run", AvatarSetupStatus.DryRun,
                        "Would configure Humanoid mapping (" + resolvedBones.Count(b => b.mapped) + " bones), Chest -> " + hr.chest_source_path + ", naming=" + chosenConvention);
                    return hr;
                }

                ModelImporterAnimationType prevAnimationType = importer.animationType;
                ModelImporterAvatarSetup prevAvatarSetup = importer.avatarSetup;
                HumanDescription prevHumanDescription = importer.humanDescription;
                bool prevAutoGenerate = importer.autoGenerateAvatarMappingIfUnspecified;

                try
                {
                    importer.animationType = ModelImporterAnimationType.Human;
                    importer.avatarSetup = ModelImporterAvatarSetup.CreateFromThisModel;
                    importer.autoGenerateAvatarMappingIfUnspecified = config.humanoid.auto_generate_if_unspecified;
                    importer.humanDescription = chosenDescription;
                    EditorUtility.SetDirty(importer);
                    importer.SaveAndReimport();
                }
                catch (Exception ex)
                {
                    errors.Add("ModelImporter SaveAndReimport failed: " + ex.Message);
                    TryRollbackImporter(fbxPath, prevAnimationType, prevAvatarSetup, prevHumanDescription, prevAutoGenerate);
                    hr.status = AvatarSetupStatus.Failed;
                    PopulateReportArrays(hr, resolvedBones, overrideRecords, missingRequired, ambiguous, warnings, errors);
                    report.humanoid_status = hr.status;
                    report.AddCheck(CheckPrefix + "importer_reimport", AvatarSetupStatus.Failed, ex.Message);
                    return hr;
                }

                ModelImporter afterImporter = AssetImporter.GetAtPath(fbxPath) as ModelImporter;
                hr.animation_type_after = afterImporter != null ? afterImporter.animationType.ToString() : "";
                hr.avatar_setup_after = afterImporter != null ? afterImporter.avatarSetup.ToString() : "";
                hr.mapping_applied = true;
                hr.mapping_written_to_importer = true;
                if (!dryRun)
                {
                    report.AddCheck(CheckPrefix + "vrchat_mesh_import_settings", AvatarSetupStatus.Passed,
                        vrchatMeshSettingsChanged
                            ? "Enabled Read/Write Enabled and Legacy Blendshape Normals on FBX import."
                            : "Read/Write Enabled and Legacy Blendshape Normals already enabled on FBX import.");
                }

                if (afterImporter == null || afterImporter.animationType != ModelImporterAnimationType.Human || afterImporter.avatarSetup != ModelImporterAvatarSetup.CreateFromThisModel)
                {
                    errors.Add("ModelImporter settings did not persist as Human/CreateFromThisModel after reimport.");
                }

                List<Avatar> avatars = LoadAvatars(fbxPath);
                Avatar avatar = SelectAvatar(avatars);
                hr.avatar_exists = avatar != null;
                hr.avatar_is_human = avatar != null && avatar.isHuman;
                hr.avatar_is_valid = avatar != null && avatar.isValid;
                hr.avatar_asset_path = avatar != null ? AssetDatabase.GetAssetPath(avatar) : "";
                hr.avatar_name = avatar != null ? avatar.name : "";
                if (avatar == null)
                {
                    errors.Add("No Avatar subasset was generated for " + fbxPath);
                }
                else
                {
                    if (!avatar.isHuman) errors.Add("Generated Avatar is not marked as Humanoid (isHuman=false).");
                    if (!avatar.isValid) errors.Add("Generated Avatar is not valid (isValid=false).");
                    List<string> avatarErrors;
                    if (!ValidateAvatarHumanDescription(avatar, modelRoot, mappedChest, out avatarErrors))
                    {
                        errors.AddRange(avatarErrors);
                    }
                }

                bool success = errors.Count == 0 && hr.avatar_exists && hr.avatar_is_human && hr.avatar_is_valid &&
                               afterImporter != null && afterImporter.animationType == ModelImporterAnimationType.Human &&
                               afterImporter.avatarSetup == ModelImporterAvatarSetup.CreateFromThisModel;

                if (!success)
                {
                    TryRollbackImporter(fbxPath, prevAnimationType, prevAvatarSetup, prevHumanDescription, prevAutoGenerate);
                    historyRollbackNote(warnings, hr);
                    hr.status = AvatarSetupStatus.Failed;
                }
                else
                {
                    hr.status = AvatarSetupStatus.Passed;
                    report.AddCheck(CheckPrefix + "avatar_generated", AvatarSetupStatus.Passed,
                        "Avatar generated: name=" + hr.avatar_name + ", isHuman=" + hr.avatar_is_human + ", isValid=" + hr.avatar_is_valid);
                    report.AddCheck(CheckPrefix + "avatar_human_description", AvatarSetupStatus.Passed,
                        "Avatar HumanDescription validated: required bones present, Chest mapped to " + hr.chest_source_path + ", no duplicate source bones.");
                    if (!string.IsNullOrEmpty(config.humanoid.save_preset_path))
                    {
                        try
                        {
                            string saveFull = ResolveProjectPath(projectRoot, config.humanoid.save_preset_path);
                            AvatarSetupPresetCodec.Save(saveFull, Path.GetFileNameWithoutExtension(fbxPath), resolvedBones);
                            report.AddCheck(CheckPrefix + "preset_saved", AvatarSetupStatus.Passed, "Saved mapping preset: " + saveFull);
                        }
                        catch (Exception ex)
                        {
                            warnings.Add("Failed to save Humanoid preset: " + ex.Message);
                        }
                    }
                }
                PopulateReportArrays(hr, resolvedBones, overrideRecords, missingRequired, ambiguous, warnings, errors);
                report.humanoid_status = hr.status;
                report.AddCheck(CheckPrefix + "final_validation", success ? AvatarSetupStatus.Passed : AvatarSetupStatus.Failed,
                    success ? "Humanoid importer, Avatar, Chest mapping and hierarchy validated." : string.Join("; ", errors.ToArray()));
                return hr;
            }
            finally
            {
                if (clone != null) UnityEngine.Object.DestroyImmediate(clone);
            }
        }

        internal static Avatar FindGeneratedAvatar(string fbxPath)
        {
            if (string.IsNullOrEmpty(fbxPath)) return null;
            return SelectAvatar(LoadAvatars(fbxPath));
        }

        internal static void PopulateReportFromExistingAvatar(Avatar avatar, AvatarSetupHumanoidReport hr, Transform referenceRoot, string sourceFbxPath)
        {
            if (hr == null) return;
            hr.source_fbx_path = !string.IsNullOrEmpty(sourceFbxPath) ? sourceFbxPath : (avatar != null ? AssetDatabase.GetAssetPath(avatar) : "");
            hr.fbx_guid = string.IsNullOrEmpty(hr.source_fbx_path) ? "" : AssetDatabase.AssetPathToGUID(hr.source_fbx_path);
            hr.dry_run = false;
            hr.avatar_exists = avatar != null;
            hr.avatar_is_human = avatar != null && avatar.isHuman;
            hr.avatar_is_valid = avatar != null && avatar.isValid;
            hr.avatar_asset_path = avatar != null ? AssetDatabase.GetAssetPath(avatar) : "";
            hr.avatar_name = avatar != null ? avatar.name : "";
            hr.preserved_existing_mapping = true;
            hr.mapping_applied = false;
            hr.mapping_written_to_importer = false;
            hr.chest_status = "";
            hr.upper_chest_status = "";
            hr.requires_review = false;
            hr.review_reason = "";
            List<AvatarSetupResolvedBone> resolvedBones = new List<AvatarSetupResolvedBone>();
            List<AvatarSetupOverrideRecord> overrideRecords = new List<AvatarSetupOverrideRecord>();
            List<string> warnings = new List<string>();
            if (avatar != null)
                FinishExistingMappingReport(hr, avatar.humanDescription, referenceRoot, resolvedBones, overrideRecords, warnings);
            else
                FinishExistingMappingReport(hr, default(HumanDescription), referenceRoot, resolvedBones, overrideRecords, warnings);
            if (string.IsNullOrEmpty(hr.chest_source_path))
            {
                hr.requires_review = true;
                hr.review_reason = "Existing Avatar has no Chest mapping.";
                hr.chest_status = "MISSING_REQUIRES_REVIEW";
                hr.status = AvatarSetupStatus.RequiresReview;
                warnings.Add(hr.review_reason);
            }
            else if (string.Equals(hr.chest_source_path, hr.spine_source_path, StringComparison.OrdinalIgnoreCase) ||
                     string.Equals(hr.chest_source_path, hr.neck_source_path, StringComparison.OrdinalIgnoreCase) ||
                     (!string.IsNullOrEmpty(hr.upper_chest_source_path) &&
                      string.Equals(hr.chest_source_path, hr.upper_chest_source_path, StringComparison.OrdinalIgnoreCase)))
            {
                hr.requires_review = true;
                hr.review_reason = "Existing Avatar Chest mapping conflicts with Spine, Neck or UpperChest.";
                hr.chest_status = "EXISTING_MAPPING_CONFLICT_REQUIRES_REVIEW";
                hr.status = AvatarSetupStatus.RequiresReview;
                warnings.Add(hr.review_reason);
            }
            else
            {
                hr.status = AvatarSetupStatus.Passed;
            }
            if (avatar == null || !avatar.isHuman || !avatar.isValid)
            {
                hr.status = AvatarSetupStatus.Failed;
                hr.errors = new[] { "Scene/prefab Animator does not reference a valid Humanoid Avatar." };
            }
            else
            {
                hr.errors = new string[0];
            }
            hr.warnings = Deduplicate(warnings);
        }

        private static void historyRollbackNote(List<string> warnings, AvatarSetupHumanoidReport hr)
        {
            warnings.Add("Importer settings were rolled back to their previous state after validation failure.");
            hr.mapping_applied = false;
            hr.mapping_written_to_importer = false;
        }

        private static bool HasExplicitOverrides(AvatarSetupConfig config)
        {
            if (!string.IsNullOrEmpty(config.humanoid.chest_mapping_override)) return true;
            if (!string.IsNullOrEmpty(config.humanoid.upper_chest_mapping_override)) return true;
            if (config.humanoid.bone_overrides != null)
            {
                foreach (AvatarSetupBoneOverride entry in config.humanoid.bone_overrides)
                {
                    if (entry != null && !string.IsNullOrEmpty(entry.human_bone) && !string.IsNullOrEmpty(entry.source_bone)) return true;
                }
            }
            return false;
        }

        private static void DropTemplateMappingFields(AvatarSetupHumanoidReport hr)
        {
            // Fields intentionally left blank for preserved mappings; populated by FinishExistingMappingReport.
        }

        private static void FinishExistingMappingReport(AvatarSetupHumanoidReport hr, HumanDescription description, Transform modelRoot,
            List<AvatarSetupResolvedBone> resolvedBones, List<AvatarSetupOverrideRecord> overrideRecords, List<string> warnings)
        {
            resolvedBones.Clear();
            Dictionary<string, string> byHuman = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            if (description.human != null)
            {
                foreach (HumanBone hb in description.human)
                {
                    string key = AvatarSetupConfig.CompactName(hb.humanName);
                    if (!string.IsNullOrEmpty(key)) byHuman[key] = hb.boneName;
                }
            }
            int count = Math.Min(HumanTrait.BoneCount, HumanTrait.BoneName != null ? HumanTrait.BoneName.Length : 0);
            for (int i = 0; i < count; i++)
            {
                HumanBodyBones bone = (HumanBodyBones)i;
                if (bone == HumanBodyBones.LastBone) continue;
                string humanName = AvatarSetupConfig.HumanName(bone);
                string rawBoneName;
                AvatarSetupResolvedBone entry = new AvatarSetupResolvedBone();
                entry.human_bone = bone.ToString();
                entry.unity_human_name = humanName;
                entry.required = AvatarSetupConfig.IsRequiredHumanBone(bone);
                if (byHuman.TryGetValue(AvatarSetupConfig.CompactName(humanName), out rawBoneName) ||
                    byHuman.TryGetValue(AvatarSetupConfig.CompactName(bone.ToString()), out rawBoneName))
                {
                    entry.mapped = !string.IsNullOrEmpty(rawBoneName);
                    Transform resolved = AvatarSetupTransformUtil.FindTransform(modelRoot, rawBoneName);
                    if (resolved != null)
                    {
                        entry.source_bone_path = AvatarSetupTransformUtil.GetRelativePath(modelRoot, resolved);
                        entry.source_bone_name = resolved.name;
                    }
                    else
                    {
                        entry.source_bone_path = rawBoneName ?? "";
                        entry.source_bone_name = Path.GetFileName(entry.source_bone_path);
                    }
                    entry.resolution = "existing_human_description";
                    entry.evidence = "preserved importer.humanDescription.human";
                }
                else
                {
                    entry.mapped = false;
                    entry.resolution = "unmapped";
                }
                resolvedBones.Add(entry);
            }
            foreach (AvatarSetupResolvedBone b in resolvedBones)
            {
                if (!b.mapped) continue;
                if (b.human_bone == HumanBodyBones.Chest.ToString()) hr.chest_source_path = b.source_bone_path;
                else if (b.human_bone == HumanBodyBones.Spine.ToString()) hr.spine_source_path = b.source_bone_path;
                else if (b.human_bone == HumanBodyBones.UpperChest.ToString()) { hr.upper_chest_source_path = b.source_bone_path; hr.upper_chest_status = "EXISTING_MAPPING"; }
                else if (b.human_bone == HumanBodyBones.Neck.ToString()) hr.neck_source_path = b.source_bone_path;
                else if (b.human_bone == HumanBodyBones.Head.ToString()) hr.head_source_path = b.source_bone_path;
                else if (b.human_bone == HumanBodyBones.Hips.ToString()) hr.hips_source_path = b.source_bone_path;
            }
            if (string.IsNullOrEmpty(hr.chest_status)) hr.chest_status = "EXISTING_MAPPING";
            if (string.IsNullOrEmpty(hr.upper_chest_status)) hr.upper_chest_status = string.IsNullOrEmpty(hr.upper_chest_source_path) ? "NOT_AVAILABLE" : "EXISTING_MAPPING";
            PopulateReportArrays(hr, resolvedBones, overrideRecords, new List<string>(), new List<string>(), warnings, new List<string>());
        }

        private static List<AvatarSetupResolvedBone> BuildResolvedBonesFromMapping(AvatarSetupMappingResult mapping, Transform modelRoot)
        {
            List<AvatarSetupResolvedBone> list = new List<AvatarSetupResolvedBone>();
            int count = Math.Min(HumanTrait.BoneCount, HumanTrait.BoneName != null ? HumanTrait.BoneName.Length : 0);
            for (int i = 0; i < count; i++)
            {
                HumanBodyBones bone = (HumanBodyBones)i;
                if (bone == HumanBodyBones.LastBone) continue;
                AvatarSetupResolvedBone outEntry = new AvatarSetupResolvedBone();
                outEntry.human_bone = bone.ToString();
                outEntry.unity_human_name = AvatarSetupConfig.HumanName(bone);
                outEntry.required = AvatarSetupConfig.IsRequiredHumanBone(bone);
                AvatarSetupBoneResolution internalRes;
                Transform t;
                if (mapping.resolutions.TryGetValue(bone, out internalRes))
                {
                    outEntry.mapped = internalRes.mapped;
                    outEntry.source_bone_path = internalRes.sourcePath ?? "";
                    outEntry.source_bone_name = internalRes.sourceName ?? "";
                    outEntry.resolution = internalRes.resolution ?? "";
                    outEntry.evidence = internalRes.evidence ?? "";
                    outEntry.explicit_override = internalRes.explicitOverride;
                    outEntry.inferred = internalRes.inferred;
                }
                if (mapping.mappedTransforms.TryGetValue(bone, out t) && t != null)
                {
                    outEntry.mapped = true;
                    if (string.IsNullOrEmpty(outEntry.source_bone_path)) outEntry.source_bone_path = AvatarSetupTransformUtil.GetRelativePath(modelRoot, t);
                    if (string.IsNullOrEmpty(outEntry.source_bone_name)) outEntry.source_bone_name = t.name;
                    if (string.IsNullOrEmpty(outEntry.resolution)) outEntry.resolution = "resolved";
                }
                list.Add(outEntry);
            }
            return list;
        }

        private static void PopulateReportArrays(AvatarSetupHumanoidReport hr, List<AvatarSetupResolvedBone> resolvedBones,
            List<AvatarSetupOverrideRecord> overrideRecords, List<string> missingRequired, List<string> ambiguous,
            List<string> warnings, List<string> errors)
        {
            hr.resolved_bones = resolvedBones.ToArray();
            hr.explicit_overrides = overrideRecords.ToArray();
            hr.missing_required_bones = Deduplicate(missingRequired);
            hr.ambiguous_bones = Deduplicate(ambiguous);
            hr.warnings = Deduplicate(warnings);
            hr.errors = Deduplicate(errors);
            hr.chest_source_path = hr.chest_source_path ?? "";
            hr.spine_source_path = hr.spine_source_path ?? "";
            hr.upper_chest_source_path = hr.upper_chest_source_path ?? "";
            hr.neck_source_path = hr.neck_source_path ?? "";
            hr.head_source_path = hr.head_source_path ?? "";
            hr.hips_source_path = hr.hips_source_path ?? "";
        }

        private static string[] Deduplicate(List<string> values)
        {
            if (values == null) return new string[0];
            return values.Where(v => !string.IsNullOrEmpty(v)).Distinct().ToArray();
        }

        private static void AppendUnique(List<string> target, IEnumerable<string> values)
        {
            if (values == null) return;
            foreach (string value in values)
            {
                if (!string.IsNullOrEmpty(value) && !target.Contains(value)) target.Add(value);
            }
        }

        private static string ResolveProjectPath(string projectRoot, string value)
        {
            if (string.IsNullOrEmpty(value)) return value;
            if (Path.IsPathRooted(value)) return Path.GetFullPath(value);
            return Path.GetFullPath(Path.Combine(projectRoot, value));
        }

        private static List<Avatar> LoadAvatars(string fbxPath)
        {
            List<Avatar> list = new List<Avatar>();
            UnityEngine.Object[] all = AssetDatabase.LoadAllAssetsAtPath(fbxPath);
            if (all != null)
            {
                foreach (UnityEngine.Object obj in all)
                {
                    Avatar avatar = obj as Avatar;
                    if (avatar != null && !list.Contains(avatar)) list.Add(avatar);
                }
            }
            UnityEngine.Object[] reps = AssetDatabase.LoadAllAssetRepresentationsAtPath(fbxPath);
            if (reps != null)
            {
                foreach (UnityEngine.Object obj in reps)
                {
                    Avatar avatar = obj as Avatar;
                    if (avatar != null && !list.Contains(avatar)) list.Add(avatar);
                }
            }
            list.Sort((a, b) => string.CompareOrdinal(a.name, b.name));
            return list;
        }

        private static Avatar SelectAvatar(List<Avatar> avatars)
        {
            if (avatars == null || avatars.Count == 0) return null;
            Avatar best = null;
            foreach (Avatar a in avatars)
            {
                if (a == null) continue;
                if (a.isHuman && a.isValid) return a;
                if (a.isHuman && best == null) best = a;
            }
            if (best != null) return best;
            return avatars[0];
        }

        private static bool IsHumanDescriptionUsable(HumanDescription description, Transform modelRoot)
        {
            if (description.human == null || description.human.Length == 0) return false;
            Dictionary<string, string> byHuman = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (HumanBone hb in description.human)
            {
                if (string.IsNullOrEmpty(hb.humanName) || string.IsNullOrEmpty(hb.boneName)) continue;
                string humanKey = AvatarSetupConfig.CompactName(hb.humanName);
                if (string.IsNullOrEmpty(humanKey)) continue;
                if (byHuman.ContainsKey(humanKey)) return false;
                byHuman[humanKey] = hb.boneName;
            }
            int count = Math.Min(HumanTrait.BoneCount, HumanTrait.BoneName != null ? HumanTrait.BoneName.Length : 0);
            for (int i = 0; i < count; i++)
            {
                HumanBodyBones bone = (HumanBodyBones)i;
                if (bone == HumanBodyBones.LastBone) continue;
                if (!AvatarSetupConfig.IsRequiredHumanBone(bone)) continue;
                string humanName = AvatarSetupConfig.HumanName(bone);
                if (!byHuman.ContainsKey(AvatarSetupConfig.CompactName(humanName)))
                {
                    return false;
                }
            }
            string chest = GetMappedBoneName(byHuman, HumanBodyBones.Chest);
            string spine = GetMappedBoneName(byHuman, HumanBodyBones.Spine);
            string neck = GetMappedBoneName(byHuman, HumanBodyBones.Neck);
            string upperChest = GetMappedBoneName(byHuman, HumanBodyBones.UpperChest);
            if (string.IsNullOrEmpty(chest)) return false;
            if (!string.IsNullOrEmpty(spine) && string.Equals(chest, spine, StringComparison.OrdinalIgnoreCase)) return false;
            if (!string.IsNullOrEmpty(neck) && string.Equals(chest, neck, StringComparison.OrdinalIgnoreCase)) return false;
            if (!string.IsNullOrEmpty(upperChest) && string.Equals(chest, upperChest, StringComparison.OrdinalIgnoreCase)) return false;
            if (AvatarSetupTransformUtil.FindTransform(modelRoot, chest) == null) return false;
            return true;
        }

        private static string GetMappedBoneName(Dictionary<string, string> byHuman, HumanBodyBones bone)
        {
            string value;
            if (byHuman.TryGetValue(AvatarSetupConfig.CompactName(AvatarSetupConfig.HumanName(bone)), out value)) return value;
            if (byHuman.TryGetValue(AvatarSetupConfig.CompactName(bone.ToString()), out value)) return value;
            return "";
        }

        private static bool BuildBestHumanDescription(ModelImporter importer, Transform modelRoot, AvatarSetupMappingResult mapping, AvatarSetupConfig config,
            out HumanDescription chosen, out string chosenConvention, out bool testAvatarValid)
        {
            chosen = default(HumanDescription);
            chosenConvention = "";
            testAvatarValid = false;
            string[] conventions = new[] { "relative_path", "simple_name" };
            foreach (string convention in conventions)
            {
                bool namesUnique;
                HumanDescription desc;
                if (!TryBuildHumanDescription(importer, modelRoot, mapping, convention, out desc, out namesUnique)) continue;
                Avatar test = null;
                bool valid = false;
                try
                {
                    GameObject host = UnityEngine.Object.Instantiate(modelRoot.gameObject);
                    host.hideFlags = HideFlags.HideAndDontSave;
                    try
                    {
                        test = AvatarBuilder.BuildHumanAvatar(host, desc);
                        valid = test != null && test.isHuman && test.isValid;
                    }
                    finally
                    {
                        if (test != null) UnityEngine.Object.DestroyImmediate(test);
                        UnityEngine.Object.DestroyImmediate(host);
                    }
                }
                catch
                {
                    valid = false;
                }
                if (chosenConvention == "")
                {
                    chosen = desc;
                    chosenConvention = convention;
                    testAvatarValid = valid;
                }
                if (valid)
                {
                    chosen = desc;
                    chosenConvention = convention;
                    testAvatarValid = true;
                    break;
                }
            }
            if (chosenConvention == "")
            {
                bool unique;
                TryBuildHumanDescription(importer, modelRoot, mapping, "relative_path", out chosen, out unique);
                chosenConvention = "relative_path";
            }
            return chosenConvention != "";
        }

        private static bool TryBuildHumanDescription(ModelImporter importer, Transform modelRoot, AvatarSetupMappingResult mapping, string convention,
            out HumanDescription description, out bool namesUnique)
        {
            description = importer.humanDescription;
            namesUnique = true;
            List<HumanBone> humanBones = new List<HumanBone>();
            List<string> mappedBoneNames = new List<string>();
            foreach (KeyValuePair<HumanBodyBones, Transform> kv in mapping.mappedTransforms.OrderBy(k => (int)k.Key))
            {
                if (kv.Value == null) continue;
                string boneName = convention == "simple_name" ? kv.Value.name : AvatarSetupTransformUtil.GetRelativePath(modelRoot, kv.Value);
                mappedBoneNames.Add(boneName);
                HumanBone hb = new HumanBone();
                hb.humanName = AvatarSetupConfig.HumanName(kv.Key);
                hb.boneName = boneName;
                HumanLimit limit = new HumanLimit();
                limit.useDefaultValues = true;
                hb.limit = limit;
                humanBones.Add(hb);
            }
            description.human = humanBones.ToArray();

            Transform[] allTransforms = modelRoot.GetComponentsInChildren<Transform>(true);
            HashSet<string> names = new HashSet<string>(StringComparer.Ordinal);
            foreach (Transform t in allTransforms)
            {
                string n = convention == "simple_name" ? (t == modelRoot ? modelRoot.name : t.name) : AvatarSetupTransformUtil.GetRelativePath(modelRoot, t);
                if (string.Equals(convention, "simple_name", StringComparison.Ordinal) && !names.Add(n))
                {
                    namesUnique = false;
                    return false;
                }
            }
            List<SkeletonBone> skeletonBones = new List<SkeletonBone>();
            foreach (Transform t in allTransforms)
            {
                string n = convention == "simple_name" ? (t == modelRoot ? modelRoot.name : t.name) : AvatarSetupTransformUtil.GetRelativePath(modelRoot, t);
                SkeletonBone sb = new SkeletonBone();
                sb.name = n;
                sb.position = t.localPosition;
                sb.rotation = t.localRotation;
                sb.scale = t.localScale;
                skeletonBones.Add(sb);
            }
            description.skeleton = skeletonBones.ToArray();
            if (description.upperArmTwist <= 0f && description.lowerArmTwist <= 0f)
            {
                description.upperArmTwist = 0.5f;
                description.lowerArmTwist = 0.5f;
                description.upperLegTwist = 0.5f;
                description.lowerLegTwist = 0.5f;
                description.armStretch = 0.05f;
                description.legStretch = 0.05f;
            }
            return true;
        }

        private static bool ValidateAvatarHumanDescription(Avatar avatar, Transform modelRoot, Transform expectedChest, out List<string> errors)
        {
            errors = new List<string>();
            if (avatar == null)
            {
                errors.Add("Avatar is null.");
                return false;
            }
            HumanDescription hd = avatar.humanDescription;
            if (hd.human == null || hd.human.Length == 0)
            {
                errors.Add("Generated Avatar has an empty HumanDescription.human array.");
                return false;
            }
            Dictionary<string, string> byHuman = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            HashSet<string> sourceBones = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (HumanBone hb in hd.human)
            {
                if (string.IsNullOrEmpty(hb.humanName) || string.IsNullOrEmpty(hb.boneName)) continue;
                string key = AvatarSetupConfig.CompactName(hb.humanName);
                if (byHuman.ContainsKey(key)) errors.Add("Generated Avatar contains duplicate human mapping for " + hb.humanName);
                byHuman[key] = hb.boneName;
                if (!sourceBones.Add(hb.boneName))
                    errors.Add("Generated Avatar maps the same source bone to multiple human bones: " + hb.boneName);
            }
            int count = Math.Min(HumanTrait.BoneCount, HumanTrait.BoneName != null ? HumanTrait.BoneName.Length : 0);
            for (int i = 0; i < count; i++)
            {
                HumanBodyBones bone = (HumanBodyBones)i;
                if (bone == HumanBodyBones.LastBone) continue;
                if (!AvatarSetupConfig.IsRequiredHumanBone(bone)) continue;
                string humanName = AvatarSetupConfig.HumanName(bone);
                if (!byHuman.ContainsKey(AvatarSetupConfig.CompactName(humanName)))
                    errors.Add("Generated Avatar is missing required human mapping: " + humanName);
            }
            string chest = GetMappedBoneName(byHuman, HumanBodyBones.Chest);
            string spine = GetMappedBoneName(byHuman, HumanBodyBones.Spine);
            string neck = GetMappedBoneName(byHuman, HumanBodyBones.Neck);
            string upperChest = GetMappedBoneName(byHuman, HumanBodyBones.UpperChest);
            if (string.IsNullOrEmpty(chest))
            {
                errors.Add("Generated Avatar has no Chest mapping in HumanDescription.");
            }
            else
            {
                Transform resolvedChest = AvatarSetupTransformUtil.FindTransform(modelRoot, chest);
                if (expectedChest != null && resolvedChest != expectedChest)
                    errors.Add("Generated Avatar Chest resolves to '" + chest + "', not the expected source chest bone.");
                if (!string.IsNullOrEmpty(spine) && string.Equals(chest, spine, StringComparison.OrdinalIgnoreCase))
                    errors.Add("Generated Avatar Chest mapping duplicates Spine.");
                if (!string.IsNullOrEmpty(neck) && string.Equals(chest, neck, StringComparison.OrdinalIgnoreCase))
                    errors.Add("Generated Avatar Chest mapping duplicates Neck.");
                if (!string.IsNullOrEmpty(upperChest) && string.Equals(chest, upperChest, StringComparison.OrdinalIgnoreCase))
                    errors.Add("Generated Avatar Chest mapping duplicates UpperChest.");
            }
            return errors.Count == 0;
        }

        private static bool EnforceVRChatMeshImportSettings(ModelImporter importer)
        {
            if (importer == null) return false;
            bool changed = false;
            if (!importer.isReadable)
            {
                importer.isReadable = true;
                changed = true;
            }
            try
            {
                SerializedObject serialized = new SerializedObject(importer);
                serialized.Update();
                SerializedProperty legacy = serialized.FindProperty(
                    "legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes");
                if (legacy != null && legacy.propertyType == SerializedPropertyType.Boolean)
                {
                    if (!legacy.boolValue)
                    {
                        legacy.boolValue = true;
                        serialized.ApplyModifiedPropertiesWithoutUndo();
                        changed = true;
                    }
                }
                else
                {
                    System.Reflection.PropertyInfo prop = typeof(ModelImporter).GetProperty(
                        "legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes",
                        System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Instance);
                    if (prop != null && prop.CanRead && prop.CanWrite && prop.PropertyType == typeof(bool))
                    {
                        bool current = (bool)prop.GetValue(importer, null);
                        if (!current)
                        {
                            prop.SetValue(importer, true, null);
                            changed = true;
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                Debug.LogWarning("[UnityAvatarSetup] Failed to enable Legacy Blendshape Normals: " + ex.Message);
            }
            return changed;
        }

        private static void TryRollbackImporter(string fbxPath, ModelImporterAnimationType animationType, ModelImporterAvatarSetup avatarSetup,
            HumanDescription humanDescription, bool autoGenerate)
        {
            try
            {
                ModelImporter importer = AssetImporter.GetAtPath(fbxPath) as ModelImporter;
                if (importer == null) return;
                importer.animationType = animationType;
                importer.avatarSetup = avatarSetup;
                importer.autoGenerateAvatarMappingIfUnspecified = autoGenerate;
                importer.humanDescription = humanDescription;
                EditorUtility.SetDirty(importer);
                importer.SaveAndReimport();
            }
            catch (Exception ex)
            {
                Debug.LogWarning("[UnityAvatarSetup] Failed to rollback ModelImporter settings: " + ex.Message);
            }
        }
    }
}
