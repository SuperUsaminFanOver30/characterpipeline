using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace CharacterPipeline.EditorTools
{
    [Serializable]
    public class CharacterValidationCheck
    {
        public string name;
        public string status;
        public string details;
    }

    [Serializable]
    public class CharacterValidationReport
    {
        public int schema_version = 1;
        public string unity_version;
        public string status;
        public string visual_quality_review = "REQUIRES_MANUAL_REVIEW";
        public string[] status_definitions = new string[] { "PASSED", "FAILED", "DISABLED", "NOT_APPLICABLE", "NOT_TESTED" };
        public string unity_editor_validation = "NOT_TESTED";
        public string unity_runtime_validation = "NOT_TESTED";
        public bool script_compilation_failed;
        public CharacterValidationCheck[] checks;
    }

    public static class CharacterEditorValidator
    {
        [MenuItem("CharacterPipeline/Run Unity Editor Validator")]
        public static void RunFromMenu()
        {
            string reportPath = Path.Combine(Directory.GetCurrentDirectory(), "Reports", "unity_editor_validation.json");
            RunAndWrite(reportPath);
        }

        public static void RunBatch()
        {
            string reportPath = Environment.GetEnvironmentVariable("M8_VALIDATION_REPORT");
            if (string.IsNullOrEmpty(reportPath))
            {
                reportPath = Path.Combine(Directory.GetCurrentDirectory(), "Reports", "unity_editor_validation.json");
            }
            RunAndWrite(reportPath);
        }

        private static void RunAndWrite(string reportPath)
        {
            CharacterValidationReport report = ValidateProject();
            string dir = Path.GetDirectoryName(reportPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(reportPath, JsonUtility.ToJson(report, true));
            if (report.status != "PASSED") EditorApplication.Exit(1);
        }

        public static CharacterValidationReport ValidateProject()
        {
            var checks = new List<CharacterValidationCheck>();
            bool failedCompile = EditorUtility.scriptCompilationFailed;
            checks.Add(new CharacterValidationCheck
            {
                name = "script_compilation",
                status = failedCompile ? "FAILED" : "PASSED",
                details = failedCompile ? "EditorUtility.scriptCompilationFailed is true" : "No script compilation failure reported."
            });
            var shaderErrors = new List<string>();
            foreach (string guid in AssetDatabase.FindAssets("t:Shader", new[] { "Assets/CharacterPipeline/Shaders" }))
            {
                Shader shader = AssetDatabase.LoadAssetAtPath<Shader>(AssetDatabase.GUIDToAssetPath(guid));
                if (shader == null) continue;
                if (!shader.isSupported) shaderErrors.Add(shader.name + ": not supported");
            }
            checks.Add(new CharacterValidationCheck
            {
                name = "shared_shader_compilation",
                status = shaderErrors.Count == 0 ? "PASSED" : "FAILED",
                details = shaderErrors.Count == 0 ? "Shared shaders checked" : string.Join("; ", shaderErrors)
            });
            var globalIssues = new List<string>();
            var prefabRootIssues = new List<string>();
            int prefabRootsChecked = 0;
            var resourceKeys = new HashSet<string>(StringComparer.Ordinal);
            var guidOwners = new Dictionary<string, string>(StringComparer.Ordinal);
            int installed = 0;
            foreach (CharacterMaterialMapping.CostumeMapping costume in CharacterMaterialMapping.FindAllCostumes())
            {
                installed++;
                foreach (CharacterVariantMapping variant in costume.mapping.variants)
                {
                    if (variant == null) continue;
                    if (variant.slots != null)
                    {
                        foreach (CharacterSlotMapping slot in variant.slots)
                        {
                            if (slot == null) continue;
                            Material mat = AssetDatabase.LoadAssetAtPath<Material>(slot.materialAssetPath);
                            if (mat == null) globalIssues.Add(costume.costumeId + ": missing material " + slot.materialAssetPath);
                            else if (!string.IsNullOrEmpty(slot.materialResourcePath))
                            {
                                Material loaded = Resources.Load<Material>(slot.materialResourcePath);
                                if (loaded == null) globalIssues.Add(costume.costumeId + ": missing material resource " + slot.materialResourcePath);
                            }
                        }
                    }
                    if (!string.IsNullOrEmpty(variant.fbxAssetPath) && AssetDatabase.LoadAssetAtPath<GameObject>(variant.fbxAssetPath) == null)
                        globalIssues.Add(costume.costumeId + ": missing FBX " + variant.fbxAssetPath);
                    if (!string.IsNullOrEmpty(variant.prefabAssetPath))
                    {
                        if (AssetDatabase.LoadAssetAtPath<GameObject>(variant.prefabAssetPath) == null)
                        {
                            globalIssues.Add(costume.costumeId + ": missing prefab " + variant.prefabAssetPath);
                        }
                        else
                        {
                            prefabRootsChecked++;
                            string prefabRootError;
                            if (!CharacterPrefabBuilder.ValidatePrefabRootBinding(variant.prefabAssetPath, variant.fbxAssetPath, out prefabRootError))
                            {
                                prefabRootIssues.Add(costume.costumeId + "/" + variant.variant + ": " + prefabRootError);
                            }
                        }
                    }
                }
                foreach (string guid in AssetDatabase.FindAssets("t:Object", new[] { "Assets/Characters/" + costume.costumeId }))
                {
                    string path = AssetDatabase.GUIDToAssetPath(guid);
                    string owner;
                    if (guidOwners.TryGetValue(guid, out owner) && owner != costume.costumeId)
                        globalIssues.Add("GUID collision " + guid + " between " + owner + " and " + costume.costumeId);
                    else guidOwners[guid] = costume.costumeId;
                    if (path.Contains("/Resources/"))
                    {
                        int idx = path.IndexOf("/Resources/", StringComparison.Ordinal);
                        string key = Path.GetDirectoryName(path.Substring(idx + "/Resources/".Length)).Replace('\\', '/') + "/" + Path.GetFileNameWithoutExtension(path);
                        key = key.TrimStart('/');
                        if (!resourceKeys.Add(key)) globalIssues.Add("Resources key collision: " + key);
                    }
                }
                foreach (string guid in AssetDatabase.FindAssets("t:Scene", new[] { "Assets/Characters/" + costume.costumeId + "/Debug/Scenes" }))
                {
                    string scenePath = AssetDatabase.GUIDToAssetPath(guid);
                    foreach (EditorBuildSettingsScene buildScene in EditorBuildSettings.scenes)
                    {
                        if (buildScene != null && buildScene.path == scenePath)
                            globalIssues.Add("debug scene in build settings: " + scenePath);
                    }
                }
            }
            if (installed == 0) globalIssues.Add("no installed costumes found under Assets/Characters");
            checks.Add(new CharacterValidationCheck
            {
                name = "shared_project_collisions_and_build_scenes",
                status = globalIssues.Count == 0 ? "PASSED" : "FAILED",
                details = globalIssues.Count == 0 ? "Checked " + installed + " costumes: unique GUIDs, Resources keys, mappings; debug scenes excluded from builds." : string.Join("; ", globalIssues)
            });
            checks.Add(new CharacterValidationCheck
            {
                name = "prefab_avatar_root_binding",
                status = prefabRootIssues.Count == 0 ? "PASSED" : "FAILED",
                details = prefabRootIssues.Count == 0
                    ? "Checked " + prefabRootsChecked + " prefabs: root Animator is bound to the variant FBX valid Humanoid Avatar."
                    : string.Join("; ", prefabRootIssues.ToArray())
            });
            bool anyFailed = checks.Exists(c => c.status == "FAILED");
            CharacterValidationReport report = new CharacterValidationReport
            {
                unity_version = Application.unityVersion,
                status = anyFailed ? "FAILED" : "PASSED",
                script_compilation_failed = failedCompile,
                checks = checks.ToArray()
            };
            return report;
        }
    }
}
