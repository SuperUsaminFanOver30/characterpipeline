using UnityEngine;
using UnityEditor;

namespace CharacterPipeline.EditorTools
{
    public static class CharacterPrefabBuilder
    {
        [MenuItem("CharacterPipeline/Rebuild All Costume Prefabs")]
        public static void RebuildAll()
        {
            foreach (CharacterMaterialMapping.CostumeMapping costume in CharacterMaterialMapping.FindAllCostumes())
            {
                foreach (CharacterVariantMapping variantMapping in costume.mapping.variants)
                {
                    if (variantMapping == null) continue;
                    AssetDatabase.ImportAsset(variantMapping.fbxAssetPath, ImportAssetOptions.ForceUpdate);
                    GameObject model = AssetDatabase.LoadAssetAtPath<GameObject>(variantMapping.fbxAssetPath);
                    if (model == null)
                    {
                        Debug.LogError("[CharacterPipeline] FBX model missing for prefab build: " + variantMapping.fbxAssetPath);
                        continue;
                    }
                    string prefabFolder = System.IO.Path.GetDirectoryName(variantMapping.prefabAssetPath).Replace('\\', '/');
                    EnsureFolder(prefabFolder);
                    GameObject instance = Object.Instantiate(model);
                    instance.name = costume.costumeId + "_" + variantMapping.variant;
                    int applied = CharacterMaterialMapping.ApplyToInstance(instance, variantMapping);
                    PrefabUtility.SaveAsPrefabAsset(instance, variantMapping.prefabAssetPath);
                    Object.DestroyImmediate(instance);
                    Debug.Log("[CharacterPipeline] Rebuilt prefab " + variantMapping.prefabAssetPath + " with " + applied + " mapped slots.");
                }
            }
            AssetDatabase.SaveAssets();
            AssetDatabase.Refresh();
        }

        private static void EnsureFolder(string folder)
        {
            if (string.IsNullOrEmpty(folder) || AssetDatabase.IsValidFolder(folder)) return;
            string parent = System.IO.Path.GetDirectoryName(folder).Replace('\\', '/');
            string name = System.IO.Path.GetFileName(folder);
            EnsureFolder(parent);
            AssetDatabase.CreateFolder(parent, name);
        }
    }
}
