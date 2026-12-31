using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;

namespace UnityAvatarSetup.Editor
{
    [Serializable]
    public sealed class AvatarSetupBoneOverride
    {
        public string human_bone = "";
        public string source_bone = "";
        public string note = "";
    }

    [Serializable]
    public sealed class AvatarSetupTargetConfig
    {
        public string prefab_path = "";
        public string avatar_root_path = "";
        public string root_resolution = "auto_unique_child";
        public bool auto_locate_prefab = true;
        public bool create_prefab_if_missing = false;
        public string prefab_create_folder = "Assets/AvatarSetup/Prefabs";
    }

    [Serializable]
    public sealed class AvatarSetupHumanoidConfig
    {
        public bool overwrite_existing_mapping = false;
        public bool auto_generate_if_unspecified = false;
        public string preset_path = "";
        public string save_preset_path = "";
        public string chest_mapping_override = "";
        public string upper_chest_mapping_override = "";
        public AvatarSetupBoneOverride[] bone_overrides = new AvatarSetupBoneOverride[0];
        public bool allow_inferred_chest_from_hierarchy = true;
        public bool allow_inferred_spine_from_hierarchy = true;
    }

    [Serializable]
    public sealed class AvatarSetupViewPositionConfig
    {
        public string mode = "Auto";
        public bool prefer_eye_bones = true;
        public string left_eye_human_bone = "LeftEye";
        public string right_eye_human_bone = "RightEye";
        public float[] eye_offset = new float[] { 0f, 0f, 0f };
        public float[] head_offset = new float[] { 0f, 0.07f, 0.08f };
        public bool scale_offset_with_avatar = true;
        public float reference_avatar_height = 1.65f;
        public float bounds_margin_factor = 0.25f;
        public float max_head_distance_height_factor = 0.35f;
    }

    [Serializable]
    public sealed class AvatarSetupVRChatConfig
    {
        public bool overwrite_existing_descriptor_settings = false;
        public string descriptor_type_full_name = "VRC.SDK3.Avatars.Components.VRCAvatarDescriptor";
        public string view_position_property_name = "ViewPosition";
    }

    [Serializable]
    public sealed class AvatarSetupRunConfig
    {
        public string mode = "All";
        public bool dry_run = false;
        public bool require_vrchat_sdk = false;
        public string report_path = "";
    }

    [Serializable]
    public sealed class AvatarSetupConfig
    {
        public int schema_version = 1;
        public string source_fbx_path = "";
        public AvatarSetupTargetConfig target = new AvatarSetupTargetConfig();
        public AvatarSetupHumanoidConfig humanoid = new AvatarSetupHumanoidConfig();
        public AvatarSetupViewPositionConfig view_position = new AvatarSetupViewPositionConfig();
        public AvatarSetupVRChatConfig vrchat = new AvatarSetupVRChatConfig();
        public AvatarSetupRunConfig run = new AvatarSetupRunConfig();

        public static AvatarSetupConfig LoadFromFile(string path)
        {
            if (string.IsNullOrEmpty(path)) throw new ArgumentException("Configuration path is empty.");
            string fullPath = Path.GetFullPath(path);
            if (!File.Exists(fullPath)) throw new FileNotFoundException("Avatar setup configuration not found: " + fullPath, fullPath);
            string json = File.ReadAllText(fullPath);
            AvatarSetupConfig config = JsonUtility.FromJson<AvatarSetupConfig>(json);
            if (config == null) throw new InvalidDataException("Failed to parse avatar setup configuration JSON: " + fullPath);
            config.Normalize();
            return config;
        }

        public void Normalize()
        {
            if (target == null) target = new AvatarSetupTargetConfig();
            if (humanoid == null) humanoid = new AvatarSetupHumanoidConfig();
            if (view_position == null) view_position = new AvatarSetupViewPositionConfig();
            if (vrchat == null) vrchat = new AvatarSetupVRChatConfig();
            if (run == null) run = new AvatarSetupRunConfig();

            source_fbx_path = NormalizeAssetPath(source_fbx_path);
            target.prefab_path = NormalizeAssetPath(target.prefab_path);
            target.avatar_root_path = (target.avatar_root_path ?? string.Empty).Trim().Trim('/');
            target.root_resolution = string.IsNullOrEmpty(target.root_resolution) ? "auto_unique_child" : target.root_resolution.Trim();
            target.prefab_create_folder = NormalizeAssetPath(target.prefab_create_folder);
            if (string.IsNullOrEmpty(target.prefab_create_folder)) target.prefab_create_folder = "Assets/AvatarSetup/Prefabs";

            humanoid.bone_overrides = humanoid.bone_overrides ?? new AvatarSetupBoneOverride[0];
            for (int i = 0; i < humanoid.bone_overrides.Length; i++)
            {
                if (humanoid.bone_overrides[i] == null) humanoid.bone_overrides[i] = new AvatarSetupBoneOverride();
                humanoid.bone_overrides[i].human_bone = (humanoid.bone_overrides[i].human_bone ?? string.Empty).Trim();
                humanoid.bone_overrides[i].source_bone = (humanoid.bone_overrides[i].source_bone ?? string.Empty).Trim();
                humanoid.bone_overrides[i].note = (humanoid.bone_overrides[i].note ?? string.Empty).Trim();
            }
            humanoid.preset_path = (humanoid.preset_path ?? string.Empty).Trim();
            humanoid.save_preset_path = (humanoid.save_preset_path ?? string.Empty).Trim();
            humanoid.chest_mapping_override = (humanoid.chest_mapping_override ?? string.Empty).Trim();
            humanoid.upper_chest_mapping_override = (humanoid.upper_chest_mapping_override ?? string.Empty).Trim();

            view_position.mode = string.IsNullOrEmpty(view_position.mode) ? "Auto" : view_position.mode.Trim();
            if (view_position.eye_offset == null || view_position.eye_offset.Length != 3)
                view_position.eye_offset = new float[] { 0f, 0f, 0f };
            if (view_position.head_offset == null || view_position.head_offset.Length != 3)
                view_position.head_offset = new float[] { 0f, 0.07f, 0.08f };
            if (view_position.reference_avatar_height <= 0f) view_position.reference_avatar_height = 1.65f;
            if (view_position.bounds_margin_factor < 0f) view_position.bounds_margin_factor = 0f;
            if (view_position.max_head_distance_height_factor <= 0f) view_position.max_head_distance_height_factor = 0.35f;
            view_position.left_eye_human_bone = string.IsNullOrEmpty(view_position.left_eye_human_bone) ? "LeftEye" : view_position.left_eye_human_bone.Trim();
            view_position.right_eye_human_bone = string.IsNullOrEmpty(view_position.right_eye_human_bone) ? "RightEye" : view_position.right_eye_human_bone.Trim();

            if (string.IsNullOrEmpty(vrchat.descriptor_type_full_name))
                vrchat.descriptor_type_full_name = "VRC.SDK3.Avatars.Components.VRCAvatarDescriptor";
            if (string.IsNullOrEmpty(vrchat.view_position_property_name))
                vrchat.view_position_property_name = "ViewPosition";

            run.mode = string.IsNullOrEmpty(run.mode) ? "All" : run.mode.Trim();
            run.report_path = (run.report_path ?? string.Empty).Trim();
        }

        public List<string> Validate()
        {
            List<string> errors = new List<string>();
            if (schema_version != 1) errors.Add("schema_version must be 1 (found " + schema_version + ").");
            if (string.IsNullOrEmpty(source_fbx_path))
            {
                errors.Add("source_fbx_path is required.");
            }
            else
            {
                if (!IsSafeAssetPath(source_fbx_path)) errors.Add("source_fbx_path must be a project-relative Assets/... path without '..': " + source_fbx_path);
                if (!source_fbx_path.EndsWith(".fbx", StringComparison.OrdinalIgnoreCase)) errors.Add("source_fbx_path must end with .fbx: " + source_fbx_path);
            }
            if (!string.IsNullOrEmpty(target.prefab_path))
            {
                if (!IsSafeAssetPath(target.prefab_path)) errors.Add("target.prefab_path must be a project-relative Assets/... path without '..': " + target.prefab_path);
                if (!target.prefab_path.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase)) errors.Add("target.prefab_path must end with .prefab: " + target.prefab_path);
            }
            if (!string.IsNullOrEmpty(target.avatar_root_path) && target.avatar_root_path.StartsWith("/", StringComparison.Ordinal))
                errors.Add("target.avatar_root_path must be relative to the prefab root.");
            if (!IsOneOf(target.root_resolution, "auto_unique_child", "prefab_root_only", "explicit_path"))
                errors.Add("target.root_resolution must be auto_unique_child, prefab_root_only or explicit_path (found " + target.root_resolution + ").");
            if (string.Equals(target.root_resolution, "explicit_path", StringComparison.OrdinalIgnoreCase) && string.IsNullOrEmpty(target.avatar_root_path))
                errors.Add("target.root_resolution=explicit_path requires target.avatar_root_path.");
            if (target.create_prefab_if_missing && string.IsNullOrEmpty(target.prefab_path))
                errors.Add("target.prefab_path is required when target.create_prefab_if_missing is true.");
            if (!string.IsNullOrEmpty(target.prefab_create_folder) && !IsSafeAssetPath(target.prefab_create_folder))
                errors.Add("target.prefab_create_folder must be a project-relative Assets/... path.");

            HashSet<string> seenOverrides = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (humanoid.bone_overrides != null)
            {
                for (int i = 0; i < humanoid.bone_overrides.Length; i++)
                {
                    AvatarSetupBoneOverride entry = humanoid.bone_overrides[i];
                    if (entry == null) continue;
                    if (string.IsNullOrEmpty(entry.human_bone)) errors.Add("humanoid.bone_overrides[" + i + "].human_bone is required.");
                    if (string.IsNullOrEmpty(entry.source_bone)) errors.Add("humanoid.bone_overrides[" + i + "].source_bone is required.");
                    if (!string.IsNullOrEmpty(entry.human_bone) && !seenOverrides.Add(entry.human_bone))
                        errors.Add("Duplicate humanoid bone override for human bone: " + entry.human_bone);
                }
            }

            if (!IsFiniteArray3(view_position.eye_offset)) errors.Add("view_position.eye_offset must contain 3 finite numbers.");
            if (!IsFiniteArray3(view_position.head_offset)) errors.Add("view_position.head_offset must contain 3 finite numbers.");
            if (!IsOneOf(view_position.mode, "Auto", "Eyes", "HeadOffset"))
                errors.Add("view_position.mode must be Auto, Eyes or HeadOffset (found " + view_position.mode + ").");
            if (!IsOneOf(run.mode, "All", "Humanoid", "VRChat"))
                errors.Add("run.mode must be All, Humanoid or VRChat (found " + run.mode + ").");
            try
            {
                HumanBodyBones left;
                HumanBodyBones right;
                if (!TryParseHumanBone(view_position.left_eye_human_bone, out left)) errors.Add("view_position.left_eye_human_bone is not a valid HumanBodyBones name: " + view_position.left_eye_human_bone);
                if (!TryParseHumanBone(view_position.right_eye_human_bone, out right)) errors.Add("view_position.right_eye_human_bone is not a valid HumanBodyBones name: " + view_position.right_eye_human_bone);
            }
            catch (Exception ex)
            {
                errors.Add("Unable to validate eye human bone names: " + ex.Message);
            }
            if (string.IsNullOrEmpty(vrchat.descriptor_type_full_name))
                errors.Add("vrchat.descriptor_type_full_name is required.");
            if (string.IsNullOrEmpty(vrchat.view_position_property_name))
                errors.Add("vrchat.view_position_property_name is required.");
            if (!(view_position.reference_avatar_height > 0f) || float.IsNaN(view_position.reference_avatar_height) || float.IsInfinity(view_position.reference_avatar_height))
                errors.Add("view_position.reference_avatar_height must be a finite positive number.");
            if (float.IsNaN(view_position.bounds_margin_factor) || float.IsInfinity(view_position.bounds_margin_factor) || view_position.bounds_margin_factor < 0f)
                errors.Add("view_position.bounds_margin_factor must be a finite non-negative number.");
            if (!(view_position.max_head_distance_height_factor > 0f) || float.IsNaN(view_position.max_head_distance_height_factor) || float.IsInfinity(view_position.max_head_distance_height_factor))
                errors.Add("view_position.max_head_distance_height_factor must be a finite positive number.");
            return errors;
        }

        public static string NormalizeAssetPath(string value)
        {
            if (string.IsNullOrEmpty(value)) return string.Empty;
            string path = value.Trim().Replace('\\', '/');
            while (path.Contains("//")) path = path.Replace("//", "/");
            return path;
        }

        public static bool IsSafeAssetPath(string path)
        {
            if (string.IsNullOrEmpty(path)) return false;
            if (!path.StartsWith("Assets/", StringComparison.Ordinal)) return false;
            if (path.IndexOf("..", StringComparison.Ordinal) >= 0) return false;
            return true;
        }

        public static bool IsFiniteArray3(float[] values)
        {
            if (values == null || values.Length != 3) return false;
            for (int i = 0; i < 3; i++)
            {
                if (float.IsNaN(values[i]) || float.IsInfinity(values[i])) return false;
            }
            return true;
        }

        public static Vector3 ToVector3(float[] values)
        {
            if (values == null || values.Length != 3) return Vector3.zero;
            return new Vector3(values[0], values[1], values[2]);
        }

        public static float[] ToArray3(Vector3 value)
        {
            return new float[] { value.x, value.y, value.z };
        }

        private static bool IsOneOf(string value, params string[] allowed)
        {
            if (allowed == null) return false;
            for (int i = 0; i < allowed.Length; i++)
            {
                if (string.Equals(value, allowed[i], StringComparison.OrdinalIgnoreCase)) return true;
            }
            return false;
        }

        public static bool TryParseHumanBone(string value, out HumanBodyBones bone)
        {
            bone = HumanBodyBones.Hips;
            if (string.IsNullOrEmpty(value)) return false;
            string trimmed = value.Trim();
            if (Enum.TryParse<HumanBodyBones>(trimmed, true, out bone) && bone != HumanBodyBones.LastBone)
            {
                return true;
            }
            string compact = CompactName(trimmed);
            int count = Math.Min(HumanTrait.BoneCount, HumanTrait.BoneName != null ? HumanTrait.BoneName.Length : 0);
            for (int i = 0; i < count; i++)
            {
                string traitName = HumanTrait.BoneName[i];
                if (CompactName(traitName) == compact)
                {
                    bone = (HumanBodyBones)i;
                    return bone != HumanBodyBones.LastBone;
                }
            }
            return false;
        }

        public static string HumanName(HumanBodyBones bone)
        {
            int index = (int)bone;
            if (HumanTrait.BoneName != null && index >= 0 && index < HumanTrait.BoneName.Length)
            {
                return HumanTrait.BoneName[index];
            }
            return bone.ToString();
        }

        public static bool IsRequiredHumanBone(HumanBodyBones bone)
        {
            if (bone == HumanBodyBones.Hips || bone == HumanBodyBones.Spine || bone == HumanBodyBones.Chest ||
                bone == HumanBodyBones.Neck || bone == HumanBodyBones.Head)
                return true;
            int index = (int)bone;
            if (index >= 0 && index < Math.Min(HumanTrait.BoneCount, HumanTrait.BoneName.Length))
            {
                try { return HumanTrait.RequiredBone(index); }
                catch { return false; }
            }
            return false;
        }

        internal static string CompactName(string value)
        {
            if (string.IsNullOrEmpty(value)) return string.Empty;
            char[] buffer = new char[value.Length];
            int n = 0;
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (char.IsLetterOrDigit(c)) buffer[n++] = char.ToLowerInvariant(c);
            }
            return new string(buffer, 0, n);
        }
    }
}
