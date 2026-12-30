using System;
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;

namespace CharacterPipeline.EditorTools
{
    public static class CharacterMaterialMapping
    {
        public const string CharactersRoot = "Assets/Characters";

        public sealed class CostumeMapping
        {
            public string costumeId;
            public string mappingAssetPath;
            public CharacterMaterialSlotMappingFile mapping;
        }

        public static string MappingAssetPathFor(string costumeId)
        {
            return CharactersRoot + "/" + costumeId + "/Resources/" + costumeId + "/MaterialSlotMapping.json";
        }

        public static CharacterMaterialSlotMappingFile LoadForCostume(string costumeId)
        {
            string path = MappingAssetPathFor(costumeId);
            TextAsset text = AssetDatabase.LoadAssetAtPath<TextAsset>(path);
            if (text == null)
            {
                Debug.LogError("[CharacterPipeline] Missing canonical material slot mapping: " + path);
                return null;
            }
            CharacterMaterialSlotMappingFile mapping = JsonUtility.FromJson<CharacterMaterialSlotMappingFile>(text.text);
            if (mapping == null || mapping.variants == null || mapping.variants.Length == 0)
            {
                Debug.LogError("[CharacterPipeline] Invalid canonical material slot mapping: " + path);
                return null;
            }
            return mapping;
        }

        public static List<CostumeMapping> FindAllCostumes()
        {
            List<CostumeMapping> outList = new List<CostumeMapping>();
            string[] guids = AssetDatabase.FindAssets("MaterialSlotMapping t:TextAsset", new[] { CharactersRoot });
            HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (string guid in guids)
            {
                string path = AssetDatabase.GUIDToAssetPath(guid);
                if (string.IsNullOrEmpty(path) || !path.EndsWith("/MaterialSlotMapping.json", StringComparison.Ordinal)) continue;
                string[] parts = path.Split('/');
                if (parts.Length < 5 || parts[0] != "Assets" || parts[1] != "Characters") continue;
                string costumeId = parts[2];
                if (!seen.Add(costumeId)) continue;
                CharacterMaterialSlotMappingFile mapping = LoadForCostume(costumeId);
                if (mapping == null) continue;
                outList.Add(new CostumeMapping { costumeId = costumeId, mappingAssetPath = path, mapping = mapping });
            }
            outList.Sort((a, b) => string.CompareOrdinal(a.costumeId, b.costumeId));
            return outList;
        }

        public static CharacterVariantMapping FindVariant(CharacterMaterialSlotMappingFile mapping, string variant)
        {
            if (mapping == null || mapping.variants == null) return null;
            foreach (CharacterVariantMapping entry in mapping.variants)
            {
                if (entry != null && string.Equals(entry.variant, variant, StringComparison.OrdinalIgnoreCase)) return entry;
            }
            return null;
        }

        public static Material LoadMaterial(CharacterSlotMapping slot)
        {
            if (slot == null || string.IsNullOrEmpty(slot.materialAssetPath)) return null;
            return AssetDatabase.LoadAssetAtPath<Material>(slot.materialAssetPath);
        }

        public static int ApplyToInstance(GameObject root, CharacterVariantMapping variantMapping)
        {
            if (root == null || variantMapping == null || variantMapping.slots == null) return 0;
            int applied = 0;
            foreach (CharacterSlotMapping slot in variantMapping.slots)
            {
                if (slot == null || string.IsNullOrEmpty(slot.renderer) || slot.slotIndex < 0) continue;
                Renderer target = null;
                foreach (Renderer renderer in root.GetComponentsInChildren<Renderer>(true))
                {
                    if (renderer != null && renderer.name == slot.renderer) { target = renderer; break; }
                }
                if (target == null)
                {
                    Debug.LogWarning("[CharacterPipeline] Renderer not found for slot mapping: " + slot.renderer);
                    continue;
                }
                Material material = LoadMaterial(slot);
                if (material == null)
                {
                    Debug.LogWarning("[CharacterPipeline] Material asset missing for slot mapping: " + slot.materialAssetPath);
                    continue;
                }
                Material[] materials = target.sharedMaterials;
                if (materials == null || slot.slotIndex >= materials.Length)
                {
                    Debug.LogWarning("[CharacterPipeline] Slot index out of range: " + slot.renderer + "[" + slot.slotIndex + "]");
                    continue;
                }
                materials[slot.slotIndex] = material;
                target.sharedMaterials = materials;
                applied++;
            }
            return applied;
        }
    }
}
