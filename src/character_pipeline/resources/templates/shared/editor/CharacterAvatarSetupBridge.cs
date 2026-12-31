using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;
using UnityAvatarSetup.Editor;

namespace CharacterPipeline.EditorTools
{
    [Serializable]
    public class CharacterAvatarSetupEntry
    {
        public string costumeId;
        public string variant;
        public string fbxAssetPath;
        public string prefabAssetPath;
        public string configPath;
        public string humanoidStatus;
        public string vrchatStatus;
        public string humanoidReportPath;
        public string vrchatReportPath;
        public string pipelineManagerStatus;
        public string error;
    }

    [Serializable]
    public class CharacterAvatarSetupBridgeReport
    {
        public int schema_version = 1;
        public string operation = "shared_avatar_setup";
        public string status = "FAILED";
        public int total;
        public int humanoidPassed;
        public int vrchatPassed;
        public int vrchatUnavailable;
        public int pipelineManagersAdded;
        public int failed;
        public string rebuildStatus;
        public CharacterAvatarSetupEntry[] entries = new CharacterAvatarSetupEntry[0];
    }

    public static class CharacterAvatarSetupBridge
    {
        public const string ReportEnvVar = "CHARACTER_PIPELINE_AVATAR_SETUP_REPORT";

        [MenuItem("CharacterPipeline/Run Unity Avatar Setup For All Costumes")]
        public static void RunAllMenu()
        {
            CharacterAvatarSetupBridgeReport report = RunAll();
            Debug.Log("[CharacterPipeline] Unity Avatar Setup finished: status=" + report.status +
                      " humanoidPassed=" + report.humanoidPassed + "/" + report.total +
                      " vrchatPassed=" + report.vrchatPassed + " failed=" + report.failed);
        }

        public static void RunAllBatch()
        {
            CharacterAvatarSetupBridgeReport report = RunAll();
            string reportPath = Environment.GetEnvironmentVariable(ReportEnvVar);
            if (string.IsNullOrEmpty(reportPath))
            {
                reportPath = Path.Combine(Directory.GetCurrentDirectory(), "Pipeline", "avatar_setup", "avatar_setup_bridge_report.json");
            }
            string dir = Path.GetDirectoryName(reportPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(reportPath, JsonUtility.ToJson(report, true));
            if (report.status == "FAILED") EditorApplication.Exit(1);
        }

        public static CharacterAvatarSetupBridgeReport RunAll()
        {
            string projectRoot = Path.GetDirectoryName(Application.dataPath);
            List<CharacterAvatarSetupEntry> entries = new List<CharacterAvatarSetupEntry>();
            bool failed = false;
            bool unavailable = false;
            foreach (CharacterMaterialMapping.CostumeMapping costume in CharacterMaterialMapping.FindAllCostumes())
            {
                foreach (CharacterVariantMapping variant in costume.mapping.variants)
                {
                    if (variant == null) continue;
                    CharacterAvatarSetupEntry entry = new CharacterAvatarSetupEntry
                    {
                        costumeId = costume.costumeId,
                        variant = variant.variant ?? "",
                        fbxAssetPath = variant.fbxAssetPath ?? "",
                        prefabAssetPath = variant.prefabAssetPath ?? "",
                        configPath = "Assets/Characters/" + costume.costumeId + "/AvatarSetupConfig_" + (variant.variant ?? "") + ".json",
                        humanoidReportPath = "Pipeline/avatar_setup/reports/" + costume.costumeId + "_" + (variant.variant ?? "") + "_humanoid.json",
                        vrchatReportPath = "Pipeline/avatar_setup/reports/" + costume.costumeId + "_" + (variant.variant ?? "") + "_vrchat.json",
                    };
                    entries.Add(entry);
                }
            }
            foreach (CharacterAvatarSetupEntry entry in entries)
            {
                string configAbs = Path.Combine(projectRoot, entry.configPath.Replace('/', Path.DirectorySeparatorChar));
                if (!File.Exists(configAbs))
                {
                    entry.error = "Avatar setup config missing: " + entry.configPath;
                    failed = true;
                    continue;
                }
                try
                {
                    if (!string.IsNullOrEmpty(entry.fbxAssetPath))
                    {
                        CharacterModelImportSettings.EnforceForFbx(entry.fbxAssetPath, true);
                    }
                    AvatarSetupReport humanoid = AvatarSetupAutomation.RunHumanoid(configAbs, false, entry.humanoidReportPath);
                    entry.humanoidStatus = humanoid != null ? humanoid.overall_status : "";
                    if (humanoid == null || !(humanoid.overall_status == AvatarSetupStatus.Passed ||
                                             humanoid.overall_status == AvatarSetupStatus.AlreadyConfigured))
                    {
                        entry.error = "Humanoid stage did not pass (status=" + entry.humanoidStatus + ")";
                        failed = true;
                    }
                }
                catch (Exception ex)
                {
                    entry.error = "Humanoid stage exception: " + ex.Message;
                    failed = true;
                }
            }

            string rebuildStatus = "";
            if (!failed && entries.Count > 0)
            {
                try
                {
                    PrefabRebuildReport rebuild = CharacterPrefabBuilder.RunRebuildAll();
                    rebuildStatus = rebuild != null ? rebuild.status : "";
                    if (rebuild == null || rebuild.status != "PASSED")
                    {
                        failed = true;
                        foreach (CharacterAvatarSetupEntry entry in entries)
                        {
                            if (string.IsNullOrEmpty(entry.error))
                                entry.error = "Prefab rebuild failed (status=" + rebuildStatus + ")";
                        }
                    }
                }
                catch (Exception ex)
                {
                    rebuildStatus = "EXCEPTION";
                    failed = true;
                    foreach (CharacterAvatarSetupEntry entry in entries)
                    {
                        if (string.IsNullOrEmpty(entry.error))
                            entry.error = "Prefab rebuild exception: " + ex.Message;
                    }
                }
            }

            Type pipelineManagerType = CharacterVRChatPipelineManager.FindPipelineManagerType();
            if (!failed && entries.Count > 0)
            {
                foreach (CharacterAvatarSetupEntry entry in entries)
                {
                    string configAbs = Path.Combine(projectRoot, entry.configPath.Replace('/', Path.DirectorySeparatorChar));
                    try
                    {
                        AvatarSetupReport vrchat = AvatarSetupAutomation.RunVRChat(configAbs, false, entry.vrchatReportPath);
                        entry.vrchatStatus = vrchat != null ? vrchat.overall_status : "";
                        if (vrchat == null)
                        {
                            entry.error = "VRChat stage returned null report";
                            failed = true;
                        }
                        else if (vrchat.overall_status == AvatarSetupStatus.Unavailable)
                        {
                            unavailable = true;
                        }
                        else if (!(vrchat.overall_status == AvatarSetupStatus.Passed ||
                                   vrchat.overall_status == AvatarSetupStatus.AlreadyConfigured))
                        {
                            entry.error = "VRChat stage did not pass (status=" + entry.vrchatStatus + ")";
                            failed = true;
                        }
                        if (string.IsNullOrEmpty(entry.error))
                        {
                            if (pipelineManagerType == null)
                            {
                                entry.pipelineManagerStatus = "UNAVAILABLE";
                            }
                            else
                            {
                                bool added = false;
                                string pmError;
                                if (CharacterVRChatPipelineManager.EnsureOnPrefabRoot(
                                        entry.prefabAssetPath, pipelineManagerType, out added, out pmError))
                                {
                                    entry.pipelineManagerStatus = added ? "ADDED" : "PRESENT";
                                }
                                else
                                {
                                    entry.pipelineManagerStatus = "FAILED";
                                    entry.error = pmError;
                                    failed = true;
                                }
                            }
                        }
                    }
                    catch (Exception ex)
                    {
                        entry.error = "VRChat stage exception: " + ex.Message;
                        failed = true;
                    }
                }
            }

            int humanoidPassed = 0;
            int vrchatPassed = 0;
            int vrchatUnavailable = 0;
            int pipelineManagersAdded = 0;
            foreach (CharacterAvatarSetupEntry entry in entries)
            {
                if (entry.humanoidStatus == AvatarSetupStatus.Passed ||
                    entry.humanoidStatus == AvatarSetupStatus.AlreadyConfigured) humanoidPassed++;
                if (entry.vrchatStatus == AvatarSetupStatus.Passed ||
                    entry.vrchatStatus == AvatarSetupStatus.AlreadyConfigured) vrchatPassed++;
                if (entry.vrchatStatus == AvatarSetupStatus.Unavailable) vrchatUnavailable++;
                if (entry.pipelineManagerStatus == "ADDED") pipelineManagersAdded++;
            }
            string status = failed ? "FAILED" : (unavailable ? "PARTIAL" : "PASSED");
            if (entries.Count == 0)
            {
                status = "FAILED";
                failed = true;
            }
            return new CharacterAvatarSetupBridgeReport
            {
                status = status,
                total = entries.Count,
                humanoidPassed = humanoidPassed,
                vrchatPassed = vrchatPassed,
                vrchatUnavailable = vrchatUnavailable,
                pipelineManagersAdded = pipelineManagersAdded,
                failed = failed ? 1 : 0,
                rebuildStatus = rebuildStatus,
                entries = entries.ToArray(),
            };
        }
    }
}
