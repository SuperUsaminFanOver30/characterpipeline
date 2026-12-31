using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

namespace UnityAvatarSetup.Editor
{
    public static class VRChatAvatarDescriptorConfigurator
    {
        internal sealed class AvatarRootResolution
        {
            public GameObject root;
            public string resolution = "";
            public string error = "";
            public bool requiresReview = false;
            public bool prefabRootHasAnimator = false;
            public List<AvatarSetupAnimatorCandidate> candidates = new List<AvatarSetupAnimatorCandidate>();
        }

        private sealed class AvatarViewContext
        {
            public GameObject avatarRoot;
            public Animator animator;
            public Avatar avatar;
            public Transform head;
            public Vector3 headLocal;
            public bool eyesUsed;
            public Transform leftEye;
            public Transform rightEye;
            public string viewpointSource;
            public Vector3 viewPositionLocal;
            public Vector3 boundsMinLocal;
            public Vector3 boundsMaxLocal;
            public float heightLocal;
            public bool boundsFromRenderers;
        }

        public static AvatarSetupVRChatReport Configure(AvatarSetupConfig config, AvatarSetupReport report, bool dryRun, bool vrchatOnly)
        {
            AvatarSetupVRChatReport hr = new AvatarSetupVRChatReport();
            hr.dry_run = dryRun;
            hr.prefab_path = config.target.prefab_path;
            hr.descriptor_type = config.vrchat.descriptor_type_full_name;
            report.vrchat = hr;
            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();

            AvatarSetupVRChatSdkInfo sdk = AvatarSetupVRChatSdkAdapter.Detect(config.vrchat.descriptor_type_full_name);
            hr.sdk_status = sdk.status;
            hr.sdk_assembly = sdk.assemblyName ?? "";
            hr.sdk_package_name = sdk.packageName ?? "";
            hr.sdk_package_version = sdk.packageVersion ?? "";
            report.AddCheck("vrchat_sdk_detection", sdk.available ? AvatarSetupStatus.Passed : AvatarSetupStatus.Unavailable, sdk.details);
            if (!sdk.available)
            {
                string sdkMessage = sdk.details;
                if (vrchatOnly || config.run.require_vrchat_sdk) errors.Add(sdkMessage);
                else warnings.Add(sdkMessage);
                hr.prefab_resolution = "not_analyzed_sdk_unavailable";
                hr.status = AvatarSetupStatus.Unavailable;
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                report.AddCheck("vrchat_descriptor", AvatarSetupStatus.Unavailable,
                    "Actual VRChat SDK descriptor type was not found in loaded assemblies; no component was created or modified (no fake/replacement component).");
                return hr;
            }

            string resolution;
            string prefabPath;
            if (!ResolvePrefabPath(config, out prefabPath, out resolution, errors))
            {
                hr.prefab_resolution = "unresolved";
                hr.status = AvatarSetupStatus.Failed;
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                report.AddCheck("vrchat_prefab_resolution", AvatarSetupStatus.Failed, string.Join("; ", errors.ToArray()));
                return hr;
            }
            hr.prefab_path = prefabPath;
            hr.prefab_resolution = resolution;

            bool prefabExists = !string.IsNullOrEmpty(prefabPath) && AssetDatabase.LoadAssetAtPath<GameObject>(prefabPath) != null;
            if (!prefabExists)
            {
                if (!config.target.create_prefab_if_missing)
                {
                    errors.Add("Target prefab does not exist: " + prefabPath + " (set target.create_prefab_if_missing=true to construct it from the FBX).");
                    hr.status = AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    report.AddCheck("vrchat_prefab_resolution", AvatarSetupStatus.Failed, errors[errors.Count - 1]);
                    return hr;
                }
                if (dryRun)
                {
                    warnings.Add("Target prefab is missing; dry-run would construct it from the FBX at " + prefabPath + ".");
                    hr.status = AvatarSetupStatus.DryRun;
                    hr.prefab_resolution = resolution + "+would_create";
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    report.AddCheck("vrchat_prefab_resolution", AvatarSetupStatus.DryRun, "Would create prefab from FBX: " + prefabPath);
                    return hr;
                }
                if (!CreatePrefabFromFbx(config.source_fbx_path, prefabPath, errors))
                {
                    hr.status = AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    report.AddCheck("vrchat_prefab_resolution", AvatarSetupStatus.Failed, string.Join("; ", errors.ToArray()));
                    return hr;
                }
                prefabExists = true;
                resolution = resolution + "+created_from_fbx";
                hr.prefab_resolution = resolution;
                warnings.Add("Constructed missing prefab from source FBX: " + prefabPath);
                report.AddCheck("vrchat_prefab_construction", AvatarSetupStatus.Passed, "Created prefab from FBX: " + prefabPath);
            }
            report.AddCheck("vrchat_prefab_resolution", AvatarSetupStatus.Passed, "Prefab=" + prefabPath + " via " + resolution);

            Component descriptor = null;
            bool descriptorExistedBefore = false;
            bool descriptorCreated = false;
            bool descriptorUpdated = false;
            bool saveNeeded = false;
            Vector3 finalExpectedView = Vector3.zero;
            List<string> beforeSnapshot = null;
            string resolvedPropertyName = config.vrchat.view_position_property_name;
            bool hadExistingDescriptor = false;
            bool plannedPreserve = false;
            bool plannedWrite = false;

            GameObject root = PrefabUtility.LoadPrefabContents(prefabPath);
            try
            {
                if (root == null)
                {
                    errors.Add("Failed to load prefab contents: " + prefabPath);
                    hr.status = AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    return hr;
                }
                AvatarRootResolution rootResolution = ResolveAvatarRoot(root, config, true);
                PopulateRootDiagnostics(hr, rootResolution);
                if (rootResolution.root == null)
                {
                    errors.Add(rootResolution.error);
                    hr.status = rootResolution.requiresReview ? AvatarSetupStatus.RequiresReview : AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    report.AddCheck("vrchat_avatar_root", hr.status, rootResolution.error);
                    return hr;
                }
                GameObject avatarRoot = rootResolution.root;
                if (string.Equals(rootResolution.resolution, "unique_child_animator", StringComparison.Ordinal))
                {
                    warnings.Add("Prefab root '" + root.name + "' has no Animator; using unique child Animator '" +
                        AvatarSetupTransformUtil.GetRelativePath(root.transform, avatarRoot.transform) + "' as avatar root (root_resolution=auto_unique_child).");
                }
                hr.avatar_root_path = AvatarSetupTransformUtil.GetRelativePath(root.transform, avatarRoot.transform);
                hr.avatar_root_name = avatarRoot.name;
                report.AddCheck("vrchat_avatar_root", AvatarSetupStatus.Passed,
                    "Resolved avatar root '" + hr.avatar_root_path + "' via " + rootResolution.resolution +
                    " (prefab_root_has_animator=" + rootResolution.prefabRootHasAnimator +
                    ", animator_candidates=" + rootResolution.candidates.Count + ").");

                List<string> analysisWarnings = new List<string>();
                List<string> analysisErrors = new List<string>();
                AvatarViewContext ctx = AnalyzeAvatar(avatarRoot, config, analysisWarnings, analysisErrors);
                AddUnique(warnings, analysisWarnings);
                if (analysisErrors.Count > 0 || ctx == null)
                {
                    AppendUnique(errors, analysisErrors);
                    hr.head_bone_valid = ctx != null && ctx.head != null;
                    hr.status = AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    report.AddCheck("vrchat_head_bone", AvatarSetupStatus.Failed, string.Join("; ", analysisErrors.ToArray()));
                    return hr;
                }
                PopulateViewFields(hr, ctx, config);

                // Head validation before any descriptor modification.
                hr.head_bone_valid = ctx.head != null && AvatarSetupTransformUtil.IsStrictDescendant(ctx.head, ctx.avatarRoot.transform);
                hr.head_bone_path = AvatarSetupTransformUtil.GetRelativePath(ctx.avatarRoot.transform, ctx.head);
                hr.head_bone_name = ctx.head.name;
                if (!hr.head_bone_valid)
                {
                    errors.Add("Humanoid Head bone is missing or does not belong to the intended avatar hierarchy; descriptor viewpoint configuration stopped.");
                    hr.status = AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    report.AddCheck("vrchat_head_bone", AvatarSetupStatus.Failed, errors[errors.Count - 1]);
                    return hr;
                }
                report.AddCheck("vrchat_head_bone", AvatarSetupStatus.Passed,
                    "Animator.GetBoneTransform(HumanBodyBones.Head) -> " + hr.head_bone_path + " (local " + Vector3ToString(ctx.headLocal) + ")");
                report.AddCheck("vrchat_view_position_plan", AvatarSetupStatus.Passed,
                    "source=" + ctx.viewpointSource + ", computed local=" + Vector3ToString(ctx.viewPositionLocal) +
                    ", boundsY=[" + ctx.boundsMinLocal.y.ToString("F4") + "," + ctx.boundsMaxLocal.y.ToString("F4") + "], height=" + ctx.heightLocal.ToString("F4") +
                    ", finite=" + hr.view_position_finite + ", withinBounds=" + hr.view_position_within_bounds +
                    ", relativeToHead=" + hr.view_position_relative_to_head);

                if (!sdk.available)
                {
                    hr.status = AvatarSetupStatus.Unavailable;
                    hr.descriptor_exists_after = false;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    report.AddCheck("vrchat_descriptor", AvatarSetupStatus.Unavailable, "VRChat SDK unavailable; no component created or modified.");
                    return hr;
                }

                Component[] rootDescriptors = avatarRoot.GetComponents(sdk.descriptorType);
                if (rootDescriptors.Length > 1)
                {
                    errors.Add("Avatar root already has multiple VRC Avatar Descriptor components; refusing to create another duplicate.");
                    hr.status = AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    return hr;
                }
                Component[] allDescriptors = avatarRoot.GetComponentsInChildren(sdk.descriptorType, true);
                if (rootDescriptors.Length == 0 && allDescriptors.Length > 0)
                {
                    errors.Add("A VRC Avatar Descriptor exists only on a child object; refusing to create a duplicate on the root or move the existing component automatically.");
                    hr.status = AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    return hr;
                }
                descriptor = rootDescriptors.Length == 1 ? rootDescriptors[0] : null;
                descriptorExistedBefore = descriptor != null;
                hadExistingDescriptor = descriptorExistedBefore;
                hr.descriptor_existed_before = descriptorExistedBefore;

                Vector3 existingView = Vector3.zero;
                bool existingViewFound = false;
                string existingPropertyUsed = "";
                if (descriptor != null)
                {
                    SerializedObject existingSo = new SerializedObject(descriptor);
                    SerializedProperty vp = AvatarSetupVRChatSdkAdapter.FindViewPositionProperty(existingSo, config.vrchat.view_position_property_name, out existingPropertyUsed);
                    if (vp == null)
                    {
                        errors.Add("Existing VRC Avatar Descriptor has no serialized Vector3 property matching '" + config.vrchat.view_position_property_name + "'.");
                        hr.status = AvatarSetupStatus.Failed;
                        Finish(hr, warnings, errors);
                        report.vrchat_status = hr.status;
                        return hr;
                    }
                    resolvedPropertyName = existingPropertyUsed;
                    hr.descriptor_property_name = resolvedPropertyName;
                    existingView = vp.vector3Value;
                    existingViewFound = true;
                    beforeSnapshot = AvatarSetupVRChatSdkAdapter.SnapshotSerializedFields(existingSo, resolvedPropertyName);
                    if (config.vrchat.overwrite_existing_descriptor_settings)
                    {
                        plannedWrite = true;
                    }
                    else if (existingViewFound && IsValidViewPosition(existingView, ctx, config))
                    {
                        plannedPreserve = true;
                        finalExpectedView = existingView;
                    }
                    else
                    {
                        plannedWrite = true;
                        warnings.Add("Existing descriptor ViewPosition is invalid/unset or outside reasonable head/bounds; updating it.");
                    }
                }
                else
                {
                    plannedWrite = true;
                }

                hr.existing_descriptor_settings_evaluated = true;
                hr.existing_descriptor_settings_preserved = true;
                if (plannedWrite) finalExpectedView = ctx.viewPositionLocal;

                if (dryRun)
                {
                    hr.descriptor_created = descriptor == null;
                    hr.descriptor_updated = descriptor != null && plannedWrite;
                    hr.descriptor_view_preserved = plannedPreserve;
                    hr.descriptor_exists_after = descriptor != null;
                    hr.view_position_written = false;
                    hr.view_position_local = AvatarSetupConfig.ToArray3(plannedPreserve ? existingView : ctx.viewPositionLocal);
                    hr.view_position_finite = IsFinite(plannedPreserve ? existingView : ctx.viewPositionLocal);
                    hr.view_position_within_bounds = IsWithinBounds(plannedPreserve ? existingView : ctx.viewPositionLocal, ctx, config);
                    hr.view_position_relative_to_head = IsWithinHeadDistance(plannedPreserve ? existingView : ctx.viewPositionLocal, ctx, config);
                    hr.view_position_matches_expected = !plannedPreserve ||
                        Vector3.Distance(existingView, ctx.viewPositionLocal) <= Mathf.Max(1e-4f * ctx.heightLocal, 1e-5f);
                    hr.status = AvatarSetupStatus.DryRun;
                    warnings.Add(plannedPreserve
                        ? "Dry-run: existing valid descriptor would be preserved (overwrite_existing_descriptor_settings=false)."
                        : (descriptor == null
                            ? "Dry-run: would add VRChat Avatar Descriptor and set ViewPosition=" + Vector3ToString(ctx.viewPositionLocal) + "."
                            : "Dry-run: would update ViewPosition=" + Vector3ToString(ctx.viewPositionLocal) + "."));
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    report.AddCheck("vrchat_descriptor_plan", AvatarSetupStatus.DryRun,
                        plannedPreserve ? "Preserve existing valid ViewPosition " + Vector3ToString(existingView) : "Set ViewPosition " + Vector3ToString(ctx.viewPositionLocal));
                    return hr;
                }

                if (plannedWrite)
                {
                    if (descriptor == null)
                    {
                        descriptor = avatarRoot.AddComponent(sdk.descriptorType);
                        if (descriptor == null)
                        {
                            errors.Add("Failed to add VRC Avatar Descriptor component of type " + sdk.descriptorType.FullName + ".");
                            hr.status = AvatarSetupStatus.Failed;
                            Finish(hr, warnings, errors);
                            report.vrchat_status = hr.status;
                            return hr;
                        }
                        descriptorCreated = true;
                    }
                    else
                    {
                        descriptorUpdated = true;
                    }
                    SerializedObject so = new SerializedObject(descriptor);
                    so.Update();
                    string propertyUsed;
                    SerializedProperty prop = AvatarSetupVRChatSdkAdapter.FindViewPositionProperty(so, config.vrchat.view_position_property_name, out propertyUsed);
                    if (prop == null)
                    {
                        errors.Add("Installed VRC Avatar Descriptor type has no serialized Vector3 property matching '" + config.vrchat.view_position_property_name + "'.");
                        if (descriptorCreated && descriptor != null) UnityEngine.Object.DestroyImmediate(descriptor);
                        hr.status = AvatarSetupStatus.Failed;
                        Finish(hr, warnings, errors);
                        report.vrchat_status = hr.status;
                        return hr;
                    }
                    resolvedPropertyName = propertyUsed;
                    hr.descriptor_property_name = resolvedPropertyName;
                    prop.vector3Value = ctx.viewPositionLocal;
                    so.ApplyModifiedPropertiesWithoutUndo();
                    EditorUtility.SetDirty(descriptor);
                    saveNeeded = true;
                    hr.view_position_written = true;
                    hr.view_position_local = AvatarSetupConfig.ToArray3(ctx.viewPositionLocal);
                }
                else
                {
                    hr.descriptor_property_name = resolvedPropertyName;
                    hr.view_position_local = AvatarSetupConfig.ToArray3(existingView);
                }
                hr.descriptor_created = descriptorCreated;
                hr.descriptor_updated = descriptorUpdated;
                hr.descriptor_view_preserved = plannedPreserve;
                hr.descriptor_exists_after = descriptor != null;
                hr.view_position_finite = IsFinite(finalExpectedView);
                hr.view_position_within_bounds = IsWithinBounds(finalExpectedView, ctx, config);
                hr.view_position_relative_to_head = IsWithinHeadDistance(finalExpectedView, ctx, config);

                if (saveNeeded)
                {
                    GameObject saved = PrefabUtility.SaveAsPrefabAsset(root, prefabPath);
                    if (saved == null)
                    {
                        errors.Add("PrefabUtility.SaveAsPrefabAsset returned null while saving: " + prefabPath);
                        hr.status = AvatarSetupStatus.Failed;
                        Finish(hr, warnings, errors);
                        report.vrchat_status = hr.status;
                        return hr;
                    }
                    AssetDatabase.SaveAssets();
                }
            }
            finally
            {
                if (root != null) PrefabUtility.UnloadPrefabContents(root);
            }

            if (errors.Count > 0)
            {
                hr.status = AvatarSetupStatus.Failed;
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                return hr;
            }

            // Fresh prefab verification (and fresh Unity load of saved YAML state).
            List<string> verifyErrors = new List<string>();
            List<string> changedFields = new List<string>();
            bool verified = VerifyPrefab(prefabPath, config, sdk.descriptorType, finalExpectedView,
                beforeSnapshot, hadExistingDescriptor, hr, verifyErrors, changedFields, new List<string>());
            if (verifyErrors.Count > 0 || !verified)
            {
                AppendUnique(errors, verifyErrors);
                hr.status = AvatarSetupStatus.Failed;
                report.AddCheck("vrchat_final_validation", AvatarSetupStatus.Failed, string.Join("; ", errors.ToArray()));
            }
            else
            {
                hr.status = AvatarSetupStatus.Passed;
                report.AddCheck("vrchat_descriptor", AvatarSetupStatus.Passed,
                    (hr.descriptor_created ? "Created" : (hr.descriptor_updated ? "Updated" : "Preserved")) +
                    " descriptor on intended root '" + hr.avatar_root_path + "' (property=" + hr.descriptor_property_name + ", view=" + Vector3ToString(AvatarSetupConfig.ToVector3(hr.view_position_local)) + ").");
                report.AddCheck("vrchat_final_validation", AvatarSetupStatus.Passed,
                    "Reloaded prefab verified: descriptor on intended root, Head valid, ViewPosition finite/in-bounds/relative to Head, other descriptor fields preserved=" + hr.existing_descriptor_settings_preserved + ".");
            }
            hr.existing_descriptor_settings_preserved = changedFields.Count == 0;
            hr.changed_descriptor_fields = changedFields.ToArray();
            Finish(hr, warnings, errors);
            report.vrchat_status = hr.status;
            return hr;
        }

        public static AvatarSetupVRChatReport ConfigureSceneObject(AvatarSetupConfig config, AvatarSetupReport report, GameObject avatarRoot, bool dryRun, bool vrchatOnly)
        {
            AvatarSetupVRChatReport hr = new AvatarSetupVRChatReport();
            hr.dry_run = dryRun;
            hr.descriptor_type = config.vrchat.descriptor_type_full_name;
            hr.scene_object = true;
            hr.view_position_coordinate_space = "avatar_root_local";
            report.vrchat = hr;
            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();

            AvatarSetupVRChatSdkInfo sdk = AvatarSetupVRChatSdkAdapter.Detect(config.vrchat.descriptor_type_full_name);
            hr.sdk_status = sdk.status;
            hr.sdk_assembly = sdk.assemblyName ?? "";
            hr.sdk_package_name = sdk.packageName ?? "";
            hr.sdk_package_version = sdk.packageVersion ?? "";
            report.AddCheck("vrchat_sdk_detection", sdk.available ? AvatarSetupStatus.Passed : AvatarSetupStatus.Unavailable, sdk.details);
            if (!sdk.available)
            {
                string sdkMessage = sdk.details;
                if (vrchatOnly || config.run.require_vrchat_sdk) errors.Add(sdkMessage);
                else warnings.Add(sdkMessage);
                hr.prefab_resolution = "scene_object_sdk_unavailable";
                hr.status = AvatarSetupStatus.Unavailable;
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                report.AddCheck("vrchat_descriptor", AvatarSetupStatus.Unavailable,
                    "Actual VRChat SDK descriptor type was not found in loaded assemblies; no scene component was created or modified.");
                return hr;
            }
            if (avatarRoot == null)
            {
                errors.Add("Intended avatar root GameObject is null.");
                hr.status = AvatarSetupStatus.Failed;
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                return hr;
            }
            hr.avatar_root_name = avatarRoot.name;
            Transform sceneRoot = avatarRoot.transform;
            while (sceneRoot.parent != null) sceneRoot = sceneRoot.parent;
            hr.avatar_root_path = AvatarSetupTransformUtil.GetRelativePath(sceneRoot, avatarRoot.transform);
            PopulateSceneRootDiagnostics(hr, avatarRoot);
            if (avatarRoot.scene.IsValid())
            {
                hr.scene_path = !string.IsNullOrEmpty(avatarRoot.scene.path) ? avatarRoot.scene.path : avatarRoot.scene.name;
            }

            List<string> analysisWarnings = new List<string>();
            List<string> analysisErrors = new List<string>();
            AvatarViewContext ctx = AnalyzeAvatar(avatarRoot, config, analysisWarnings, analysisErrors);
            AddUnique(warnings, analysisWarnings);
            if (analysisErrors.Count > 0 || ctx == null)
            {
                AppendUnique(errors, analysisErrors);
                hr.head_bone_valid = ctx != null && ctx.head != null;
                hr.status = AvatarSetupStatus.Failed;
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                report.AddCheck("vrchat_head_bone", AvatarSetupStatus.Failed, string.Join("; ", analysisErrors.ToArray()));
                return hr;
            }
            PopulateViewFields(hr, ctx, config);
            hr.view_position_coordinate_space = "avatar_root_local";
            hr.head_bone_valid = ctx.head != null && AvatarSetupTransformUtil.IsStrictDescendant(ctx.head, ctx.avatarRoot.transform);
            hr.head_bone_path = AvatarSetupTransformUtil.GetRelativePath(ctx.avatarRoot.transform, ctx.head);
            hr.head_bone_name = ctx.head.name;
            if (!hr.head_bone_valid)
            {
                errors.Add("Humanoid Head bone is missing or does not belong to the intended avatar hierarchy; descriptor viewpoint configuration stopped.");
                hr.status = AvatarSetupStatus.Failed;
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                report.AddCheck("vrchat_head_bone", AvatarSetupStatus.Failed, errors[errors.Count - 1]);
                return hr;
            }
            report.AddCheck("vrchat_head_bone", AvatarSetupStatus.Passed,
                "Animator.GetBoneTransform(HumanBodyBones.Head) -> " + hr.head_bone_path + " (local " + Vector3ToString(ctx.headLocal) + ")");
            report.AddCheck("vrchat_view_position_plan", AvatarSetupStatus.Passed,
                "source=" + ctx.viewpointSource + ", computed local=" + Vector3ToString(ctx.viewPositionLocal) +
                ", boundsY=[" + ctx.boundsMinLocal.y.ToString("F4") + "," + ctx.boundsMaxLocal.y.ToString("F4") + "], height=" + ctx.heightLocal.ToString("F4") +
                ", finite=" + hr.view_position_finite + ", withinBounds=" + hr.view_position_within_bounds +
                ", relativeToHead=" + hr.view_position_relative_to_head);

            Component[] rootDescriptors = avatarRoot.GetComponents(sdk.descriptorType);
            if (rootDescriptors.Length > 1)
            {
                errors.Add("Avatar root already has multiple VRC Avatar Descriptor components; refusing to create another duplicate.");
                hr.status = AvatarSetupStatus.Failed;
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                return hr;
            }
            Component[] allDescriptors = avatarRoot.GetComponentsInChildren(sdk.descriptorType, true);
            if (rootDescriptors.Length == 0 && allDescriptors.Length > 0)
            {
                errors.Add("A VRC Avatar Descriptor exists only on a child object; refusing to create a duplicate on the root or move the existing component automatically.");
                hr.status = AvatarSetupStatus.Failed;
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                return hr;
            }
            Component descriptor = rootDescriptors.Length == 1 ? rootDescriptors[0] : null;
            bool hadExistingDescriptor = descriptor != null;
            hr.descriptor_existed_before = hadExistingDescriptor;
            Vector3 existingView = Vector3.zero;
            bool existingViewFound = false;
            string resolvedPropertyName = config.vrchat.view_position_property_name;
            List<string> beforeSnapshot = null;
            bool plannedPreserve = false;
            bool plannedWrite = false;
            Vector3 finalExpectedView = Vector3.zero;
            if (descriptor != null)
            {
                SerializedObject existingSo = new SerializedObject(descriptor);
                string existingPropertyUsed;
                SerializedProperty vp = AvatarSetupVRChatSdkAdapter.FindViewPositionProperty(existingSo, config.vrchat.view_position_property_name, out existingPropertyUsed);
                if (vp == null)
                {
                    errors.Add("Existing VRC Avatar Descriptor has no serialized Vector3 property matching '" + config.vrchat.view_position_property_name + "'.");
                    hr.status = AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    return hr;
                }
                resolvedPropertyName = existingPropertyUsed;
                hr.descriptor_property_name = resolvedPropertyName;
                existingView = vp.vector3Value;
                existingViewFound = true;
                beforeSnapshot = AvatarSetupVRChatSdkAdapter.SnapshotSerializedFields(existingSo, resolvedPropertyName);
                if (config.vrchat.overwrite_existing_descriptor_settings)
                {
                    plannedWrite = true;
                }
                else if (existingViewFound && IsValidViewPosition(existingView, ctx, config))
                {
                    plannedPreserve = true;
                    finalExpectedView = existingView;
                }
                else
                {
                    plannedWrite = true;
                    warnings.Add("Existing descriptor ViewPosition is invalid/unset or outside reasonable head/bounds; updating it.");
                }
            }
            else
            {
                plannedWrite = true;
            }
            hr.existing_descriptor_settings_evaluated = true;
            hr.existing_descriptor_settings_preserved = true;
            if (plannedWrite) finalExpectedView = ctx.viewPositionLocal;

            if (dryRun)
            {
                hr.descriptor_created = descriptor == null;
                hr.descriptor_updated = descriptor != null && plannedWrite;
                hr.descriptor_view_preserved = plannedPreserve;
                hr.descriptor_exists_after = descriptor != null;
                hr.view_position_written = false;
                hr.view_position_local = AvatarSetupConfig.ToArray3(plannedPreserve ? existingView : ctx.viewPositionLocal);
                hr.view_position_finite = IsFinite(plannedPreserve ? existingView : ctx.viewPositionLocal);
                hr.view_position_within_bounds = IsWithinBounds(plannedPreserve ? existingView : ctx.viewPositionLocal, ctx, config);
                hr.view_position_relative_to_head = IsWithinHeadDistance(plannedPreserve ? existingView : ctx.viewPositionLocal, ctx, config);
                hr.status = AvatarSetupStatus.DryRun;
                warnings.Add(plannedPreserve
                    ? "Scene dry-run: existing valid descriptor would be preserved (overwrite_existing_descriptor_settings=false)."
                    : (descriptor == null
                        ? "Scene dry-run: would add VRChat Avatar Descriptor and set ViewPosition=" + Vector3ToString(ctx.viewPositionLocal) + "."
                        : "Scene dry-run: would update ViewPosition=" + Vector3ToString(ctx.viewPositionLocal) + "."));
                Finish(hr, warnings, errors);
                report.vrchat_status = hr.status;
                report.AddCheck("vrchat_descriptor_plan", AvatarSetupStatus.DryRun,
                    plannedPreserve ? "Preserve existing valid ViewPosition " + Vector3ToString(existingView) : "Set ViewPosition " + Vector3ToString(ctx.viewPositionLocal));
                return hr;
            }

            bool descriptorCreated = false;
            bool descriptorUpdated = false;
            if (plannedWrite)
            {
                if (descriptor == null)
                {
                    descriptor = Undo.AddComponent(avatarRoot, sdk.descriptorType);
                    if (descriptor == null)
                    {
                        errors.Add("Failed to add VRC Avatar Descriptor component of type " + sdk.descriptorType.FullName + ".");
                        hr.status = AvatarSetupStatus.Failed;
                        Finish(hr, warnings, errors);
                        report.vrchat_status = hr.status;
                        return hr;
                    }
                    descriptorCreated = true;
                }
                else
                {
                    Undo.RecordObject(descriptor, "Update VRChat Avatar Descriptor View Position");
                    descriptorUpdated = true;
                }
                SerializedObject so = new SerializedObject(descriptor);
                so.Update();
                string propertyUsed;
                SerializedProperty prop = AvatarSetupVRChatSdkAdapter.FindViewPositionProperty(so, config.vrchat.view_position_property_name, out propertyUsed);
                if (prop == null)
                {
                    errors.Add("Installed VRC Avatar Descriptor type has no serialized Vector3 property matching '" + config.vrchat.view_position_property_name + "'.");
                    if (descriptorCreated && descriptor != null) Undo.DestroyObjectImmediate(descriptor);
                    hr.status = AvatarSetupStatus.Failed;
                    Finish(hr, warnings, errors);
                    report.vrchat_status = hr.status;
                    return hr;
                }
                resolvedPropertyName = propertyUsed;
                hr.descriptor_property_name = resolvedPropertyName;
                prop.vector3Value = ctx.viewPositionLocal;
                so.ApplyModifiedProperties();
                if (PrefabUtility.IsPartOfPrefabInstance(descriptor))
                    PrefabUtility.RecordPrefabInstancePropertyModifications(descriptor);
                EditorUtility.SetDirty(descriptor);
                EditorUtility.SetDirty(avatarRoot);
                if (avatarRoot.scene.IsValid())
                {
                    EditorSceneManager.MarkSceneDirty(avatarRoot.scene);
                    hr.scene_marked_dirty = true;
                }
                hr.undo_recorded = true;
                hr.view_position_written = true;
                hr.view_position_local = AvatarSetupConfig.ToArray3(ctx.viewPositionLocal);
            }
            else
            {
                hr.descriptor_property_name = resolvedPropertyName;
                hr.view_position_local = AvatarSetupConfig.ToArray3(existingView);
            }
            hr.descriptor_created = descriptorCreated;
            hr.descriptor_updated = descriptorUpdated;
            hr.descriptor_view_preserved = plannedPreserve;
            hr.descriptor_exists_after = descriptor != null;
            hr.view_position_finite = IsFinite(finalExpectedView);
            hr.view_position_within_bounds = IsWithinBounds(finalExpectedView, ctx, config);
            hr.view_position_relative_to_head = IsWithinHeadDistance(finalExpectedView, ctx, config);

            List<string> verifyErrors = new List<string>();
            List<string> changedFields = new List<string>();
            bool verified = VerifySceneDescriptor(avatarRoot, config, sdk.descriptorType, finalExpectedView,
                beforeSnapshot, hadExistingDescriptor, hr, verifyErrors, changedFields);
            if (verifyErrors.Count > 0 || !verified)
            {
                AppendUnique(errors, verifyErrors);
                hr.status = AvatarSetupStatus.Failed;
                report.AddCheck("vrchat_final_validation", AvatarSetupStatus.Failed, string.Join("; ", verifyErrors.ToArray()));
            }
            else
            {
                hr.status = AvatarSetupStatus.Passed;
                report.AddCheck("vrchat_descriptor", AvatarSetupStatus.Passed,
                    (hr.descriptor_created ? "Created" : (hr.descriptor_updated ? "Updated" : "Preserved")) +
                    " scene descriptor on intended root '" + hr.avatar_root_path + "' (property=" + hr.descriptor_property_name + ", view=" + Vector3ToString(AvatarSetupConfig.ToVector3(hr.view_position_local)) + ").");
                report.AddCheck("vrchat_final_validation", AvatarSetupStatus.Passed,
                    "Scene object verified: descriptor on intended root, Head valid, ViewPosition finite/in-bounds/relative to Head, other descriptor fields preserved=" + hr.existing_descriptor_settings_preserved + ".");
            }
            hr.existing_descriptor_settings_preserved = changedFields.Count == 0;
            hr.changed_descriptor_fields = changedFields.ToArray();
            Finish(hr, warnings, errors);
            report.vrchat_status = hr.status;
            return hr;
        }

        private static bool VerifySceneDescriptor(GameObject avatarRoot, AvatarSetupConfig config, Type descriptorType,
            Vector3 expectedView, List<string> beforeSnapshot, bool hadExistingDescriptor, AvatarSetupVRChatReport hr,
            List<string> verifyErrors, List<string> changedFields)
        {
            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();
            AvatarViewContext ctx = AnalyzeAvatar(avatarRoot, config, warnings, errors);
            if (ctx == null || errors.Count > 0)
            {
                AppendUnique(verifyErrors, errors);
                return false;
            }
            PopulateViewFields(hr, ctx, config);
            hr.head_bone_valid = true;
            hr.head_bone_path = AvatarSetupTransformUtil.GetRelativePath(avatarRoot.transform, ctx.head);
            hr.head_bone_name = ctx.head.name;
            Component[] descriptors = avatarRoot.GetComponents(descriptorType);
            if (descriptors.Length == 0)
            {
                verifyErrors.Add("Verification: VRC Avatar Descriptor is missing on intended avatar root.");
                return false;
            }
            if (descriptors.Length > 1)
            {
                verifyErrors.Add("Verification: duplicate VRC Avatar Descriptor components found on intended avatar root.");
                return false;
            }
            Component descriptor = descriptors[0];
            hr.descriptor_exists_after = true;
            SerializedObject so = new SerializedObject(descriptor);
            string usedName;
            SerializedProperty prop = AvatarSetupVRChatSdkAdapter.FindViewPositionProperty(so, config.vrchat.view_position_property_name, out usedName);
            if (prop == null)
            {
                verifyErrors.Add("Verification: descriptor ViewPosition property not found.");
                return false;
            }
            hr.descriptor_property_name = usedName;
            Vector3 actualView = prop.vector3Value;
            hr.view_position_local = AvatarSetupConfig.ToArray3(actualView);
            float tolerance = Mathf.Max(1e-4f * ctx.heightLocal, 1e-5f);
            hr.view_position_matches_expected = Vector3.Distance(actualView, expectedView) <= tolerance;
            if (!hr.view_position_matches_expected)
                verifyErrors.Add("Verification: saved ViewPosition " + Vector3ToString(actualView) + " does not match expected " + Vector3ToString(expectedView) + ".");
            hr.view_position_finite = IsFinite(actualView);
            hr.view_position_within_bounds = IsWithinBounds(actualView, ctx, config);
            hr.view_position_relative_to_head = IsWithinHeadDistance(actualView, ctx, config);
            if (!hr.view_position_finite) verifyErrors.Add("Verification: saved ViewPosition is not finite.");
            if (!hr.view_position_within_bounds) verifyErrors.Add("Verification: saved ViewPosition is outside reasonable avatar bounds.");
            if (!hr.view_position_relative_to_head) verifyErrors.Add("Verification: saved ViewPosition is not positioned relative to the Head transform.");
            if (hadExistingDescriptor && beforeSnapshot != null)
            {
                List<string> afterSnapshot = AvatarSetupVRChatSdkAdapter.SnapshotSerializedFields(so, usedName);
                CompareSnapshots(beforeSnapshot, afterSnapshot, changedFields);
            }
            hr.existing_descriptor_settings_evaluated = true;
            hr.existing_descriptor_settings_preserved = changedFields.Count == 0;
            hr.changed_descriptor_fields = changedFields.ToArray();
            if (changedFields.Count > 0)
            {
                verifyErrors.Add("Verification: existing descriptor fields changed unexpectedly: " + string.Join(", ", changedFields.ToArray()));
                return false;
            }
            return verifyErrors.Count == 0;
        }

        private static AvatarViewContext AnalyzeAvatar(GameObject avatarRoot, AvatarSetupConfig config, List<string> warnings, List<string> errors)
        {
            AvatarViewContext ctx = new AvatarViewContext();
            ctx.avatarRoot = avatarRoot;
            Animator animator = avatarRoot.GetComponent<Animator>();
            if (animator == null)
            {
                errors.Add("Intended avatar root '" + avatarRoot.name + "' has no Animator. Refusing to add descriptor to a child or arbitrary GameObject; set target.avatar_root_path explicitly if the avatar root is not the prefab root.");
                return null;
            }
            ctx.animator = animator;
            ctx.avatar = animator.avatar;
            if (ctx.avatar == null)
            {
                errors.Add("Animator.avatar is null on intended avatar root '" + avatarRoot.name + "'.");
                return null;
            }
            if (!ctx.avatar.isHuman || !ctx.avatar.isValid)
            {
                errors.Add("Animator.avatar on intended avatar root is not a valid Humanoid Avatar (isHuman=" + ctx.avatar.isHuman + ", isValid=" + ctx.avatar.isValid + "). Run Utility A / Humanoid configuration first.");
                return null;
            }
            Transform head = animator.GetBoneTransform(HumanBodyBones.Head);
            if (head == null)
            {
                errors.Add("Animator.GetBoneTransform(HumanBodyBones.Head) returned null; Head mapping is missing. Viewpoint configuration stopped.");
                return null;
            }
            if (!AvatarSetupTransformUtil.IsStrictDescendant(head, avatarRoot.transform))
            {
                errors.Add("Animator Head transform '" + head.name + "' does not belong to the intended avatar hierarchy '" + avatarRoot.name + "'.");
                return null;
            }
            ctx.head = head;
            ctx.headLocal = avatarRoot.transform.InverseTransformPoint(head.position);
            if (!IsFinite(ctx.headLocal))
            {
                errors.Add("Head transform local position is not finite.");
                return null;
            }

            Vector3 min;
            Vector3 max;
            bool fromRenderers;
            ComputeBounds(avatarRoot, ctx.headLocal, out min, out max, out fromRenderers);
            ctx.boundsMinLocal = min;
            ctx.boundsMaxLocal = max;
            ctx.boundsFromRenderers = fromRenderers;
            ctx.heightLocal = Mathf.Max(max.y - min.y, 1e-5f);

            string mode = (config.view_position.mode ?? "Auto").Trim();
            bool wantEyes = !string.Equals(mode, "HeadOffset", StringComparison.OrdinalIgnoreCase) && config.view_position.prefer_eye_bones;
            if (string.Equals(mode, "Eyes", StringComparison.OrdinalIgnoreCase)) wantEyes = true;
            HumanBodyBones leftBone;
            HumanBodyBones rightBone;
            if (!AvatarSetupConfig.TryParseHumanBone(config.view_position.left_eye_human_bone, out leftBone)) leftBone = HumanBodyBones.LeftEye;
            if (!AvatarSetupConfig.TryParseHumanBone(config.view_position.right_eye_human_bone, out rightBone)) rightBone = HumanBodyBones.RightEye;

            if (wantEyes)
            {
                Transform left = animator.GetBoneTransform(leftBone);
                Transform right = animator.GetBoneTransform(rightBone);
                bool leftOk = IsUsableEye(left, avatarRoot.transform, ctx.headLocal, ctx.heightLocal);
                bool rightOk = IsUsableEye(right, avatarRoot.transform, ctx.headLocal, ctx.heightLocal);
                if (leftOk && rightOk && left != right)
                {
                    ctx.leftEye = left;
                    ctx.rightEye = right;
                    ctx.eyesUsed = true;
                }
                else if (string.Equals(mode, "Eyes", StringComparison.OrdinalIgnoreCase))
                {
                    errors.Add("view_position.mode=Eyes but usable LeftEye/RightEye Humanoid bones were not found (missing, outside avatar hierarchy, or implausible distance from Head).");
                    return null;
                }
                else
                {
                    warnings.Add("Eye bones (" + leftBone + "/" + rightBone + ") are not both usable in the Humanoid Avatar; falling back to configurable Head offset.");
                }
            }

            Vector3 baseLocal;
            float[] offsetArray;
            if (ctx.eyesUsed)
            {
                Vector3 worldMid = (ctx.leftEye.position + ctx.rightEye.position) * 0.5f;
                baseLocal = avatarRoot.transform.InverseTransformPoint(worldMid);
                ctx.viewpointSource = "eyes_midpoint";
                offsetArray = config.view_position.eye_offset;
            }
            else
            {
                baseLocal = ctx.headLocal;
                ctx.viewpointSource = "head_offset";
                offsetArray = config.view_position.head_offset;
            }
            if (!IsFinite(baseLocal))
            {
                errors.Add("Computed viewpoint base position is not finite.");
                return null;
            }
            float scaleFactor = 1f;
            if (config.view_position.scale_offset_with_avatar && ctx.heightLocal > 1e-6f && config.view_position.reference_avatar_height > 0f)
            {
                scaleFactor = ctx.heightLocal / config.view_position.reference_avatar_height;
            }
            Vector3 offset = AvatarSetupConfig.ToVector3(offsetArray) * scaleFactor;
            ctx.viewPositionLocal = baseLocal + offset;
            if (!IsFinite(ctx.viewPositionLocal))
            {
                errors.Add("Computed View Position is not finite.");
                return null;
            }
            if (!IsWithinBounds(ctx.viewPositionLocal, ctx, config))
            {
                errors.Add("Computed View Position " + Vector3ToString(ctx.viewPositionLocal) + " is outside reasonable avatar bounds.");
                return null;
            }
            if (!IsWithinHeadDistance(ctx.viewPositionLocal, ctx, config))
            {
                errors.Add("Computed View Position " + Vector3ToString(ctx.viewPositionLocal) + " is implausibly far from the Head transform.");
                return null;
            }
            return ctx;
        }

        private static bool IsUsableEye(Transform eye, Transform avatarRoot, Vector3 headLocal, float height)
        {
            if (eye == null) return false;
            if (!AvatarSetupTransformUtil.IsStrictDescendant(eye, avatarRoot)) return false;
            if (!IsFinite(eye.position)) return false;
            Vector3 eyeLocal = avatarRoot.InverseTransformPoint(eye.position);
            if (!IsFinite(eyeLocal)) return false;
            float distance = Vector3.Distance(eyeLocal, headLocal);
            return distance <= Mathf.Max(height * 0.5f, 1e-4f);
        }

        private static void ComputeBounds(GameObject avatarRoot, Vector3 headLocal, out Vector3 min, out Vector3 max, out bool fromRenderers)
        {
            min = new Vector3(float.PositiveInfinity, float.PositiveInfinity, float.PositiveInfinity);
            max = new Vector3(float.NegativeInfinity, float.NegativeInfinity, float.NegativeInfinity);
            bool any = false;
            Renderer[] renderers = avatarRoot.GetComponentsInChildren<Renderer>(true);
            foreach (Renderer renderer in renderers)
            {
                if (renderer == null) continue;
                Bounds b = renderer.bounds;
                if (b.size.sqrMagnitude <= 1e-14f) continue;
                for (int i = 0; i < 8; i++)
                {
                    Vector3 sign = new Vector3(
                        (i & 1) == 0 ? -1f : 1f,
                        (i & 2) == 0 ? -1f : 1f,
                        (i & 4) == 0 ? -1f : 1f);
                    Vector3 worldCorner = b.center + Vector3.Scale(b.extents, sign);
                    Vector3 localCorner = avatarRoot.transform.InverseTransformPoint(worldCorner);
                    if (!IsFinite(localCorner)) continue;
                    min = Vector3.Min(min, localCorner);
                    max = Vector3.Max(max, localCorner);
                    any = true;
                }
            }
            if (any && max.y - min.y > 1e-5f)
            {
                fromRenderers = true;
                return;
            }
            fromRenderers = false;
            float fallbackHeight = Mathf.Max(Mathf.Abs(headLocal.y) * 1.25f, 0.1f);
            min = new Vector3(headLocal.x - fallbackHeight * 0.35f, Mathf.Min(0f, headLocal.y - fallbackHeight * 0.85f), headLocal.z - fallbackHeight * 0.35f);
            max = new Vector3(headLocal.x + fallbackHeight * 0.35f, headLocal.y + fallbackHeight * 0.2f, headLocal.z + fallbackHeight * 0.35f);
        }

        private static bool IsFinite(Vector3 v)
        {
            return !float.IsNaN(v.x) && !float.IsNaN(v.y) && !float.IsNaN(v.z) &&
                   !float.IsInfinity(v.x) && !float.IsInfinity(v.y) && !float.IsInfinity(v.z);
        }

        private static bool IsValidViewPosition(Vector3 view, AvatarViewContext ctx, AvatarSetupConfig config)
        {
            return IsFinite(view) && IsWithinBounds(view, ctx, config) && IsWithinHeadDistance(view, ctx, config);
        }

        private static bool IsWithinBounds(Vector3 view, AvatarViewContext ctx, AvatarSetupConfig config)
        {
            if (!IsFinite(view)) return false;
            float margin = Mathf.Max(ctx.heightLocal * config.view_position.bounds_margin_factor, 1e-5f);
            if (view.x < ctx.boundsMinLocal.x - margin || view.x > ctx.boundsMaxLocal.x + margin) return false;
            if (view.y < ctx.boundsMinLocal.y - margin || view.y > ctx.boundsMaxLocal.y + margin) return false;
            if (view.z < ctx.boundsMinLocal.z - margin || view.z > ctx.boundsMaxLocal.z + margin) return false;
            return true;
        }

        private static bool IsWithinHeadDistance(Vector3 view, AvatarViewContext ctx, AvatarSetupConfig config)
        {
            if (!IsFinite(view)) return false;
            float maxDistance = Mathf.Max(ctx.heightLocal * config.view_position.max_head_distance_height_factor, 1e-4f);
            return Vector3.Distance(view, ctx.headLocal) <= maxDistance;
        }

        private static void PopulateViewFields(AvatarSetupVRChatReport hr, AvatarViewContext ctx, AvatarSetupConfig config)
        {
            hr.view_position_coordinate_space = "avatar_root_local";
            hr.head_bone_valid = ctx.head != null;
            hr.head_position_local = AvatarSetupConfig.ToArray3(ctx.headLocal);
            hr.avatar_name = ctx.avatar != null ? ctx.avatar.name : "";
            hr.avatar_asset_path = ctx.avatar != null ? AssetDatabase.GetAssetPath(ctx.avatar) : "";
            hr.eye_bones_used = ctx.eyesUsed;
            hr.left_eye_bone_path = ctx.leftEye != null ? AvatarSetupTransformUtil.GetRelativePath(ctx.avatarRoot.transform, ctx.leftEye) : "";
            hr.right_eye_bone_path = ctx.rightEye != null ? AvatarSetupTransformUtil.GetRelativePath(ctx.avatarRoot.transform, ctx.rightEye) : "";
            hr.viewpoint_source = ctx.viewpointSource;
            hr.view_position_local = AvatarSetupConfig.ToArray3(ctx.viewPositionLocal);
            hr.avatar_bounds_min_local = AvatarSetupConfig.ToArray3(ctx.boundsMinLocal);
            hr.avatar_bounds_max_local = AvatarSetupConfig.ToArray3(ctx.boundsMaxLocal);
            hr.avatar_height_local = ctx.heightLocal;
            hr.bounds_from_renderers = ctx.boundsFromRenderers;
            hr.view_position_finite = IsFinite(ctx.viewPositionLocal);
            hr.view_position_within_bounds = IsWithinBounds(ctx.viewPositionLocal, ctx, config);
            hr.view_position_relative_to_head = IsWithinHeadDistance(ctx.viewPositionLocal, ctx, config);
            hr.view_position_matches_expected = true;
        }

        internal static AvatarRootResolution ResolveAvatarRoot(GameObject prefabRoot, AvatarSetupConfig config, bool requireValidHumanoidForAutoChild)
        {
            AvatarRootResolution result = new AvatarRootResolution();
            if (prefabRoot == null)
            {
                result.error = "Prefab root GameObject is null.";
                result.resolution = "missing_prefab_root";
                return result;
            }

            Animator[] animators = prefabRoot.GetComponentsInChildren<Animator>(true);
            for (int i = 0; i < animators.Length; i++)
            {
                Animator animator = animators[i];
                if (animator == null) continue;
                Avatar avatar = animator.avatar;
                result.candidates.Add(new AvatarSetupAnimatorCandidate
                {
                    path = AvatarSetupTransformUtil.GetRelativePath(prefabRoot.transform, animator.transform),
                    name = animator.name,
                    has_avatar = avatar != null,
                    avatar_is_human = avatar != null && avatar.isHuman,
                    avatar_is_valid = avatar != null && avatar.isValid
                });
            }
            result.prefabRootHasAnimator = prefabRoot.GetComponent<Animator>() != null;

            string configuredPath = config != null && config.target != null ? (config.target.avatar_root_path ?? "").Trim().Trim('/') : "";
            string policy = config != null && config.target != null && !string.IsNullOrEmpty(config.target.root_resolution)
                ? config.target.root_resolution.Trim() : "auto_unique_child";

            if (!string.IsNullOrEmpty(configuredPath))
            {
                Transform found = prefabRoot.transform.Find(configuredPath);
                if (found == null)
                {
                    result.resolution = "configured_path_missing";
                    result.error = "Configured avatar root path was not found in prefab: " + configuredPath;
                    return result;
                }
                result.root = found.gameObject;
                result.resolution = "configured_path";
                return result;
            }

            if (string.Equals(policy, "explicit_path", StringComparison.OrdinalIgnoreCase))
            {
                result.resolution = "configured_path_missing";
                result.error = "target.root_resolution=explicit_path requires target.avatar_root_path.";
                return result;
            }

            if (result.prefabRootHasAnimator)
            {
                result.root = prefabRoot;
                result.resolution = "prefab_root";
                return result;
            }

            if (string.Equals(policy, "prefab_root_only", StringComparison.OrdinalIgnoreCase))
            {
                result.resolution = result.candidates.Count > 0 ? "child_animator_not_allowed" : "missing_animator";
                result.error = "Intended avatar root '" + prefabRoot.name +
                    "' has no Animator. Refusing to add descriptor to a child or arbitrary GameObject because target.root_resolution=prefab_root_only; set target.avatar_root_path explicitly or use root_resolution=auto_unique_child." +
                    (result.candidates.Count > 0 ? " Child Animator candidates: " + string.Join(", ", result.candidates.Select(c => c.path).ToArray()) + "." : "");
                return result;
            }

            if (animators.Length == 0)
            {
                result.resolution = "missing_animator";
                result.error = "Prefab root '" + prefabRoot.name + "' has no Animator and no descendant Animator was found.";
                return result;
            }

            if (animators.Length > 1)
            {
                result.resolution = "ambiguous_child_animator";
                result.requiresReview = true;
                result.error = "Prefab root '" + prefabRoot.name + "' has no Animator and found " + animators.Length +
                    " descendant Animator candidates: " + string.Join(", ", result.candidates.Select(c => c.path).ToArray()) +
                    ". Refusing to guess; set target.avatar_root_path explicitly.";
                return result;
            }

            Animator candidate = animators[0];
            Avatar candidateAvatar = candidate.avatar;
            if (requireValidHumanoidForAutoChild && (candidateAvatar == null || !candidateAvatar.isHuman || !candidateAvatar.isValid))
            {
                result.resolution = "invalid_child_avatar";
                result.error = "Prefab root '" + prefabRoot.name + "' has no Animator; unique child Animator at '" +
                    AvatarSetupTransformUtil.GetRelativePath(prefabRoot.transform, candidate.transform) +
                    "' does not have a valid Humanoid Avatar (has_avatar=" + (candidateAvatar != null) +
                    ", avatar_is_human=" + (candidateAvatar != null && candidateAvatar.isHuman) +
                    ", avatar_is_valid=" + (candidateAvatar != null && candidateAvatar.isValid) + ").";
                return result;
            }

            result.root = candidate.gameObject;
            result.resolution = "unique_child_animator";
            return result;
        }

        internal static bool PreflightPrefabRootStructure(AvatarSetupConfig config, out string error, out bool requiresReview)
        {
            error = "";
            requiresReview = false;
            if (config == null) return true;
            string prefabPath;
            string resolution;
            List<string> resolveErrors = new List<string>();
            if (!ResolvePrefabPath(config, out prefabPath, out resolution, resolveErrors)) return true;
            if (string.IsNullOrEmpty(prefabPath) || AssetDatabase.LoadAssetAtPath<GameObject>(prefabPath) == null) return true;
            AvatarRootResolution result = null;
            GameObject root = PrefabUtility.LoadPrefabContents(prefabPath);
            try
            {
                if (root == null) return true;
                result = ResolveAvatarRoot(root, config, false);
            }
            finally
            {
                if (root != null) PrefabUtility.UnloadPrefabContents(root);
            }
            if (result == null || result.root != null) return true;
            error = result.error;
            requiresReview = result.requiresReview;
            return false;
        }

        private static void PopulateRootDiagnostics(AvatarSetupVRChatReport hr, AvatarRootResolution result)
        {
            if (hr == null || result == null) return;
            hr.avatar_root_resolution = result.resolution ?? "";
            hr.prefab_root_has_animator = result.prefabRootHasAnimator;
            hr.animator_candidate_count = result.candidates != null ? result.candidates.Count : 0;
            hr.animator_candidate_paths = result.candidates != null
                ? result.candidates.Select(c => c.path).ToArray() : new string[0];
            hr.animator_candidates = result.candidates != null ? result.candidates.ToArray() : new AvatarSetupAnimatorCandidate[0];
        }

        private static void PopulateSceneRootDiagnostics(AvatarSetupVRChatReport hr, GameObject avatarRoot)
        {
            if (hr == null || avatarRoot == null) return;
            List<AvatarSetupAnimatorCandidate> candidates = new List<AvatarSetupAnimatorCandidate>();
            Animator[] animators = avatarRoot.GetComponentsInChildren<Animator>(true);
            for (int i = 0; i < animators.Length; i++)
            {
                Animator animator = animators[i];
                if (animator == null) continue;
                Avatar avatar = animator.avatar;
                candidates.Add(new AvatarSetupAnimatorCandidate
                {
                    path = AvatarSetupTransformUtil.GetRelativePath(avatarRoot.transform, animator.transform),
                    name = animator.name,
                    has_avatar = avatar != null,
                    avatar_is_human = avatar != null && avatar.isHuman,
                    avatar_is_valid = avatar != null && avatar.isValid
                });
            }
            hr.avatar_root_resolution = "scene_object";
            hr.prefab_root_has_animator = avatarRoot.GetComponent<Animator>() != null;
            hr.animator_candidate_count = candidates.Count;
            hr.animator_candidate_paths = candidates.Select(c => c.path).ToArray();
            hr.animator_candidates = candidates.ToArray();
        }

        private static bool ResolvePrefabPath(AvatarSetupConfig config, out string prefabPath, out string resolution, List<string> errors)
        {
            prefabPath = "";
            resolution = "";
            if (!string.IsNullOrEmpty(config.target.prefab_path))
            {
                prefabPath = config.target.prefab_path;
                resolution = "config.target.prefab_path";
                return true;
            }
            if (config.target.auto_locate_prefab && !string.IsNullOrEmpty(config.source_fbx_path))
            {
                List<string> candidates = new List<string>();
                string[] guids = AssetDatabase.FindAssets("t:Prefab", new[] { "Assets" });
                foreach (string guid in guids)
                {
                    string path = AssetDatabase.GUIDToAssetPath(guid);
                    if (string.IsNullOrEmpty(path) || !path.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase)) continue;
                    string[] deps = AssetDatabase.GetDependencies(path, true);
                    foreach (string dep in deps)
                    {
                        if (string.Equals(dep.Replace('\\', '/'), config.source_fbx_path, StringComparison.OrdinalIgnoreCase))
                        {
                            candidates.Add(path);
                            break;
                        }
                    }
                }
                candidates = candidates.Distinct().OrderBy(p => p, StringComparer.Ordinal).ToList();
                if (candidates.Count == 1)
                {
                    prefabPath = candidates[0];
                    resolution = "auto_located_by_fbx_dependency";
                    return true;
                }
                if (candidates.Count > 1)
                {
                    string fbxDir = Path.GetDirectoryName(config.source_fbx_path).Replace('\\', '/');
                    string best = null;
                    int bestScore = -1;
                    int tie = 0;
                    foreach (string c in candidates)
                    {
                        string dir = Path.GetDirectoryName(c).Replace('\\', '/');
                        int score = CommonPrefixLength(fbxDir, dir);
                        if (score > bestScore) { bestScore = score; best = c; tie = 1; }
                        else if (score == bestScore) tie++;
                    }
                    if (tie == 1)
                    {
                        prefabPath = best;
                        resolution = "auto_located_by_fbx_dependency_nearest_path";
                        return true;
                    }
                    errors.Add("Multiple prefabs reference source FBX " + config.source_fbx_path + ": " + string.Join(", ", candidates.ToArray()) + ". Set target.prefab_path explicitly.");
                    return false;
                }
            }
            if (config.target.create_prefab_if_missing)
            {
                string folder = string.IsNullOrEmpty(config.target.prefab_create_folder) ? "Assets/AvatarSetup/Prefabs" : config.target.prefab_create_folder;
                prefabPath = folder.TrimEnd('/') + "/" + Path.GetFileNameWithoutExtension(config.source_fbx_path) + ".prefab";
                resolution = "derived_create_path";
                return true;
            }
            errors.Add("No target prefab specified and no prefab referencing the source FBX was found. Set target.prefab_path or enable target.auto_locate_prefab/create_prefab_if_missing.");
            return false;
        }

        private static int CommonPrefixLength(string a, string b)
        {
            if (string.IsNullOrEmpty(a) || string.IsNullOrEmpty(b)) return 0;
            string[] pa = a.Split('/');
            string[] pb = b.Split('/');
            int n = Math.Min(pa.Length, pb.Length);
            int count = 0;
            for (int i = 0; i < n; i++)
            {
                if (!string.Equals(pa[i], pb[i], StringComparison.OrdinalIgnoreCase)) break;
                count++;
            }
            return count;
        }

        private static bool CreatePrefabFromFbx(string fbxPath, string prefabPath, List<string> errors)
        {
            GameObject model = AssetDatabase.LoadAssetAtPath<GameObject>(fbxPath);
            if (model == null)
            {
                errors.Add("Cannot construct prefab: source FBX asset not found: " + fbxPath);
                return false;
            }
            string folder = Path.GetDirectoryName(prefabPath).Replace('\\', '/');
            if (!EnsureAssetFolder(folder))
            {
                errors.Add("Failed to create prefab folder: " + folder);
                return false;
            }
            GameObject instance = UnityEngine.Object.Instantiate(model);
            instance.name = Path.GetFileNameWithoutExtension(prefabPath);
            try
            {
                GameObject saved = PrefabUtility.SaveAsPrefabAsset(instance, prefabPath);
                if (saved == null)
                {
                    errors.Add("PrefabUtility.SaveAsPrefabAsset failed while constructing prefab: " + prefabPath);
                    return false;
                }
                AssetDatabase.SaveAssets();
                return AssetDatabase.LoadAssetAtPath<GameObject>(prefabPath) != null;
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(instance);
            }
        }

        private static bool EnsureAssetFolder(string folder)
        {
            if (string.IsNullOrEmpty(folder)) return true;
            if (AssetDatabase.IsValidFolder(folder)) return true;
            string parent = Path.GetDirectoryName(folder).Replace('\\', '/');
            string name = Path.GetFileName(folder);
            if (string.IsNullOrEmpty(parent) || string.IsNullOrEmpty(name)) return false;
            if (!EnsureAssetFolder(parent)) return false;
            string guid = AssetDatabase.CreateFolder(parent, name);
            return !string.IsNullOrEmpty(guid);
        }

        private static bool VerifyPrefab(string prefabPath, AvatarSetupConfig config, Type descriptorType,
            Vector3 expectedView, List<string> beforeSnapshot, bool hadExistingDescriptor,
            AvatarSetupVRChatReport hr, List<string> verifyErrors, List<string> changedFields, List<string> unusedWarnings)
        {
            GameObject root = PrefabUtility.LoadPrefabContents(prefabPath);
            try
            {
                if (root == null)
                {
                    verifyErrors.Add("Verification failed to load saved prefab contents: " + prefabPath);
                    return false;
                }
                AvatarRootResolution rootResolution = ResolveAvatarRoot(root, config, true);
                PopulateRootDiagnostics(hr, rootResolution);
                GameObject avatarRoot = rootResolution.root;
                if (avatarRoot == null)
                {
                    verifyErrors.Add("Verification could not resolve intended avatar root in saved prefab: " + rootResolution.error);
                    return false;
                }
                List<string> w = new List<string>();
                List<string> e = new List<string>();
                AvatarViewContext ctx = AnalyzeAvatar(avatarRoot, config, w, e);
                if (ctx == null || e.Count > 0)
                {
                    verifyErrors.AddRange(e);
                    return false;
                }
                PopulateViewFields(hr, ctx, config);
                hr.avatar_root_path = AvatarSetupTransformUtil.GetRelativePath(root.transform, avatarRoot.transform);
                hr.avatar_root_name = avatarRoot.name;
                hr.head_bone_path = AvatarSetupTransformUtil.GetRelativePath(avatarRoot.transform, ctx.head);
                hr.head_bone_name = ctx.head.name;
                hr.head_bone_valid = true;

                Component[] descriptors = avatarRoot.GetComponents(descriptorType);
                if (descriptors.Length == 0)
                {
                    verifyErrors.Add("Verification: VRC Avatar Descriptor is missing on intended avatar root.");
                    return false;
                }
                if (descriptors.Length > 1)
                {
                    verifyErrors.Add("Verification: duplicate VRC Avatar Descriptor components found on intended avatar root.");
                    return false;
                }
                Component descriptor = descriptors[0];
                hr.descriptor_exists_after = true;
                SerializedObject so = new SerializedObject(descriptor);
                string usedName;
                SerializedProperty prop = AvatarSetupVRChatSdkAdapter.FindViewPositionProperty(so, config.vrchat.view_position_property_name, out usedName);
                if (prop == null)
                {
                    verifyErrors.Add("Verification: descriptor ViewPosition property not found.");
                    return false;
                }
                hr.descriptor_property_name = usedName;
                Vector3 actualView = prop.vector3Value;
                hr.view_position_local = AvatarSetupConfig.ToArray3(actualView);
                float tolerance = Mathf.Max(1e-4f * ctx.heightLocal, 1e-5f);
                bool matchesExpected = Vector3.Distance(actualView, expectedView) <= tolerance;
                hr.view_position_matches_expected = matchesExpected;
                if (!matchesExpected)
                    verifyErrors.Add("Verification: saved ViewPosition " + Vector3ToString(actualView) + " does not match expected " + Vector3ToString(expectedView) + ".");
                hr.view_position_finite = IsFinite(actualView);
                hr.view_position_within_bounds = IsWithinBounds(actualView, ctx, config);
                hr.view_position_relative_to_head = IsWithinHeadDistance(actualView, ctx, config);
                if (!hr.view_position_finite) verifyErrors.Add("Verification: saved ViewPosition is not finite.");
                if (!hr.view_position_within_bounds) verifyErrors.Add("Verification: saved ViewPosition is outside reasonable avatar bounds.");
                if (!hr.view_position_relative_to_head) verifyErrors.Add("Verification: saved ViewPosition is not positioned relative to the Head transform.");

                if (hadExistingDescriptor && beforeSnapshot != null)
                {
                    List<string> afterSnapshot = AvatarSetupVRChatSdkAdapter.SnapshotSerializedFields(so, usedName);
                    CompareSnapshots(beforeSnapshot, afterSnapshot, changedFields);
                }
                hr.existing_descriptor_settings_evaluated = true;
                hr.existing_descriptor_settings_preserved = changedFields.Count == 0;
                hr.changed_descriptor_fields = changedFields.ToArray();
                if (changedFields.Count > 0)
                {
                    verifyErrors.Add("Verification: existing descriptor fields changed unexpectedly: " + string.Join(", ", changedFields.ToArray()));
                    return false;
                }
                return verifyErrors.Count == 0;
            }
            finally
            {
                if (root != null) PrefabUtility.UnloadPrefabContents(root);
            }
        }

        private static void CompareSnapshots(List<string> before, List<string> after, List<string> changedFields)
        {
            Dictionary<string, string> beforeMap = SnapshotToMap(before);
            Dictionary<string, string> afterMap = SnapshotToMap(after);
            HashSet<string> keys = new HashSet<string>(beforeMap.Keys, StringComparer.Ordinal);
            foreach (string key in afterMap.Keys) keys.Add(key);
            foreach (string key in keys.OrderBy(k => k, StringComparer.Ordinal))
            {
                string a;
                string b;
                beforeMap.TryGetValue(key, out a);
                afterMap.TryGetValue(key, out b);
                if (!string.Equals(a, b, StringComparison.Ordinal)) changedFields.Add(key);
            }
        }

        private static Dictionary<string, string> SnapshotToMap(List<string> snapshot)
        {
            Dictionary<string, string> map = new Dictionary<string, string>(StringComparer.Ordinal);
            foreach (string line in snapshot)
            {
                int idx = line.IndexOf('=');
                if (idx > 0) map[line.Substring(0, idx)] = line.Substring(idx + 1);
            }
            return map;
        }

        private static void Finish(AvatarSetupVRChatReport hr, List<string> warnings, List<string> errors)
        {
            hr.warnings = warnings.Distinct().ToArray();
            hr.errors = errors.Distinct().ToArray();
            if (hr.view_position_local == null || hr.view_position_local.Length != 3) hr.view_position_local = new float[3];
            if (hr.head_position_local == null || hr.head_position_local.Length != 3) hr.head_position_local = new float[3];
            if (hr.avatar_bounds_min_local == null || hr.avatar_bounds_min_local.Length != 3) hr.avatar_bounds_min_local = new float[3];
            if (hr.avatar_bounds_max_local == null || hr.avatar_bounds_max_local.Length != 3) hr.avatar_bounds_max_local = new float[3];
            if (hr.changed_descriptor_fields == null) hr.changed_descriptor_fields = new string[0];
        }

        private static void AddUnique(List<string> target, List<string> values)
        {
            if (values == null) return;
            foreach (string v in values) if (!string.IsNullOrEmpty(v) && !target.Contains(v)) target.Add(v);
        }

        private static void AppendUnique(List<string> target, List<string> values)
        {
            AddUnique(target, values);
        }

        private static string Vector3ToString(Vector3 v)
        {
            return "(" + v.x.ToString("F5") + ", " + v.y.ToString("F5") + ", " + v.z.ToString("F5") + ")";
        }
    }
}
