using System.Collections.Generic;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace CharacterPipeline.EditorTools
{
    /// <summary>
    /// Shared editor helper for rebuilding debug scenes. Debug scenes live under
    /// Assets/Characters/&lt;id&gt;/Debug/Scenes and are deliberately never added to
    /// EditorBuildSettings or player builds.
    /// </summary>
    public static class CharacterSceneBuilder
    {
        [MenuItem("CharacterPipeline/Validate Loaded Costume Prototype Assets")]
        public static void ValidateLoadedPrototypeAssets()
        {
            foreach (CharacterMaterialMapping.CostumeMapping costume in CharacterMaterialMapping.FindAllCostumes())
            {
                foreach (CharacterVariantMapping variantMapping in costume.mapping.variants)
                {
                    if (variantMapping == null) continue;
                    GameObject modelAsset = AssetDatabase.LoadAssetAtPath<GameObject>(variantMapping.fbxAssetPath);
                    Debug.Log("[CharacterPipeline] Costume=" + costume.costumeId + " Variant=" + variantMapping.variant +
                              " model=" + variantMapping.fbxAssetPath + " prefab=" + variantMapping.prefabAssetPath +
                              (modelAsset == null ? " NOT_LOADED" : " LOADED"));
                }
            }
        }

        [MenuItem("CharacterPipeline/Report Debug Scene Build Exclusion")]
        public static void ReportDebugSceneBuildExclusion()
        {
            var debugScenes = new List<string>();
            foreach (string guid in AssetDatabase.FindAssets("t:Scene", new[] { CharacterMaterialMapping.CharactersRoot }))
            {
                string path = AssetDatabase.GUIDToAssetPath(guid);
                if (path.Contains("/Debug/Scenes/")) debugScenes.Add(path);
            }
            foreach (string path in debugScenes)
            {
                foreach (EditorBuildSettingsScene buildScene in EditorBuildSettings.scenes)
                {
                    if (buildScene != null && buildScene.path == path)
                    {
                        Debug.LogError("[CharacterPipeline] Debug scene must stay out of builds: " + path);
                        return;
                    }
                }
            }
            Debug.Log("[CharacterPipeline] Checked " + debugScenes.Count + " debug scenes: none are in EditorBuildSettings.");
        }
    }
}
