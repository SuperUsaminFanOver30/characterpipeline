using System;
using System.Collections.Generic;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace CharacterPipeline.EditorTools
{
    /// <summary>
    /// Automatically adds the VRChat SDK pipeline manager component required on
    /// avatar prefabs when the VRChat SDK is present in the project.
    /// </summary>
    public static class CharacterVRChatPipelineManager
    {
        public static Type FindPipelineManagerType()
        {
            string[] preferredNames = new[]
            {
                "VRC.SDK3.Avatars.Components.VRCPipelineManager",
                "VRC.SDK3.Avatars.Components.PipelineManager",
                "VRC.SDKBase.VRCPipelineManager",
                "VRC.SDKBase.PipelineManager",
                "VRC.Core.VRCPipelineManager",
                "VRC.Core.PipelineManager",
            };
            Assembly[] assemblies = AppDomain.CurrentDomain.GetAssemblies();
            foreach (string fullName in preferredNames)
            {
                foreach (Assembly assembly in assemblies)
                {
                    try
                    {
                        Type t = assembly.GetType(fullName, false);
                        if (t != null && typeof(Component).IsAssignableFrom(t)) return t;
                    }
                    catch
                    {
                        // Ignore assemblies that cannot be inspected.
                    }
                }
            }
            foreach (Assembly assembly in assemblies)
            {
                Type[] types;
                try
                {
                    types = assembly.GetTypes();
                }
                catch (ReflectionTypeLoadException ex)
                {
                    types = ex.Types;
                }
                catch
                {
                    continue;
                }
                if (types == null) continue;
                foreach (Type t in types)
                {
                    if (t == null || !typeof(Component).IsAssignableFrom(t)) continue;
                    string ns = t.Namespace ?? "";
                    if (!ns.StartsWith("VRC", StringComparison.Ordinal) && ns.IndexOf("VRChat", StringComparison.OrdinalIgnoreCase) < 0)
                        continue;
                    if (string.Equals(t.Name, "PipelineManager", StringComparison.Ordinal) ||
                        string.Equals(t.Name, "VRCPipelineManager", StringComparison.Ordinal))
                    {
                        return t;
                    }
                }
            }
            return null;
        }

        public static bool EnsureOnPrefabRoot(string prefabPath, Type pipelineManagerType, out bool added, out string error)
        {
            added = false;
            error = "";
            if (string.IsNullOrEmpty(prefabPath))
            {
                error = "Prefab path is empty.";
                return false;
            }
            if (pipelineManagerType == null)
            {
                error = "VRChat PipelineManager component type was not found in loaded assemblies.";
                return false;
            }
            if (AssetDatabase.LoadAssetAtPath<GameObject>(prefabPath) == null)
            {
                error = "Prefab asset missing: " + prefabPath;
                return false;
            }
            GameObject root = PrefabUtility.LoadPrefabContents(prefabPath);
            try
            {
                if (root == null)
                {
                    error = "PrefabUtility.LoadPrefabContents returned null for: " + prefabPath;
                    return false;
                }
                Component existing = root.GetComponent(pipelineManagerType);
                if (existing != null) return true;
                Component created = root.AddComponent(pipelineManagerType);
                if (created == null)
                {
                    error = "Failed to add VRChat PipelineManager component to " + prefabPath;
                    return false;
                }
                EditorUtility.SetDirty(root);
                GameObject saved = PrefabUtility.SaveAsPrefabAsset(root, prefabPath);
                if (saved == null)
                {
                    error = "Failed to save prefab after adding VRChat PipelineManager: " + prefabPath;
                    return false;
                }
                AssetDatabase.SaveAssets();
                added = true;
                return true;
            }
            catch (Exception ex)
            {
                error = "VRChat PipelineManager exception: " + ex.Message;
                return false;
            }
            finally
            {
                if (root != null) PrefabUtility.UnloadPrefabContents(root);
            }
        }
    }
}
