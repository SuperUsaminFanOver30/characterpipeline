using System;
using System.Collections.Generic;

namespace UnityAvatarSetup.Editor
{
    public static class AvatarSetupStatus
    {
        public const string Passed = "PASSED";
        public const string Failed = "FAILED";
        public const string RequiresReview = "REQUIRES_REVIEW";
        public const string Blocked = "BLOCKED";
        public const string Unavailable = "UNAVAILABLE";
        public const string NotTested = "NOT_TESTED";
        public const string DryRun = "DRY_RUN";
        public const string Partial = "PARTIAL";
        public const string AlreadyConfigured = "ALREADY_CONFIGURED";
        public const string Skipped = "SKIPPED";
        public const string Preserved = "PRESERVED";
        public const string Updated = "UPDATED";
        public const string Created = "CREATED";
        public const string Planned = "PLANNED";
        public const string NotApplicable = "NOT_APPLICABLE";
    }

    [Serializable]
    public sealed class AvatarSetupValidationCheck
    {
        public string name = "";
        public string status = AvatarSetupStatus.NotTested;
        public string details = "";
    }

    [Serializable]
    public sealed class AvatarSetupOverrideRecord
    {
        public string human_bone = "";
        public string configured_source_bone = "";
        public string resolved_source_path = "";
        public string origin = "";
        public string note = "";
        public bool applied = false;
        public string status = "";
    }

    [Serializable]
    public sealed class AvatarSetupAnimatorCandidate
    {
        public string path = "";
        public string name = "";
        public bool has_avatar = false;
        public bool avatar_is_human = false;
        public bool avatar_is_valid = false;
    }

    [Serializable]
    public sealed class AvatarSetupResolvedBone
    {
        public string human_bone = "";
        public string unity_human_name = "";
        public string source_bone_path = "";
        public string source_bone_name = "";
        public bool required = false;
        public bool mapped = false;
        public string resolution = "";
        public string evidence = "";
        public bool explicit_override = false;
        public bool inferred = false;
    }

    [Serializable]
    public sealed class AvatarSetupHumanoidReport
    {
        public string status = AvatarSetupStatus.NotTested;
        public string source_fbx_path = "";
        public string fbx_guid = "";
        public bool dry_run = false;
        public string animation_type_before = "";
        public string animation_type_after = "";
        public string avatar_setup_before = "";
        public string avatar_setup_after = "";
        public bool preserved_existing_mapping = false;
        public bool mapping_applied = false;
        public bool mapping_written_to_importer = false;
        public string bone_naming_convention = "";
        public string avatar_asset_path = "";
        public string avatar_name = "";
        public bool avatar_exists = false;
        public bool avatar_is_human = false;
        public bool avatar_is_valid = false;
        public bool test_avatar_built = false;
        public bool test_avatar_valid = false;
        public string chest_status = "";
        public string upper_chest_status = "";
        public string chest_source_path = "";
        public string spine_source_path = "";
        public string upper_chest_source_path = "";
        public string hips_source_path = "";
        public string neck_source_path = "";
        public string head_source_path = "";
        public bool requires_review = false;
        public string review_reason = "";
        public AvatarSetupResolvedBone[] resolved_bones = new AvatarSetupResolvedBone[0];
        public AvatarSetupOverrideRecord[] explicit_overrides = new AvatarSetupOverrideRecord[0];
        public string[] missing_required_bones = new string[0];
        public string[] ambiguous_bones = new string[0];
        public string[] warnings = new string[0];
        public string[] errors = new string[0];
    }

    [Serializable]
    public sealed class AvatarSetupVRChatReport
    {
        public string status = AvatarSetupStatus.NotTested;
        public string sdk_status = "";
        public string sdk_assembly = "";
        public string sdk_package_name = "";
        public string sdk_package_version = "";
        public string descriptor_type = "";
        public string descriptor_property_name = "";
        public bool dry_run = false;
        public string prefab_path = "";
        public string prefab_resolution = "";
        public string avatar_root_path = "";
        public string avatar_root_name = "";
        public string avatar_root_resolution = "";
        public bool prefab_root_has_animator = false;
        public int animator_candidate_count = 0;
        public string[] animator_candidate_paths = new string[0];
        public AvatarSetupAnimatorCandidate[] animator_candidates = new AvatarSetupAnimatorCandidate[0];
        public string avatar_name = "";
        public string avatar_asset_path = "";
        public bool descriptor_existed_before = false;
        public bool descriptor_exists_after = false;
        public bool descriptor_created = false;
        public bool descriptor_updated = false;
        public bool descriptor_view_preserved = false;
        public bool view_position_written = false;
        public bool head_bone_valid = false;
        public string head_bone_path = "";
        public string head_bone_name = "";
        public bool eye_bones_used = false;
        public string left_eye_bone_path = "";
        public string right_eye_bone_path = "";
        public string viewpoint_source = "";
        public float[] view_position_local = new float[3];
        public float[] head_position_local = new float[3];
        public float[] avatar_bounds_min_local = new float[3];
        public float[] avatar_bounds_max_local = new float[3];
        public float avatar_height_local = 0f;
        public bool bounds_from_renderers = false;
        public bool view_position_finite = false;
        public bool view_position_within_bounds = false;
        public bool view_position_relative_to_head = false;
        public bool view_position_matches_expected = false;
        public bool existing_descriptor_settings_evaluated = false;
        public bool existing_descriptor_settings_preserved = false;
        public string[] changed_descriptor_fields = new string[0];
        public string view_position_coordinate_space = "avatar_root_local";
        public bool scene_object = false;
        public string scene_path = "";
        public bool scene_marked_dirty = false;
        public bool undo_recorded = false;
        public string[] warnings = new string[0];
        public string[] errors = new string[0];
    }

    [Serializable]
    public sealed class AvatarSetupContextEntryReport
    {
        public int schema_version = 1;
        public string tool_name = "Unity Avatar Setup";
        public string tool_version = "1.1.0";
        public string unity_version = "";
        public string selection_origin = "";
        public string selected_object_name = "";
        public string selected_asset_path = "";
        public string selection_kind = "";
        public string asset_classification = "";
        public string resolved_avatar_root = "";
        public string resolved_avatar_root_path = "";
        public string avatar_root_resolution = "";
        public bool prefab_root_has_animator = false;
        public int animator_candidate_count = 0;
        public string[] animator_candidate_paths = new string[0];
        public AvatarSetupAnimatorCandidate[] animator_candidates = new AvatarSetupAnimatorCandidate[0];
        public string scene_path = "";
        public string source_fbx_path = "";
        public string target_prefab_path = "";
        public string config_source = "";
        public string config_path = "";
        public bool config_temporary = true;
        public bool dry_run = false;
        public string humanoid_status = AvatarSetupStatus.Skipped;
        public string vrchat_status = AvatarSetupStatus.Skipped;
        public string final_status = AvatarSetupStatus.Failed;
        public bool avatar_is_human = false;
        public bool avatar_is_valid = false;
        public string chest_status = "";
        public string upper_chest_status = "";
        public string chest_source_path = "";
        public string upper_chest_source_path = "";
        public string sdk_status = "";
        public string descriptor_type = "";
        public bool descriptor_existed_before = false;
        public bool descriptor_created = false;
        public bool descriptor_updated = false;
        public bool descriptor_view_preserved = false;
        public string head_bone_path = "";
        public bool head_bone_valid = false;
        public bool eye_bones_used = false;
        public string left_eye_bone_path = "";
        public string right_eye_bone_path = "";
        public string viewpoint_source = "";
        public string view_position_coordinate_space = "avatar_root_local";
        public float[] view_position_local = new float[3];
        public float[] head_position_local = new float[3];
        public float[] avatar_bounds_min_local = new float[3];
        public float[] avatar_bounds_max_local = new float[3];
        public float avatar_height_local = 0f;
        public bool view_position_finite = false;
        public bool view_position_within_bounds = false;
        public bool view_position_relative_to_head = false;
        public bool existing_descriptor_settings_evaluated = false;
        public bool existing_descriptor_settings_preserved = false;
        public string[] changed_descriptor_fields = new string[0];
        public bool scene_modified = false;
        public bool scene_dirty_marked = false;
        public bool undo_recorded = false;
        public bool prefab_instance_preserved = false;
        public bool prefab_contents_unloaded = true;
        public bool source_prefab_modified = false;
        public string change_scope = "NONE";
        public string[] modified_assets = new string[0];
        public string[] warnings = new string[0];
        public string[] errors = new string[0];
        public string report_path = "";
        public AvatarSetupReport underlying_report = new AvatarSetupReport();
    }

    [Serializable]
    public sealed class AvatarSetupContextAggregateReport
    {
        public int schema_version = 1;
        public string tool_name = "Unity Avatar Setup";
        public string tool_version = "1.1.0";
        public string unity_version = "";
        public string selection_origin = "";
        public bool dry_run = false;
        public string overall_status = AvatarSetupStatus.Failed;
        public int selected_objects = 0;
        public int total_entries = 0;
        public int duplicate_selections = 0;
        public int passed = 0;
        public int already_configured = 0;
        public int partial = 0;
        public int requires_review = 0;
        public int failed = 0;
        public int skipped = 0;
        public int unavailable = 0;
        public int dry_run_entries = 0;
        public string aggregate_report_path = "";
        public string report_directory = "";
        public AvatarSetupContextEntryReport[] entries = new AvatarSetupContextEntryReport[0];
        public string[] modified_assets = new string[0];
        public string[] warnings = new string[0];
        public string[] errors = new string[0];
    }

    [Serializable]
    public sealed class AvatarSetupReport
    {
        public int schema_version = 1;
        public string tool_name = "Unity Avatar Setup";
        public string tool_version = "1.1.0";
        public string unity_version = "";
        public string mode = "All";
        public bool dry_run = false;
        public string config_path = "";
        public string source_fbx_path = "";
        public string target_prefab_path = "";
        public string overall_status = AvatarSetupStatus.NotTested;
        public string humanoid_status = AvatarSetupStatus.Skipped;
        public string vrchat_status = AvatarSetupStatus.Skipped;
        public bool requires_review = false;
        public AvatarSetupHumanoidReport humanoid = new AvatarSetupHumanoidReport();
        public AvatarSetupVRChatReport vrchat = new AvatarSetupVRChatReport();
        public AvatarSetupValidationCheck[] checks = new AvatarSetupValidationCheck[0];
        public string[] errors = new string[0];
        public string[] warnings = new string[0];

        [NonSerialized] public List<AvatarSetupValidationCheck> CheckList = new List<AvatarSetupValidationCheck>();

        public void AddCheck(string name, string status, string details)
        {
            if (CheckList == null) CheckList = new List<AvatarSetupValidationCheck>();
            CheckList.Add(new AvatarSetupValidationCheck { name = name, status = status, details = details });
        }

        public void FreezeChecks()
        {
            checks = CheckList != null ? CheckList.ToArray() : new AvatarSetupValidationCheck[0];
        }
    }
}
