using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using UnityEditor;

namespace CharacterPipeline.EditorTools
{
    [Serializable]
    public class PrefabRebuildEntry
    {
        public string costumeId;
        public string variant;
        public string prefabAssetPath;
        public string fbxAssetPath;
        public bool rebuilt;
        public bool validated;
        public string error;
    }

    [Serializable]
    public class PrefabRebuildReport
    {
        public int schema_version = 1;
        public string operation = "shared_prefab_rebuild";
        public string status = "NOT_TESTED";
        public int total;
        public int rebuilt;
        public int failed;
        public PrefabRebuildEntry[] entries = new PrefabRebuildEntry[0];
    }

    public static class CharacterPrefabBuilder
    {
        [MenuItem("CharacterPipeline/Rebuild All Costume Prefabs")]
        public static void RebuildAll()
        {
            RunRebuildAll();
        }

        public static void RebuildAllBatch()
        {
            PrefabRebuildReport report = RunRebuildAll();
            string reportPath = Environment.GetEnvironmentVariable("CHARACTER_PIPELINE_PREFAB_REBUILD_REPORT");
            if (string.IsNullOrEmpty(reportPath))
            {
                reportPath = Path.Combine(Directory.GetCurrentDirectory(), "Reports", "prefab_rebuild.json");
            }
            string dir = Path.GetDirectoryName(reportPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(reportPath, JsonUtility.ToJson(report, true));
            if (report.status != "PASSED") EditorApplication.Exit(1);
        }

        public static PrefabRebuildReport RunRebuildAll()
        {
            List<PrefabRebuildEntry> entries = new List<PrefabRebuildEntry>();
            foreach (CharacterMaterialMapping.CostumeMapping costume in CharacterMaterialMapping.FindAllCostumes())
            {
                foreach (CharacterVariantMapping variantMapping in costume.mapping.variants)
                {
                    if (variantMapping == null) continue;
                    PrefabRebuildEntry entry = new PrefabRebuildEntry
                    {
                        costumeId = costume.costumeId,
                        variant = variantMapping.variant ?? "",
                        prefabAssetPath = variantMapping.prefabAssetPath ?? "",
                        fbxAssetPath = variantMapping.fbxAssetPath ?? "",
                    };
                    try
                    {
                        if (string.IsNullOrEmpty(entry.fbxAssetPath) || string.IsNullOrEmpty(entry.prefabAssetPath))
                        {
                            entry.error = "variant mapping is missing fbxAssetPath or prefabAssetPath";
                        }
                        else
                        {
                            CharacterModelImportSettings.EnforceForFbx(entry.fbxAssetPath, true);
                            AssetDatabase.ImportAsset(entry.fbxAssetPath, ImportAssetOptions.ForceUpdate);
                            GameObject model = AssetDatabase.LoadAssetAtPath<GameObject>(entry.fbxAssetPath);
                            if (model == null)
                            {
                                entry.error = "FBX model missing: " + entry.fbxAssetPath;
                            }
                            else
                            {
                                string prefabFolder = Path.GetDirectoryName(entry.prefabAssetPath).Replace('\\', '/');
                                EnsureFolder(prefabFolder);
                                GameObject instance = UnityEngine.Object.Instantiate(model);
                                try
                                {
                                    instance.name = costume.costumeId + "_" + entry.variant;
                                    int applied = CharacterMaterialMapping.ApplyToInstance(instance, variantMapping);
                                    GameObject saved = PrefabUtility.SaveAsPrefabAsset(instance, entry.prefabAssetPath);
                                    if (saved == null)
                                    {
                                        entry.error = "PrefabUtility.SaveAsPrefabAsset returned null for " + entry.prefabAssetPath;
                                    }
                                    else
                                    {
                                        entry.rebuilt = true;
                                        string validationError;
                                        if (ValidatePrefabRootBinding(entry.prefabAssetPath, entry.fbxAssetPath, out validationError))
                                        {
                                            entry.validated = true;
                                            Debug.Log("[CharacterPipeline] Rebuilt prefab " + entry.prefabAssetPath + " with " + applied + " mapped slots.");
                                        }
                                        else
                                        {
                                            entry.error = validationError;
                                            Debug.LogError("[CharacterPipeline] Rebuilt prefab failed avatar-root validation: " + entry.prefabAssetPath + ": " + validationError);
                                        }
                                    }
                                }
                                finally
                                {
                                    UnityEngine.Object.DestroyImmediate(instance);
                                }
                            }
                        }
                    }
                    catch (Exception ex)
                    {
                        entry.error = ex.GetType().Name + ": " + ex.Message;
                    }
                    entries.Add(entry);
                }
            }
            AssetDatabase.SaveAssets();
            AssetDatabase.Refresh();
            int failed = 0;
            int rebuilt = 0;
            foreach (PrefabRebuildEntry entry in entries)
            {
                if (entry.rebuilt) rebuilt++;
                if (!entry.validated) failed++;
            }
            PrefabRebuildReport report = new PrefabRebuildReport
            {
                status = failed == 0 && entries.Count > 0 ? "PASSED" : "FAILED",
                total = entries.Count,
                rebuilt = rebuilt,
                failed = failed,
                entries = entries.ToArray(),
            };
            if (entries.Count == 0)
            {
                Debug.LogError("[CharacterPipeline] No installed costumes/variants found for prefab rebuild.");
            }
            else if (failed > 0)
            {
                Debug.LogError("[CharacterPipeline] Prefab rebuild failed for " + failed + " of " + entries.Count + " variants.");
            }
            return report;
        }

        public static bool ValidatePrefabRootBinding(string prefabPath, string expectedFbxPath, out string error)
        {
            error = "";
            if (string.IsNullOrEmpty(prefabPath) || string.IsNullOrEmpty(expectedFbxPath))
            {
                error = "prefabPath and expectedFbxPath are required.";
                return false;
            }
            string normalizedPrefab = prefabPath.Replace('\\', '/');
            string normalizedFbx = expectedFbxPath.Replace('\\', '/');
            if (AssetDatabase.LoadAssetAtPath<GameObject>(normalizedPrefab) == null)
            {
                error = "Prefab asset missing: " + normalizedPrefab;
                return false;
            }
            Avatar fbxHumanoid = null;
            UnityEngine.Object[] fbxAssets = AssetDatabase.LoadAllAssetsAtPath(normalizedFbx);
            if (fbxAssets != null)
            {
                foreach (UnityEngine.Object asset in fbxAssets)
                {
                    Avatar candidate = asset as Avatar;
                    if (candidate != null && candidate.isHuman && candidate.isValid)
                    {
                        fbxHumanoid = candidate;
                        break;
                    }
                }
            }
            if (fbxHumanoid == null)
            {
                error = "Expected FBX has no valid Humanoid Avatar: " + normalizedFbx;
                return false;
            }
            GameObject root = PrefabUtility.LoadPrefabContents(normalizedPrefab);
            try
            {
                if (root == null)
                {
                    error = "PrefabUtility.LoadPrefabContents returned null for: " + normalizedPrefab;
                    return false;
                }
                Animator animator = root.GetComponent<Animator>();
                if (animator == null)
                {
                    error = "Prefab root '" + root.name + "' has no Animator (prefab root must be the avatar root).";
                    return false;
                }
                Avatar bound = animator.avatar;
                if (bound == null)
                {
                    error = "Prefab root Animator has no Avatar: " + normalizedPrefab;
                    return false;
                }
                if (!bound.isHuman || !bound.isValid)
                {
                    error = "Prefab root Animator Avatar is not a valid Humanoid Avatar (isHuman=" + bound.isHuman + ", isValid=" + bound.isValid + ").";
                    return false;
                }
                string boundPath = (AssetDatabase.GetAssetPath(bound) ?? "").Replace('\\', '/');
                if (!string.Equals(boundPath, normalizedFbx, StringComparison.OrdinalIgnoreCase))
                {
                    error = "Prefab root Animator Avatar is bound to '" + boundPath + "' instead of expected FBX '" + normalizedFbx + "'.";
                    return false;
                }
                return true;
            }
            finally
            {
                if (root != null) PrefabUtility.UnloadPrefabContents(root);
            }
        }

        private static void EnsureFolder(string folder)
        {
            if (string.IsNullOrEmpty(folder) || AssetDatabase.IsValidFolder(folder)) return;
            string parent = Path.GetDirectoryName(folder).Replace('\\', '/');
            string name = Path.GetFileName(folder);
            EnsureFolder(parent);
            AssetDatabase.CreateFolder(parent, name);
        }
    }
}
