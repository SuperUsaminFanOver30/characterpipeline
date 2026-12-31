using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEngine;

namespace UnityAvatarSetup.Editor
{
    public static class AvatarSetupSelfTests
    {
        public static AvatarSetupReport Run()
        {
            AvatarSetupReport report = new AvatarSetupReport();
            report.unity_version = Application.unityVersion;
            report.mode = "SelfTests";
            report.config_path = "(synthetic)";
            report.overall_status = AvatarSetupStatus.Passed;
            List<string> failures = new List<string>();

            RunCheck(report, failures, "config_validation_and_human_names", () =>
            {
                AvatarSetupConfig cfg = new AvatarSetupConfig();
                cfg.source_fbx_path = "Assets/Example/Character.fbx";
                List<string> errs = cfg.Validate();
                Assert(errs.Count == 0, "default config should be valid: " + string.Join("; ", errs.ToArray()));
                HumanBodyBones parsed;
                Assert(AvatarSetupConfig.TryParseHumanBone("Chest", out parsed) && parsed == HumanBodyBones.Chest, "Chest human bone parsing");
                Assert(AvatarSetupConfig.TryParseHumanBone("UpperChest", out parsed) && parsed == HumanBodyBones.UpperChest, "UpperChest human bone parsing");
                Assert(AvatarSetupConfig.TryParseHumanBone("LeftUpperArm", out parsed) && parsed == HumanBodyBones.LeftUpperArm, "LeftUpperArm human bone parsing");
                Assert(AvatarSetupConfig.IsRequiredHumanBone(HumanBodyBones.Chest), "Chest marked required by utility");
            });

            RunCheck(report, failures, "humanoid_mapping_generic_without_named_hips", () =>
            {
                GameObject root = BuildSkeleton(false, false, false);
                try
                {
                    AvatarSetupConfig cfg = new AvatarSetupConfig();
                    AvatarSetupMappingResult result = HumanoidBoneMapper.Map(root.transform, cfg, new List<AvatarSetupPresetEntry>());
                    Assert(result.success, "mapping should succeed: " + string.Join("; ", result.errors.ToArray()));
                    Assert(!result.requiresReview, "mapping should not require review");
                    ExpectBone(result, HumanBodyBones.Hips, "Root");
                    ExpectBone(result, HumanBodyBones.Spine, "Waist");
                    ExpectBone(result, HumanBodyBones.Chest, "Chest");
                    ExpectBone(result, HumanBodyBones.Neck, "Neck");
                    ExpectBone(result, HumanBodyBones.Head, "Head");
                    ExpectUnmapped(result, HumanBodyBones.UpperChest);
                    ExpectBone(result, HumanBodyBones.LeftUpperArm, "Arm_L");
                    ExpectBone(result, HumanBodyBones.LeftLowerArm, "Elbow_L");
                    ExpectBone(result, HumanBodyBones.LeftHand, "Wrist_L");
                    ExpectBone(result, HumanBodyBones.LeftLowerLeg, "Knee_L");
                    ExpectBone(result, HumanBodyBones.LeftFoot, "Ankle_L");
                    ExpectBone(result, HumanBodyBones.LeftEye, "Eye_L");
                    ExpectBone(result, HumanBodyBones.RightEye, "Eye_R");
                    Assert(result.chestStatus == "MAPPED_EXPLICIT_CHEST_BONE", "Chest must resolve via explicit dedicated bone, got " + result.chestStatus);
                    Assert(result.upperChestStatus == "NOT_AVAILABLE", "UpperChest absent should be NOT_AVAILABLE, got " + result.upperChestStatus);
                }
                finally { UnityEngine.Object.DestroyImmediate(root); }
            });

            RunCheck(report, failures, "humanoid_mapping_explicit_upper_chest", () =>
            {
                GameObject root = BuildSkeleton(true, false, false);
                try
                {
                    AvatarSetupConfig cfg = new AvatarSetupConfig();
                    AvatarSetupMappingResult result = HumanoidBoneMapper.Map(root.transform, cfg, new List<AvatarSetupPresetEntry>());
                    Assert(result.success, "mapping should succeed: " + string.Join("; ", result.errors.ToArray()));
                    ExpectBone(result, HumanBodyBones.Chest, "Chest");
                    ExpectBone(result, HumanBodyBones.UpperChest, "UpperChest");
                    Transform chest = result.mappedTransforms[HumanBodyBones.Chest];
                    Transform upper = result.mappedTransforms[HumanBodyBones.UpperChest];
                    Assert(chest != upper, "Chest and UpperChest must be distinct");
                    Assert(result.upperChestStatus == "MAPPED_EXPLICIT_UPPERCHEST_BONE", "UpperChest status " + result.upperChestStatus);
                }
                finally { UnityEngine.Object.DestroyImmediate(root); }
            });

            RunCheck(report, failures, "humanoid_mapping_missing_chest_requires_review", () =>
            {
                GameObject root = BuildSkeleton(false, true, false);
                try
                {
                    AvatarSetupConfig cfg = new AvatarSetupConfig();
                    AvatarSetupMappingResult result = HumanoidBoneMapper.Map(root.transform, cfg, new List<AvatarSetupPresetEntry>());
                    Assert(!result.success, "mapping must fail/review when Chest bone is missing");
                    Assert(result.requiresReview, "missing Chest must require review");
                    Assert(result.chestStatus == "MISSING_REQUIRES_REVIEW", "chest status " + result.chestStatus);
                    Assert(!result.mappedTransforms.ContainsKey(HumanBodyBones.Chest), "Chest must not be silently substituted");
                    Assert(!result.mappedTransforms.ContainsKey(HumanBodyBones.UpperChest), "UpperChest must not be substituted for Chest");
                }
                finally { UnityEngine.Object.DestroyImmediate(root); }
            });

            RunCheck(report, failures, "humanoid_mapping_upper_chest_not_substituted_for_chest", () =>
            {
                GameObject root = BuildSkeleton(false, false, true);
                try
                {
                    AvatarSetupConfig cfg = new AvatarSetupConfig();
                    AvatarSetupMappingResult result = HumanoidBoneMapper.Map(root.transform, cfg, new List<AvatarSetupPresetEntry>());
                    Assert(!result.success, "mapping must not succeed without dedicated Chest");
                    Assert(result.requiresReview, "UpperChest-only torso must require review");
                    Assert(!result.mappedTransforms.ContainsKey(HumanBodyBones.Chest), "UpperChest must not become Chest");
                    Assert(!result.mappedTransforms.ContainsKey(HumanBodyBones.UpperChest), "UpperChest must not be mapped when Chest is missing");
                }
                finally { UnityEngine.Object.DestroyImmediate(root); }
            });

            RunCheck(report, failures, "humanoid_mapping_explicit_override_and_preset", () =>
            {
                GameObject root = BuildSkeleton(false, false, false);
                try
                {
                    AvatarSetupConfig cfg = new AvatarSetupConfig();
                    cfg.humanoid.chest_mapping_override = "Chest";
                    cfg.humanoid.bone_overrides = new[]
                    {
                        new AvatarSetupBoneOverride { human_bone = "Head", source_bone = "Head", note = "self-test explicit" }
                    };
                    List<AvatarSetupPresetEntry> preset = new List<AvatarSetupPresetEntry>
                    {
                        new AvatarSetupPresetEntry { human_bone = "Chest", source_bone = "MissingBoneName", note = "should fall back" }
                    };
                    AvatarSetupMappingResult result = HumanoidBoneMapper.Map(root.transform, cfg, preset);
                    Assert(result.success, "mapping should succeed: " + string.Join("; ", result.errors.ToArray()));
                    Assert(result.chestStatus == "MAPPED_EXPLICIT_OVERRIDE", "Chest override status " + result.chestStatus);
                    Assert(result.explicitOverrides.Count == 3, "override records should include preset, bone override, chest override (count=" + result.explicitOverrides.Count + ")");
                }
                finally { UnityEngine.Object.DestroyImmediate(root); }
            });

            RunCheck(report, failures, "vrchat_sdk_absent_reports_unavailable_not_fake_component", () =>
            {
                AvatarSetupVRChatSdkInfo info = AvatarSetupVRChatSdkAdapter.Detect("VRC.SDK3.Avatars.Components.VRCAvatarDescriptor");
                // In a project without the SDK this must report unavailable and never expose a fabricated type.
                if (!info.available)
                {
                    Assert(info.descriptorType == null, "Unavailable SDK must not return a fabricated descriptor Type.");
                    Assert(info.status == AvatarSetupStatus.Unavailable, "SDK status " + info.status);
                    Assert(info.details.IndexOf("no fake component", StringComparison.OrdinalIgnoreCase) >= 0, "details should mention no fake component");
                }
            });

            RunCheck(report, failures, "view_position_offsets_finite_config_check", () =>
            {
                AvatarSetupConfig cfg = new AvatarSetupConfig();
                List<string> errs = cfg.Validate();
                Assert(errs.Count == 0, "valid config");
                cfg.view_position.head_offset = new[] { 0f, float.NaN, 0.08f };
                List<string> bad = cfg.Validate();
                Assert(bad.Count > 0, "NaN offset must fail validation");
            });

            RunCheck(report, failures, "context_menu_scene_root_resolution", () =>
            {
                GameObject root = new GameObject("ContextAvatarRoot");
                GameObject child = new GameObject("ContextAvatarChild");
                GameObject nonAvatar = new GameObject("ContextUnrelatedObject");
                GameObject nestedRoot = new GameObject("ContextNestedAvatarRoot");
                try
                {
                    root.AddComponent<Animator>();
                    nestedRoot.transform.SetParent(root.transform, false);
                    nestedRoot.AddComponent<Animator>();
                    child.transform.SetParent(nestedRoot.transform, false);
                    string kind;
                    string error;
                    Assert(AvatarSetupContextMenus.ResolveSceneAvatarRootForSelection(root, out kind, out error) == root, "selected root with Animator should resolve to itself");
                    Assert(AvatarSetupContextMenus.ResolveSceneAvatarRootForSelection(child, out kind, out error) == null, "nested multiple Animator hierarchy must be ambiguous");
                    Assert(!string.IsNullOrEmpty(error), "ambiguous resolution must give an error");
                    Assert(AvatarSetupContextMenus.ResolveSceneAvatarRootForSelection(nonAvatar, out kind, out error) == null, "unrelated object without Animator must be invalid");
                }
                finally
                {
                    UnityEngine.Object.DestroyImmediate(root);
                    UnityEngine.Object.DestroyImmediate(nonAvatar);
                }

                GameObject simpleRoot = new GameObject("ContextSimpleRoot");
                GameObject simpleChild = new GameObject("ContextSimpleChild");
                try
                {
                    simpleRoot.AddComponent<Animator>();
                    simpleChild.transform.SetParent(simpleRoot.transform, false);
                    string kind;
                    string error;
                    Assert(AvatarSetupContextMenus.ResolveSceneAvatarRootForSelection(simpleChild, out kind, out error) == simpleRoot,
                        "child selection should resolve to unique ancestor Animator root");
                    Assert(kind == "unique_nearest_ancestor_animator", "unexpected root resolution kind: " + kind);
                }
                finally
                {
                    UnityEngine.Object.DestroyImmediate(simpleRoot);
                    UnityEngine.Object.DestroyImmediate(simpleChild);
                }
            });

            RunCheck(report, failures, "prefab_avatar_root_resolution", () =>
            {
                AvatarSetupConfig autoCfg = new AvatarSetupConfig();
                autoCfg.target.root_resolution = "auto_unique_child";

                GameObject rootWithAnimator = new GameObject("PrefabRootWithAnimator");
                try
                {
                    rootWithAnimator.AddComponent<Animator>();
                    VRChatAvatarDescriptorConfigurator.AvatarRootResolution r =
                        VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(rootWithAnimator, autoCfg, false);
                    Assert(r.root == rootWithAnimator, "root with Animator should resolve as prefab root");
                    Assert(r.resolution == "prefab_root", "unexpected resolution " + r.resolution);
                    Assert(r.prefabRootHasAnimator, "prefab_root_has_animator should be true");
                }
                finally { UnityEngine.Object.DestroyImmediate(rootWithAnimator); }

                GameObject wrapper = new GameObject("WrapperPrefabRoot");
                GameObject childAvatar = new GameObject("ChildAvatar");
                GameObject secondChildAvatar = new GameObject("SecondChildAvatar");
                try
                {
                    childAvatar.transform.SetParent(wrapper.transform, false);
                    secondChildAvatar.transform.SetParent(wrapper.transform, false);
                    childAvatar.AddComponent<Animator>();
                    VRChatAvatarDescriptorConfigurator.AvatarRootResolution r =
                        VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(wrapper, autoCfg, false);
                    Assert(r.root == childAvatar, "unique child Animator should resolve");
                    Assert(r.resolution == "unique_child_animator", "unexpected resolution " + r.resolution);
                    Assert(r.candidates.Count == 1, "expected one Animator candidate");

                    secondChildAvatar.AddComponent<Animator>();
                    r = VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(wrapper, autoCfg, false);
                    Assert(r.root == null, "multiple child Animators must not resolve");
                    Assert(r.requiresReview, "multiple child Animators must require review");
                    Assert(r.resolution == "ambiguous_child_animator", "unexpected resolution " + r.resolution);
                    Assert(r.candidates.Count == 2, "expected two Animator candidates");

                    AvatarSetupConfig rootOnly = new AvatarSetupConfig();
                    rootOnly.target.root_resolution = "prefab_root_only";
                    r = VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(wrapper, rootOnly, false);
                    Assert(r.root == null, "prefab_root_only must not resolve child Animator");

                    AvatarSetupConfig explicitCfg = new AvatarSetupConfig();
                    explicitCfg.target.root_resolution = "explicit_path";
                    explicitCfg.target.avatar_root_path = "Missing/Path";
                    r = VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(wrapper, explicitCfg, false);
                    Assert(r.root == null && r.resolution == "configured_path_missing", "missing explicit path must fail");

                    explicitCfg.target.avatar_root_path = "ChildAvatar";
                    r = VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(wrapper, explicitCfg, false);
                    Assert(r.root == childAvatar && r.resolution == "configured_path", "explicit path should resolve");
                }
                finally
                {
                    UnityEngine.Object.DestroyImmediate(wrapper);
                }

                GameObject invalidChildWrapper = new GameObject("InvalidChildWrapper");
                GameObject invalidChild = new GameObject("InvalidChildAvatar");
                try
                {
                    invalidChild.transform.SetParent(invalidChildWrapper.transform, false);
                    invalidChild.AddComponent<Animator>();
                    VRChatAvatarDescriptorConfigurator.AvatarRootResolution r =
                        VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(invalidChildWrapper, autoCfg, true);
                    Assert(r.root == null && r.resolution == "invalid_child_avatar", "child without valid Humanoid Avatar must fail full resolution");
                }
                finally
                {
                    UnityEngine.Object.DestroyImmediate(invalidChildWrapper);
                }
            });

            RunCheck(report, failures, "prefab_avatar_root_resolution_valid_child_humanoid", () =>
            {
                GameObject skeleton = BuildSkeleton(false, false, false);
                GameObject wrapper = new GameObject("WrapperWithValidHumanoidChild");
                Avatar avatar = null;
                try
                {
                    AvatarSetupConfig cfg = new AvatarSetupConfig();
                    AvatarSetupMappingResult mapping = HumanoidBoneMapper.Map(skeleton.transform, cfg, new List<AvatarSetupPresetEntry>());
                    Assert(mapping.success, "synthetic skeleton mapping should succeed: " + string.Join("; ", mapping.errors.ToArray()));
                    List<HumanBone> humanBones = new List<HumanBone>();
                    List<KeyValuePair<HumanBodyBones, Transform>> mapped = new List<KeyValuePair<HumanBodyBones, Transform>>(mapping.mappedTransforms);
                    mapped.Sort((a, b) => ((int)a.Key).CompareTo((int)b.Key));
                    foreach (KeyValuePair<HumanBodyBones, Transform> kv in mapped)
                    {
                        if (kv.Value == null) continue;
                        HumanBone hb = new HumanBone();
                        hb.humanName = AvatarSetupConfig.HumanName(kv.Key);
                        hb.boneName = AvatarSetupTransformUtil.GetRelativePath(skeleton.transform, kv.Value);
                        HumanLimit limit = new HumanLimit();
                        limit.useDefaultValues = true;
                        hb.limit = limit;
                        humanBones.Add(hb);
                    }
                    List<SkeletonBone> skeletonBones = new List<SkeletonBone>();
                    Transform[] transforms = skeleton.GetComponentsInChildren<Transform>(true);
                    foreach (Transform t in transforms)
                    {
                        SkeletonBone sb = new SkeletonBone();
                        sb.name = AvatarSetupTransformUtil.GetRelativePath(skeleton.transform, t);
                        sb.position = t.localPosition;
                        sb.rotation = t.localRotation;
                        sb.scale = t.localScale;
                        skeletonBones.Add(sb);
                    }
                    HumanDescription desc = new HumanDescription();
                    desc.human = humanBones.ToArray();
                    desc.skeleton = skeletonBones.ToArray();
                    desc.upperArmTwist = 0.5f;
                    desc.lowerArmTwist = 0.5f;
                    desc.upperLegTwist = 0.5f;
                    desc.lowerLegTwist = 0.5f;
                    desc.armStretch = 0.05f;
                    desc.legStretch = 0.05f;
                    avatar = AvatarBuilder.BuildHumanAvatar(skeleton, desc);
                    Assert(avatar != null && avatar.isHuman && avatar.isValid,
                        "synthetic AvatarBuilder should produce a valid Humanoid Avatar (null=" + (avatar == null) +
                        ", isHuman=" + (avatar != null && avatar.isHuman) + ", isValid=" + (avatar != null && avatar.isValid) + ")");
                    Animator animator = skeleton.AddComponent<Animator>();
                    animator.avatar = avatar;
                    skeleton.transform.SetParent(wrapper.transform, false);
                    VRChatAvatarDescriptorConfigurator.AvatarRootResolution resolution =
                        VRChatAvatarDescriptorConfigurator.ResolveAvatarRoot(wrapper, cfg, true);
                    Assert(resolution.root == skeleton, "unique child Animator with valid Humanoid Avatar should resolve");
                    Assert(resolution.resolution == "unique_child_animator", "unexpected resolution " + resolution.resolution);
                    Assert(resolution.candidates.Count == 1, "expected one candidate");
                    Assert(resolution.candidates[0].has_avatar && resolution.candidates[0].avatar_is_human &&
                           resolution.candidates[0].avatar_is_valid, "candidate diagnostics should report valid Humanoid Avatar");
                }
                finally
                {
                    if (wrapper != null) UnityEngine.Object.DestroyImmediate(wrapper);
                    if (avatar != null) UnityEngine.Object.DestroyImmediate(avatar);
                }
            });

            RunCheck(report, failures, "context_menu_status_mapping", () =>
            {
                AvatarSetupHumanoidReport existingHumanoid = new AvatarSetupHumanoidReport
                {
                    status = AvatarSetupStatus.Passed,
                    preserved_existing_mapping = true,
                    mapping_applied = false,
                    mapping_written_to_importer = false
                };
                Assert(AvatarSetupContextMenus.MapHumanoidStage(existingHumanoid, false) == AvatarSetupStatus.AlreadyConfigured,
                    "valid preserved Humanoid mapping should map to ALREADY_CONFIGURED");
                AvatarSetupVRChatReport existingVrchat = new AvatarSetupVRChatReport
                {
                    status = AvatarSetupStatus.Passed,
                    descriptor_existed_before = true,
                    descriptor_view_preserved = true
                };
                Assert(AvatarSetupContextMenus.MapVrchatStage(existingVrchat, false) == AvatarSetupStatus.AlreadyConfigured,
                    "preserved descriptor should map to ALREADY_CONFIGURED");
                AvatarSetupVRChatReport unavailable = new AvatarSetupVRChatReport { status = AvatarSetupStatus.Unavailable };
                Assert(AvatarSetupContextMenus.MapVrchatStage(unavailable, false) == AvatarSetupStatus.Unavailable,
                    "unavailable SDK state must remain UNAVAILABLE");
                Assert(AvatarSetupContextMenus.ComputeContextFinalStatus(AvatarSetupStatus.Passed, AvatarSetupStatus.Unavailable, false, false) == AvatarSetupStatus.Partial,
                    "Humanoid passed + VRChat unavailable must be PARTIAL");
                Assert(AvatarSetupContextMenus.ComputeContextFinalStatus(AvatarSetupStatus.AlreadyConfigured, AvatarSetupStatus.AlreadyConfigured, false, false) == AvatarSetupStatus.AlreadyConfigured,
                    "both stages already configured must be ALREADY_CONFIGURED");
                Assert(AvatarSetupContextMenus.ComputeContextFinalStatus(AvatarSetupStatus.RequiresReview, AvatarSetupStatus.Skipped, false, false) == AvatarSetupStatus.RequiresReview,
                    "Humanoid requires review must stay REQUIRES_REVIEW");
                Assert(AvatarSetupContextMenus.ComputeContextFinalStatus(AvatarSetupStatus.Passed, AvatarSetupStatus.Passed, false, false) == AvatarSetupStatus.Passed,
                    "both stages passed must be PASSED");
            });

            report.overall_status = failures.Count == 0 ? AvatarSetupStatus.Passed : AvatarSetupStatus.Failed;
            if (failures.Count > 0) report.errors = failures.ToArray();
            report.FreezeChecks();
            return report;
        }

        public static void RunAndWriteDefaultReport(bool batch)
        {
            AvatarSetupReport report = Run();
            string projectRoot = Path.GetDirectoryName(Application.dataPath);
            string reportPath = Path.Combine(projectRoot, "Reports", "avatar_setup", "self_tests.json");
            string dir = Path.GetDirectoryName(reportPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(reportPath, JsonUtility.ToJson(report, true), new UTF8Encoding(false));
            Debug.Log("[UnityAvatarSetup] Self-test report written: " + reportPath + " status=" + report.overall_status);
            if (batch && report.overall_status != AvatarSetupStatus.Passed) EditorApplication.Exit(1);
        }

        private static void RunCheck(AvatarSetupReport report, List<string> failures, string name, Action test)
        {
            try
            {
                test();
                report.AddCheck(name, AvatarSetupStatus.Passed, "synthetic self-test passed");
            }
            catch (Exception ex)
            {
                failures.Add(name + ": " + ex.Message);
                report.AddCheck(name, AvatarSetupStatus.Failed, ex.Message);
            }
        }

        private static void Assert(bool condition, string message)
        {
            if (!condition) throw new Exception(message);
        }

        private static void ExpectBone(AvatarSetupMappingResult result, HumanBodyBones bone, string expectedName)
        {
            Transform t;
            Assert(result.mappedTransforms.TryGetValue(bone, out t) && t != null, bone + " is unmapped");
            Assert(t.name == expectedName, bone + " expected " + expectedName + " but mapped to " + t.name);
        }

        private static void ExpectUnmapped(AvatarSetupMappingResult result, HumanBodyBones bone)
        {
            Transform t;
            Assert(!result.mappedTransforms.TryGetValue(bone, out t) || t == null, bone + " should be unmapped but mapped to " + (t != null ? t.name : "<null>"));
        }

        private static GameObject Bone(string name, Transform parent, Vector3 localPosition)
        {
            GameObject go = new GameObject(name);
            if (parent != null) go.transform.SetParent(parent, false);
            go.transform.localPosition = localPosition;
            go.transform.localRotation = Quaternion.identity;
            go.transform.localScale = Vector3.one;
            return go;
        }

        private static GameObject BuildSkeleton(bool withUpperChest, bool omitChest, bool upperChestWithoutChest)
        {
            GameObject root = Bone("TestModelRoot", null, Vector3.zero);
            Transform armature = Bone("Armature", root.transform, Vector3.zero).transform;
            Transform position = Bone("Position", armature, Vector3.zero).transform;
            Transform hips = Bone("Root", position, new Vector3(0f, 1.0f, 0f)).transform;
            Transform hip = Bone("Hip", hips, new Vector3(0f, -0.08f, 0f)).transform;
            Transform waist = Bone("Waist", hips, new Vector3(0f, 0.08f, 0f)).transform;
            Transform chest = null;
            Transform upperChest = null;
            Transform torsoTop;
            if (omitChest)
            {
                torsoTop = Bone("Spine", hips, new Vector3(0f, 0.12f, 0f)).transform;
                upperChest = torsoTop;
            }
            else if (upperChestWithoutChest)
            {
                Transform spine = Bone("Spine", hips, new Vector3(0f, 0.08f, 0f)).transform;
                upperChest = Bone("UpperChest", spine, new Vector3(0f, 0.1f, 0f)).transform;
                torsoTop = upperChest;
            }
            else
            {
                chest = Bone("Chest", waist, new Vector3(0f, 0.09f, 0f)).transform;
                if (withUpperChest)
                {
                    upperChest = Bone("UpperChest", chest, new Vector3(0f, 0.07f, 0f)).transform;
                    torsoTop = upperChest;
                }
                else
                {
                    torsoTop = chest;
                }
            }
            Transform neck = Bone("Neck", torsoTop, new Vector3(0f, 0.1f, 0f)).transform;
            Transform head = Bone("Head", neck, new Vector3(0f, 0.06f, 0f)).transform;
            Bone("Eye_L", head, new Vector3(0.04f, 0.07f, 0.08f));
            Bone("Eye_R", head, new Vector3(-0.04f, 0.07f, 0.08f));

            Transform shoulderL = Bone("Shoulder_L", torsoTop, new Vector3(0.02f, 0.02f, 0f)).transform;
            Transform armL = Bone("Arm_L", shoulderL, new Vector3(0.07f, 0f, 0f)).transform;
            Transform elbowL = Bone("Elbow_L", armL, new Vector3(0.2f, 0f, 0f)).transform;
            Bone("Wrist_L", elbowL, new Vector3(0.2f, 0f, 0f));
            Transform shoulderR = Bone("Shoulder_R", torsoTop, new Vector3(-0.02f, 0.02f, 0f)).transform;
            Transform armR = Bone("Arm_R", shoulderR, new Vector3(-0.07f, 0f, 0f)).transform;
            Transform elbowR = Bone("Elbow_R", armR, new Vector3(-0.2f, 0f, 0f)).transform;
            Bone("Wrist_R", elbowR, new Vector3(-0.2f, 0f, 0f));

            Transform thighL = Bone("Thigh_L", hip, new Vector3(0.08f, 0.05f, 0f)).transform;
            Transform kneeL = Bone("Knee_L", thighL, new Vector3(0f, -0.4f, 0f)).transform;
            Transform ankleL = Bone("Ankle_L", kneeL, new Vector3(0f, -0.4f, 0f)).transform;
            Bone("Toe_L", ankleL, new Vector3(0f, -0.08f, 0.1f));
            Transform thighR = Bone("Thigh_R", hip, new Vector3(-0.08f, 0.05f, 0f)).transform;
            Transform kneeR = Bone("Knee_R", thighR, new Vector3(0f, -0.4f, 0f)).transform;
            Transform ankleR = Bone("Ankle_R", kneeR, new Vector3(0f, -0.4f, 0f)).transform;
            Bone("Toe_R", ankleR, new Vector3(0f, -0.08f, 0.1f));
            return root;
        }
    }
}
