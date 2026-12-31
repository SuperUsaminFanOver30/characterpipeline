using System;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace CharacterPipeline.EditorTools
{
    /// <summary>
    /// Enforces mesh import settings required by VRChat avatar upload validation:
    /// Read/Write Enabled and Legacy Blendshape Normals.
    /// </summary>
    public static class CharacterModelImportSettings
    {
        public static bool ApplyVRChatAvatarImportSettings(ModelImporter importer)
        {
            if (importer == null) return false;
            bool changed = false;
            if (!importer.isReadable)
            {
                importer.isReadable = true;
                changed = true;
            }
            if (SetLegacyBlendshapeNormals(importer)) changed = true;
            return changed;
        }

        public static bool EnforceForFbx(string fbxAssetPath, bool reimportIfChanged = true)
        {
            ModelImporter importer = AssetImporter.GetAtPath(fbxAssetPath) as ModelImporter;
            if (importer == null) return false;
            bool changed = ApplyVRChatAvatarImportSettings(importer);
            if (!changed) return false;
            EditorUtility.SetDirty(importer);
            if (reimportIfChanged) importer.SaveAndReimport();
            return true;
        }

        private static bool SetLegacyBlendshapeNormals(ModelImporter importer)
        {
            // Prefer the serialized field name shared with Unity's .fbx.meta ModelImporter payload.
            try
            {
                SerializedObject serialized = new SerializedObject(importer);
                serialized.Update();
                SerializedProperty legacy = serialized.FindProperty(
                    "legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes");
                if (legacy != null && legacy.propertyType == SerializedPropertyType.Boolean)
                {
                    if (legacy.boolValue) return false;
                    legacy.boolValue = true;
                    serialized.ApplyModifiedPropertiesWithoutUndo();
                    return true;
                }
            }
            catch
            {
                // Fall through to reflection below.
            }
            // Reflection fallback avoids a compile-time dependency if the property is exposed directly.
            try
            {
                PropertyInfo prop = typeof(ModelImporter).GetProperty(
                    "legacyComputeAllNormalsFromSmoothingGroupsWhenMeshHasBlendShapes",
                    BindingFlags.Public | BindingFlags.Instance);
                if (prop != null && prop.CanRead && prop.CanWrite && prop.PropertyType == typeof(bool))
                {
                    bool current = (bool)prop.GetValue(importer, null);
                    if (current) return false;
                    prop.SetValue(importer, true, null);
                    return true;
                }
            }
            catch
            {
                // Best effort for older Unity API surfaces.
            }
            return false;
        }
    }
}
