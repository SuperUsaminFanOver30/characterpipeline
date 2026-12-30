using System;
using UnityEngine;

namespace CharacterPipeline
{
    [Serializable]
    public class CharacterTextureBinding
    {
        public string property;
        public bool required;
        public string sourceBindingState;
        public string textureName;
    }

    [Serializable]
    public class CharacterSlotMapping
    {
        public string variant;
        public string renderer;
        public string sourceRenderer;
        public string sourceBundle;
        public int slotIndex;
        public string material;
        public string materialAssetPath;
        public string materialResourcePath;
        public string materialGuid;
        public string shader;
        public string sourceMaterialBundle;
        public long sourceMaterialPathId;
        public CharacterTextureBinding[] textureBindings;
    }

    [Serializable]
    public class CharacterVariantMapping
    {
        public string variant;
        public string modelResourcePath;
        public string fbxAssetPath;
        public string fbxGuid;
        public string prefabAssetPath;
        public string prefabGuid;
        public string materialFolder;
        public CharacterSlotMapping[] slots;
    }

    [Serializable]
    public class CharacterMaterialSlotMappingFile
    {
        public int schema_version;
        public string character;
        public string costume;
        public string single_source_of_truth;
        public string source_evidence;
        public string generated_at;
        public CharacterVariantMapping[] variants;
    }

    public static class CharacterMaterialSlotMap
    {
        public static CharacterMaterialSlotMappingFile LoadFromResources(string resourcePath)
        {
            if (string.IsNullOrEmpty(resourcePath))
            {
                return null;
            }
            TextAsset text = Resources.Load<TextAsset>(resourcePath);
            if (text == null)
            {
                return null;
            }
            return JsonUtility.FromJson<CharacterMaterialSlotMappingFile>(text.text);
        }

        public static CharacterVariantMapping FindVariant(CharacterMaterialSlotMappingFile mapping, string variant)
        {
            if (mapping == null || mapping.variants == null || string.IsNullOrEmpty(variant))
            {
                return null;
            }
            foreach (CharacterVariantMapping entry in mapping.variants)
            {
                if (entry != null && string.Equals(entry.variant, variant, StringComparison.OrdinalIgnoreCase))
                {
                    return entry;
                }
            }
            return null;
        }
    }
}
