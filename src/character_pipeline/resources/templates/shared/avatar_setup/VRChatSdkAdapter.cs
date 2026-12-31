using System;
using System.Collections.Generic;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace UnityAvatarSetup.Editor
{
    public sealed class AvatarSetupVRChatSdkInfo
    {
        public bool available = false;
        public Type descriptorType = null;
        public string configuredTypeName = "";
        public string assemblyName = "";
        public string packageName = "";
        public string packageVersion = "";
        public string status = AvatarSetupStatus.Unavailable;
        public string details = "";
    }

    public static class AvatarSetupVRChatSdkAdapter
    {
        public static AvatarSetupVRChatSdkInfo Detect(string configuredTypeName)
        {
            AvatarSetupVRChatSdkInfo info = new AvatarSetupVRChatSdkInfo();
            info.configuredTypeName = configuredTypeName ?? "";
            if (string.IsNullOrEmpty(configuredTypeName))
            {
                info.status = AvatarSetupStatus.Unavailable;
                info.details = "No VRChat descriptor type name configured.";
                return info;
            }
            Assembly[] assemblies = AppDomain.CurrentDomain.GetAssemblies();
            Type found = null;
            foreach (Assembly assembly in assemblies)
            {
                if (assembly == null) continue;
                try
                {
                    Type candidate = assembly.GetType(configuredTypeName, false, false);
                    if (candidate != null && typeof(Component).IsAssignableFrom(candidate) && !candidate.IsAbstract)
                    {
                        found = candidate;
                        break;
                    }
                }
                catch
                {
                    // Some dynamic/reflection-only assemblies can throw; ignore and keep scanning.
                }
            }
            if (found == null)
            {
                try
                {
                    Type fallback = Type.GetType(configuredTypeName, false, false);
                    if (fallback != null && typeof(Component).IsAssignableFrom(fallback) && !fallback.IsAbstract)
                        found = fallback;
                }
                catch
                {
                }
            }
            if (found == null)
            {
                info.available = false;
                info.status = AvatarSetupStatus.Unavailable;
                info.details = "No loaded Unity Component type matches '" + configuredTypeName + "'. The VRChat SDK is not installed/loaded in this project; no fake component was created.";
                return info;
            }
            info.available = true;
            info.descriptorType = found;
            info.status = "DETECTED";
            info.assemblyName = found.Assembly.GetName().Name;
            try
            {
                // Resolve PackageInfo through reflection so this optional metadata lookup
                // is not a hard compile-time dependency across Unity editor minor versions.
                Type packageInfoType = Type.GetType("UnityEditor.PackageManager.PackageInfo, UnityEditor", false, false);
                if (packageInfoType != null)
                {
                    MethodInfo findForAssembly = packageInfoType.GetMethod(
                        "FindForAssembly",
                        BindingFlags.Public | BindingFlags.Static,
                        null,
                        new[] { typeof(Assembly) },
                        null);
                    if (findForAssembly != null)
                    {
                        object package = findForAssembly.Invoke(null, new object[] { found.Assembly });
                        if (package != null)
                        {
                            PropertyInfo nameProp = packageInfoType.GetProperty("name", BindingFlags.Public | BindingFlags.Instance);
                            PropertyInfo versionProp = packageInfoType.GetProperty("version", BindingFlags.Public | BindingFlags.Instance);
                            if (nameProp != null)
                            {
                                object nameValue = nameProp.GetValue(package, null);
                                info.packageName = nameValue != null ? nameValue.ToString() : "";
                            }
                            if (versionProp != null)
                            {
                                object versionValue = versionProp.GetValue(package, null);
                                info.packageVersion = versionValue != null ? versionValue.ToString() : "";
                            }
                        }
                    }
                }
            }
            catch
            {
                // Package info is optional metadata; type detection above is authoritative for availability.
            }
            info.details = "Detected actual Unity Component type " + found.FullName + " in assembly " + info.assemblyName +
                           (string.IsNullOrEmpty(info.packageName) ? "" : " (package " + info.packageName + " " + info.packageVersion + ")") + ".";
            return info;
        }

        public static SerializedProperty FindViewPositionProperty(SerializedObject serializedObject, string configuredName, out string usedName)
        {
            usedName = "";
            if (serializedObject == null) return null;
            SerializedProperty direct = serializedObject.FindProperty(configuredName);
            if (direct != null && direct.propertyType == SerializedPropertyType.Vector3)
            {
                usedName = configuredName;
                return direct;
            }
            string compact = AvatarSetupConfig.CompactName(configuredName);
            SerializedProperty iterator = serializedObject.GetIterator();
            while (iterator.NextVisible(true))
            {
                if (iterator.propertyType != SerializedPropertyType.Vector3) continue;
                if (string.Equals(iterator.name, configuredName, StringComparison.OrdinalIgnoreCase) ||
                    AvatarSetupConfig.CompactName(iterator.name) == compact)
                {
                    usedName = iterator.name;
                    return iterator;
                }
            }
            return null;
        }

        public static List<string> SnapshotSerializedFields(SerializedObject serializedObject, string excludePropertyName)
        {
            List<string> snapshot = new List<string>();
            if (serializedObject == null) return snapshot;
            string excludeCompact = AvatarSetupConfig.CompactName(excludePropertyName);
            SerializedProperty property = serializedObject.GetIterator();
            bool enterChildren = true;
            while (property.NextVisible(enterChildren))
            {
                enterChildren = true;
                if (property.name == "m_Script") continue;
                if (property.name == excludePropertyName || AvatarSetupConfig.CompactName(property.name) == excludeCompact)
                {
                    // Skip this property and its nested visible children if any.
                    enterChildren = false;
                    continue;
                }
                string line;
                if (property.propertyType == SerializedPropertyType.Vector3)
                    line = property.propertyPath + "=" + property.vector3Value.x.ToString("R") + "," + property.vector3Value.y.ToString("R") + "," + property.vector3Value.z.ToString("R");
                else if (property.propertyType == SerializedPropertyType.Vector2)
                    line = property.propertyPath + "=" + property.vector2Value.x.ToString("R") + "," + property.vector2Value.y.ToString("R");
                else if (property.propertyType == SerializedPropertyType.Quaternion)
                    line = property.propertyPath + "=" + property.quaternionValue.x.ToString("R") + "," + property.quaternionValue.y.ToString("R") + "," + property.quaternionValue.z.ToString("R") + "," + property.quaternionValue.w.ToString("R");
                else if (property.propertyType == SerializedPropertyType.Color)
                    line = property.propertyPath + "=" + property.colorValue.ToString();
                else if (property.propertyType == SerializedPropertyType.Float)
                    line = property.propertyPath + "=" + property.floatValue.ToString("R");
                else if (property.propertyType == SerializedPropertyType.Integer)
                    line = property.propertyPath + "=" + property.intValue.ToString();
                else if (property.propertyType == SerializedPropertyType.Boolean)
                    line = property.propertyPath + "=" + property.boolValue.ToString();
                else if (property.propertyType == SerializedPropertyType.String)
                    line = property.propertyPath + "=" + property.stringValue;
                else if (property.propertyType == SerializedPropertyType.Enum)
                    line = property.propertyPath + "=" + property.enumValueIndex.ToString();
                else if (property.propertyType == SerializedPropertyType.ObjectReference)
                    line = property.propertyPath + "=" + (property.objectReferenceValue != null ? property.objectReferenceValue.name : "<null>");
                else if (property.isArray)
                    line = property.propertyPath + "=[array:" + property.arraySize + "]";
                else
                    line = property.propertyPath + "=" + property.propertyType.ToString();
                snapshot.Add(line);
            }
            return snapshot;
        }

        public static bool TryGetVector3Property(SerializedObject serializedObject, string configuredName, out Vector3 value, out string usedName)
        {
            value = Vector3.zero;
            SerializedProperty prop = FindViewPositionProperty(serializedObject, configuredName, out usedName);
            if (prop == null) return false;
            value = prop.vector3Value;
            return true;
        }
    }
}
