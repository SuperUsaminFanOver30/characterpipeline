using System;
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;

namespace CharacterPipeline.EditorTools
{
    public class CharacterModelMaterialPostprocessor : AssetPostprocessor
    {
        private void OnPreprocessModel()
        {
            if (string.IsNullOrEmpty(assetPath) || !assetPath.StartsWith("Assets/Characters/", StringComparison.Ordinal))
            {
                return;
            }
            string[] parts = assetPath.Split('/');
            if (parts.Length < 4) return;
            string costumeId = parts[2];
            string fileName = System.IO.Path.GetFileNameWithoutExtension(assetPath);
            string variant = fileName.EndsWith("_HQ", StringComparison.Ordinal) ? "HQ" :
                             fileName.EndsWith("_Base", StringComparison.Ordinal) ? "Base" : null;
            if (variant == null) return;
            ModelImporter importer = assetImporter as ModelImporter;
            if (importer == null) return;
            CharacterModelImportSettings.ApplyVRChatAvatarImportSettings(importer);
            CharacterMaterialSlotMappingFile mapping = CharacterMaterialMapping.LoadForCostume(costumeId);
            CharacterVariantMapping variantMapping = CharacterMaterialMapping.FindVariant(mapping, variant);
            if (variantMapping == null || variantMapping.slots == null)
            {
                Debug.LogWarning("[CharacterPipeline] No canonical material slot mapping for variant " + variant + " on " + assetPath);
                return;
            }
            importer.materialImportMode = ModelImporterMaterialImportMode.ImportViaMaterialDescription;
            HashSet<string> remapped = new HashSet<string>(StringComparer.Ordinal);
            foreach (CharacterSlotMapping slot in variantMapping.slots)
            {
                if (slot == null || string.IsNullOrEmpty(slot.material) || !remapped.Add(slot.material)) continue;
                Material material = CharacterMaterialMapping.LoadMaterial(slot);
                if (material == null)
                {
                    Debug.LogWarning("[CharacterPipeline] Canonical material asset missing for FBX remap: " + slot.material + " -> " + slot.materialAssetPath);
                    continue;
                }
                importer.AddRemap(new AssetImporter.SourceAssetIdentifier(typeof(Material), slot.material), material);
            }
        }
    }
}
