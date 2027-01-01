// Optional, standalone Poiyomi material/prefab converter for CGSS CharacterExports.
// Generated/maintained as a research companion tool (tools/character_pipeline/poiyomi).
// Does NOT reference pipeline-owned C# assemblies, Poiyomi C# types, or VRC SDK types
// at compile time. Refuses to write outside Assets/VRChatMaterials/ and Assets/VRChatAvatars/.
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace PoiyomiProfile.EditorTools
{
    [Serializable]
    public class PoiyomiFloatEntry
    {
        public string name;
        public float value;
    }

    [Serializable]
    public class PoiyomiColorEntry
    {
        public string name;
        public Color value;
    }

    [Serializable]
    public class PoiyomiPropertyNames
    {
        // Comma-separated candidate names, resolved in order via Material.HasProperty.
        public string main_tex = "_MainTex";
        public string base_color = "_Color";
        public string shadow_color = "_ShadowColor";
        public string rim_color = "_RimColor";
        public string emission_color = "_EmissionColor";
    }

    [Serializable]
    public class PoiyomiConversionJob
    {
        public int schema_version = 1;
        public string shared_id = "";
        public string variant = "HQ";
        public string fbx_path = "";
        public string material_output_dir = "";
        public string prefab_path = "";
        public string report_path = "";
        public string poiyomi_shader_name = "";
        public string poiyomi_shader_guid = "";
        public string cheek_mode = "bake_alpha";       // bake_alpha | keep_neutral
        public string mayu_mode = "keep_neutral";      // keep_neutral | poiyomi
        public bool enable_instancing = true;
        public bool strict_optional_properties = false;
        public int render_queue_main = -1;
        public int render_queue_cheek = 3000;
        public int render_queue_mayu = 2450;
        public PoiyomiPropertyNames property_names = new PoiyomiPropertyNames();
        public string[] enable_keywords_main = new string[0];
        public string[] disable_keywords_main = new string[0];
        public string[] enable_keywords_cheek = new string[0];
        public string[] disable_keywords_cheek = new string[0];
        public string[] enable_keywords_mayu = new string[0];
        public string[] disable_keywords_mayu = new string[0];
        public PoiyomiFloatEntry[] fixed_floats_main = new PoiyomiFloatEntry[0];
        public PoiyomiFloatEntry[] fixed_floats_cheek = new PoiyomiFloatEntry[0];
        public PoiyomiFloatEntry[] fixed_floats_mayu = new PoiyomiFloatEntry[0];
        public PoiyomiColorEntry[] fixed_colors_main = new PoiyomiColorEntry[0];
        public PoiyomiColorEntry[] fixed_colors_cheek = new PoiyomiColorEntry[0];
        public PoiyomiColorEntry[] fixed_colors_mayu = new PoiyomiColorEntry[0];
        public string preset_library_json = "";
    }

    [Serializable]
    public class PoiyomiSlotReport
    {
        public string renderer_path;
        public int slot_index;
        public string material_name;
        public string canonical_material_path;
        public string source_shader_name;
        public string action; // CONVERTED | FALLBACK_KEPT | BUILTIN_KEPT
        public string derived_material_path;
        public string derived_material_guid;
        public string notes;
    }

    [Serializable]
    public class PoiyomiConversionReport
    {
        public int schema_version = 1;
        public string operation = "poiyomi_material_conversion";
        public string status = "NOT_TESTED";
        public string shared_id;
        public string variant;
        public string unity_version;
        public string poiyomi_shader_name = "";
        public string poiyomi_shader_asset_path = "";
        public string poiyomi_shader_guid = "";
        public string fbx_path = "";
        public string prefab_path = "";
        public bool animator_found = false;
        public bool avatar_is_human = false;
        public string pipeline_manager_status = "NOT_CHECKED";
        public string graphics_device_type = "";
        public string graphics_device_name = "";
        public string poiyomi_shader_requested_name = "";
        public string poiyomi_shader_requested_guid = "";
        public int materials_seen = 0;
        public int materials_converted = 0;
        public int materials_kept = 0;
        public int slots_total = 0;
        public int slots_overridden = 0;
        public string[] warnings = new string[0];
        public string[] errors = new string[0];
        public string[] discovered_poiyomi_shaders = new string[0];
        public PoiyomiSlotReport[] slots = new PoiyomiSlotReport[0];
    }

    public static class PoiyomiMaterialConverter
    {
        private const string MaterialsPrefix = "Assets/VRChatMaterials/";
        private const string PrefabsPrefix = "Assets/VRChatAvatars/";
        private const string CanonicalExportsPrefix = "Assets/CharacterExports/";

        private const string CatMain = "MAIN";
        private const string CatCheek = "CHEEK";
        private const string CatMayu = "MAYU";
        private const string CatFallback = "FALLBACK";
        private const string CatBuiltin = "BUILTIN";

        public static void ConvertBatch()
        {
            // Batch conversion must not race async shader compilation: Poiyomi import can still be
            // compiling when the batch process starts, making Shader.isSupported report false.
            try { ShaderUtil.allowAsyncCompilation = false; }
            catch { }

            string jobPath = GetArg("-poiyomiJob") ?? Environment.GetEnvironmentVariable("POIYOMI_PROFILE_JOB") ?? "";
            PoiyomiConversionReport report = new PoiyomiConversionReport();
            report.unity_version = Application.unityVersion;
            List<string> warnings = new List<string>();
            List<string> errors = new List<string>();
            string resolvedJobPath = "";

            try
            {
                if (string.IsNullOrEmpty(jobPath))
                    throw new InvalidOperationException("Missing -poiyomiJob <path> argument (or POIYOMI_PROFILE_JOB env).");
                resolvedJobPath = Path.GetFullPath(jobPath);
                if (!File.Exists(resolvedJobPath))
                    throw new FileNotFoundException("Job JSON not found: " + resolvedJobPath);

                string json = File.ReadAllText(resolvedJobPath, Encoding.UTF8);
                PoiyomiConversionJob job = JsonUtility.FromJson<PoiyomiConversionJob>(json);
                if (job == null || job.schema_version != 1)
                    throw new InvalidOperationException("Job JSON schema_version must be 1.");
                if (job.property_names == null)
                    job.property_names = new PoiyomiPropertyNames();

                report.shared_id = job.shared_id;
                report.variant = job.variant;
                report.fbx_path = job.fbx_path;
                report.prefab_path = job.prefab_path;
                report.graphics_device_type = SystemInfo.graphicsDeviceType.ToString();
                report.graphics_device_name = SystemInfo.graphicsDeviceName;
                report.poiyomi_shader_requested_name = job.poiyomi_shader_name ?? "";
                report.poiyomi_shader_requested_guid = job.poiyomi_shader_guid ?? "";

                string projectRoot = Directory.GetParent(Application.dataPath).FullName;
                string reportPath = ResolveReportPath(projectRoot, job.report_path);
                ValidateJobPaths(job);
                if (!reportPath.StartsWith(Path.Combine(projectRoot, "Reports") + Path.DirectorySeparatorChar, StringComparison.Ordinal))
                    throw new InvalidOperationException("report_path must resolve inside the Unity project's Reports/ directory: " + reportPath);

                try
                {
                    RunConversion(job, projectRoot, report, warnings);
                }
                catch (Exception ex)
                {
                    errors.Add(ex.Message);
                    Debug.LogError("[PoiyomiProfile] Conversion error: " + ex);
                }

                report.warnings = warnings.ToArray();
                report.errors = errors.ToArray();
                report.status = errors.Count == 0 ? "PASSED" : "FAILED";
                foreach (string w in warnings) Debug.LogWarning("[PoiyomiProfile] " + w);
                WriteReport(reportPath, report);

                Debug.Log("[PoiyomiProfile] status=" + report.status + " report=" + reportPath +
                          " converted=" + report.materials_converted + " kept=" + report.materials_kept +
                          " slots=" + report.slots_total);
                if (Application.isBatchMode && errors.Count > 0)
                    EditorApplication.Exit(1);
            }
            catch (Exception ex)
            {
                errors.Add(ex.Message);
                report.warnings = warnings.ToArray();
                report.errors = errors.ToArray();
                report.status = "BLOCKED";
                string fallbackReport = !string.IsNullOrEmpty(resolvedJobPath)
                    ? Path.Combine(Directory.GetParent(resolvedJobPath).FullName, "poiyomi_convert_blocked_report.json")
                    : Path.Combine(Directory.GetParent(Application.dataPath).FullName, "Logs", "poiyomi_convert_blocked_report.json");
                string preferred = Path.Combine(Directory.GetParent(Application.dataPath).FullName, "Reports", "poiyomi_profile", "last_blocked_report.json");
                if (Directory.Exists(Path.Combine(Directory.GetParent(Application.dataPath).FullName, "Assets")))
                    WriteReport(preferred, report);
                else
                    WriteReport(fallbackReport, report);
                foreach (string w in warnings) Debug.LogWarning("[PoiyomiProfile] " + w);
                Debug.LogError("[PoiyomiProfile] BLOCKED before conversion: " + ex.Message);
                if (Application.isBatchMode)
                    EditorApplication.Exit(2);
            }
        }

        private static void RunConversion(PoiyomiConversionJob job, string projectRoot,
                                          PoiyomiConversionReport report, List<string> warnings)
        {
            PoiyomiPresetLibrary presetLibrary = null;
            if (!string.IsNullOrEmpty(job.preset_library_json))
            {
                presetLibrary = JsonUtility.FromJson<PoiyomiPresetLibrary>(job.preset_library_json);
                if (presetLibrary == null || presetLibrary.schema_version != 1 || presetLibrary.kind != "poiyomi_preset_library")
                    throw new InvalidOperationException("Job preset_library_json is not a schema_version=1 PoiyomiPresetLibrary.");
            }
            List<string> discoveredList = new List<string>();
            Shader poiyomiShader = ResolvePoiyomiShader(job, out discoveredList, warnings);
            report.discovered_poiyomi_shaders = discoveredList.ToArray();
            if (poiyomiShader == null)
            {
                string detail = warnings.Count > 0 ? warnings[warnings.Count - 1] : "No diagnostic detail was recorded.";
                throw new InvalidOperationException("Poiyomi shader could not be resolved or is not supported. " + detail);
            }
            string shaderAssetPath = AssetDatabase.GetAssetPath(poiyomiShader);
            report.poiyomi_shader_name = poiyomiShader.name;
            report.poiyomi_shader_asset_path = shaderAssetPath ?? "";
            report.poiyomi_shader_guid = string.IsNullOrEmpty(shaderAssetPath) ? "" : AssetDatabase.AssetPathToGUID(shaderAssetPath);

            GameObject fbxAsset = AssetDatabase.LoadAssetAtPath<GameObject>(job.fbx_path);
            if (fbxAsset == null)
                throw new InvalidOperationException("Exported FBX not found or not a GameObject: " + job.fbx_path);

            EnsureAssetFolder(job.material_output_dir);
            EnsureAssetFolder(Path.GetDirectoryName(job.prefab_path).Replace('\\', '/'));

            GameObject instance = PrefabUtility.InstantiatePrefab(fbxAsset) as GameObject;
            if (instance == null)
                instance = UnityEngine.Object.Instantiate(fbxAsset);

            try
            {
                Animator animator = instance.GetComponent<Animator>();
                report.animator_found = animator != null;
                report.avatar_is_human = animator != null && animator.avatar != null && animator.avatar.isHuman && animator.avatar.isValid;
                if (!report.animator_found)
                    throw new InvalidOperationException("Instantiated model root has no Animator: " + job.fbx_path);
                if (!report.avatar_is_human)
                    throw new InvalidOperationException("Root Animator has no valid Humanoid Avatar yet. Run the Humanoid Avatar Setup step BEFORE Poiyomi conversion so the FBX is reimported as Humanoid.");

                Renderer[] renderers = instance.GetComponentsInChildren<Renderer>(true);
                Array.Sort(renderers, (a, b) => string.CompareOrdinal(
                    GetRelativePath(instance.transform, a.transform),
                    GetRelativePath(instance.transform, b.transform)));

                Dictionary<string, Material> convertedByPath = new Dictionary<string, Material>(StringComparer.Ordinal);
                HashSet<string> seenCanonicalPaths = new HashSet<string>(StringComparer.Ordinal);
                List<PoiyomiSlotReport> slotReports = new List<PoiyomiSlotReport>();

                foreach (Renderer renderer in renderers)
                {
                    Material[] mats = renderer.sharedMaterials;
                    if (mats == null) continue;
                    Material[] next = (Material[])mats.Clone();
                    for (int i = 0; i < mats.Length; i++)
                    {
                        Material src = mats[i];
                        report.slots_total++;
                        PoiyomiSlotReport sr = new PoiyomiSlotReport();
                        sr.renderer_path = GetRelativePath(instance.transform, renderer.transform);
                        sr.slot_index = i;
                        sr.material_name = src != null ? src.name : "<null>";
                        sr.canonical_material_path = src != null ? AssetDatabase.GetAssetPath(src) : "";
                        sr.source_shader_name = (src != null && src.shader != null) ? src.shader.name : "<null>";
                        sr.action = "FALLBACK_KEPT";
                        sr.derived_material_path = "";
                        sr.derived_material_guid = "";
                        sr.notes = "";

                        if (src == null)
                        {
                            sr.notes = "null material slot preserved";
                        }
                        else
                        {
                            string cat = ClassifyShader(sr.source_shader_name);
                            string action;
                            string notes = "";
                            if (cat == CatBuiltin)
                            {
                                action = "BUILTIN_KEPT";
                            }
                            else if (cat == CatMain ||
                                     (cat == CatCheek && job.cheek_mode != "keep_neutral") ||
                                     (cat == CatMayu && job.mayu_mode == "poiyomi"))
                            {
                                action = "CONVERTED";
                            }
                            else
                            {
                                action = "FALLBACK_KEPT";
                                if (cat == CatFallback && sr.source_shader_name.IndexOf("Cygames", StringComparison.OrdinalIgnoreCase) < 0)
                                    notes = "Unknown/non-Cygames canonical shader kept without conversion.";
                            }

                            string canonicalPath = AssetDatabase.GetAssetPath(src);
                            seenCanonicalPaths.Add(canonicalPath);
                            string safeMatName = SanitizeFileName(src.name);
                            string derivedPath = job.material_output_dir + "/" + safeMatName + ".mat";

                            // Never convert a cheek to opaque if its separate alpha mask is missing.
                            if (action == "CONVERTED" && cat == CatCheek &&
                                (!src.HasProperty("_MainTexAlpha") || !(src.GetTexture("_MainTexAlpha") is Texture2D)))
                            {
                                action = "FALLBACK_KEPT";
                                notes = "_MainTexAlpha is unset or not a Texture2D; cheek kept on canonical material.";
                                warnings.Add(src.name + ": " + notes);
                            }

                            if (action == "CONVERTED")
                            {
                                Material cached;
                                if (!convertedByPath.TryGetValue(canonicalPath, out cached))
                                {
                                    Material existing = AssetDatabase.LoadAssetAtPath<Material>(derivedPath);
                                    bool isNew = existing == null;
                                    Material target = isNew ? new Material(poiyomiShader) : existing;
                                    target.name = src.name + "_Poiyomi";
                                    target.shader = poiyomiShader;
                                    target.shaderKeywords = new string[0];
                                    ClearShaderTextures(target);
                                    target.enableInstancing = job.enable_instancing;
                                    ApplyMaterialConversion(cat, src, target, job, warnings, presetLibrary);
                                    EditorUtility.SetDirty(target);
                                    if (isNew)
                                        AssetDatabase.CreateAsset(target, derivedPath);
                                    cached = target;
                                    convertedByPath[canonicalPath] = cached;
                                }
                                next[i] = cached;
                                report.slots_overridden++;
                                sr.action = "CONVERTED";
                                sr.derived_material_path = derivedPath;
                                sr.derived_material_guid = AssetDatabase.AssetPathToGUID(derivedPath);
                            }
                            else
                            {
                                sr.action = action;
                                sr.derived_material_path = canonicalPath;
                                sr.derived_material_guid = AssetDatabase.AssetPathToGUID(canonicalPath);
                            }
                            sr.notes = notes;
                        }
                        slotReports.Add(sr);
                    }
                    renderer.sharedMaterials = next;
                }

                report.materials_seen = seenCanonicalPaths.Count;
                report.materials_converted = convertedByPath.Count;
                report.materials_kept = report.materials_seen - report.materials_converted;
                report.slots = slotReports.ToArray();
                GameObject saved = PrefabUtility.SaveAsPrefabAsset(instance, job.prefab_path);
                if (saved == null)
                    throw new InvalidOperationException("PrefabUtility.SaveAsPrefabAsset returned null for " + job.prefab_path);

                AssetDatabase.SaveAssets();
                EnsurePipelineManager(job.prefab_path, report);
            }
            finally
            {
                if (instance != null)
                    UnityEngine.Object.DestroyImmediate(instance);
            }
        }

        private static void ApplyMaterialConversion(string category, Material src, Material dst,
                                                     PoiyomiConversionJob job, List<string> warnings,
                                                     PoiyomiPresetLibrary presetLibrary)
        {
            PoiyomiPropertyNames pn = job.property_names;
            string context = src.name;

            string mainDstProp = FirstProperty(dst, pn.main_tex);
            if (string.IsNullOrEmpty(mainDstProp))
                throw new InvalidOperationException("Target Poiyomi shader lacks a main texture property from candidates: " + pn.main_tex + " (material " + context + ")");
            Texture mainTex = src.HasProperty("_MainTex") ? src.GetTexture("_MainTex") : null;
            if (mainTex == null && category != CatCheek)
                throw new InvalidOperationException("Main-toon material has no bound _MainTex texture: " + context);

            if (category == CatCheek)
            {
                Texture2D baked = BakeCheekAlphaTexture(src, job, warnings);
                if (baked != null)
                    dst.SetTexture(mainDstProp, baked);
                else if (mainTex != null)
                    dst.SetTexture(mainDstProp, mainTex);
                CopyMainTexST(src, dst, mainDstProp, warnings, context);
                ApplyFloats(dst, job.fixed_floats_cheek, warnings, context);
                ApplyColors(dst, job.fixed_colors_cheek, warnings, context);
                ApplyKeywords(dst, job.enable_keywords_cheek, job.disable_keywords_cheek);
                if (job.render_queue_cheek > 0) dst.renderQueue = job.render_queue_cheek;
                if (presetLibrary != null)
                    PoiyomiPresetRuntime.ApplyMatchingPresets(presetLibrary, job.shared_id, job.variant, context, "cheek", dst, warnings);
                return;
            }

            if (category == CatMayu)
            {
                if (mainTex != null) dst.SetTexture(mainDstProp, mainTex);
                CopyMainTexST(src, dst, mainDstProp, warnings, context);
                ApplyFloats(dst, job.fixed_floats_mayu, warnings, context);
                ApplyColors(dst, job.fixed_colors_mayu, warnings, context);
                ApplyKeywords(dst, job.enable_keywords_mayu, job.disable_keywords_mayu);
                if (job.render_queue_mayu > 0) dst.renderQueue = job.render_queue_mayu;
                if (presetLibrary != null)
                    PoiyomiPresetRuntime.ApplyMatchingPresets(presetLibrary, job.shared_id, job.variant, context, "mayu", dst, warnings);
                return;
            }

            // CatMain
            dst.SetTexture(mainDstProp, mainTex);
            CopyMainTexST(src, dst, mainDstProp, warnings, context);

            Color baseColor = Color.white;
            if (src.HasProperty("_Color")) baseColor = src.GetColor("_Color");
            if (src.HasProperty("_CharaColor")) baseColor = baseColor * src.GetColor("_CharaColor");
            SetColorIfPresent(dst, pn.base_color, baseColor, true, context, warnings);

            if (src.HasProperty("_ShadowColor"))
                SetColorIfPresent(dst, pn.shadow_color, src.GetColor("_ShadowColor"), job.strict_optional_properties, context, warnings);

            if (src.HasProperty("_RimColor") && (!src.HasProperty("_RimRate") || src.GetFloat("_RimRate") > 0f))
                SetColorIfPresent(dst, pn.rim_color, src.GetColor("_RimColor"), job.strict_optional_properties, context, warnings);

            // Only copy emission when source explicitly has non-zero emission color.
            if (src.HasProperty("_EmissionColor"))
            {
                Color ec = src.GetColor("_EmissionColor");
                if (ec.r > 0f || ec.g > 0f || ec.b > 0f)
                    SetColorIfPresent(dst, pn.emission_color, ec, job.strict_optional_properties, context, warnings);
            }

            // Intentionally NOT auto-bound in v1: _SpecTex / _ControlMap (packed/inferred semantics),
            // and outline width (source _outlineParam uses screen-NDC math with different units).
            // Verified Poiyomi float/color/keyword values belong in fixed_floats_*, fixed_colors_*, *_keywords.

            ApplyFloats(dst, job.fixed_floats_main, warnings, context);
            ApplyColors(dst, job.fixed_colors_main, warnings, context);
            ApplyKeywords(dst, job.enable_keywords_main, job.disable_keywords_main);
            if (job.render_queue_main > 0) dst.renderQueue = job.render_queue_main;
            if (presetLibrary != null)
                PoiyomiPresetRuntime.ApplyMatchingPresets(presetLibrary, job.shared_id, job.variant, context, "main", dst, warnings);
        }

        private static void ClearShaderTextures(Material mat)
        {
            if (mat == null || mat.shader == null) return;
            Shader s = mat.shader;
            int count = ShaderUtil.GetPropertyCount(s);
            for (int i = 0; i < count; i++)
            {
                if (ShaderUtil.GetPropertyType(s, i) != ShaderUtil.ShaderPropertyType.TexEnv) continue;
                string prop = ShaderUtil.GetPropertyName(s, i);
                if (mat.HasProperty(prop)) mat.SetTexture(prop, null);
            }
        }

        private static Texture2D BakeCheekAlphaTexture(Material src,
                                                       PoiyomiConversionJob job, List<string> warnings)
        {
            if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
                throw new InvalidOperationException("Graphics device is Null (-nographics?). Alpha baking needs a graphics device; re-run without -nographics or use cheek_mode='keep_neutral'.");

            Texture2D mainTex = src.GetTexture("_MainTex") as Texture2D;
            Texture2D alphaTex = src.HasProperty("_MainTexAlpha") ? src.GetTexture("_MainTexAlpha") as Texture2D : null;
            if (mainTex == null)
                throw new InvalidOperationException("Cheek material lacks Texture2D _MainTex for alpha bake: " + src.name);
            if (alphaTex == null)
                throw new InvalidOperationException("Cheek alpha bake called without a valid _MainTexAlpha (precheck failed): " + src.name);

            Vector2 aScale = src.GetTextureScale("_MainTexAlpha");
            Vector2 aOffset = src.GetTextureOffset("_MainTexAlpha");
            if (Math.Abs(aScale.x - 1f) > 1e-4f || Math.Abs(aScale.y - 1f) > 1e-4f ||
                Math.Abs(aOffset.x) > 1e-4f || Math.Abs(aOffset.y) > 1e-4f)
            {
                warnings.Add(src.name + ": _MainTexAlpha has non-identity scale/offset; bake samples UV 0..1 directly.");
            }

            float alphaTint = src.HasProperty("_CharaColor") ? src.GetColor("_CharaColor").a : 1f;
            int w = mainTex.width;
            int h = mainTex.height;
            Color32[] cPixels = ReadTextureViaBlit(mainTex, w, h);
            Color32[] aPixels = ReadTextureViaBlit(alphaTex, w, h);
            Color32[] outPixels = new Color32[w * h];
            for (int i = 0; i < outPixels.Length; i++)
            {
                float a = Mathf.Clamp01((aPixels[i].r / 255f) * alphaTint);
                outPixels[i] = new Color32(cPixels[i].r, cPixels[i].g, cPixels[i].b, (byte)Mathf.RoundToInt(a * 255f));
            }

            string fileName = SanitizeFileName(src.name) + "_CheekRGBA.png";
            string assetPath = job.material_output_dir + "/" + fileName;
            string projectRoot = Directory.GetParent(Application.dataPath).FullName;
            string fullPath = Path.GetFullPath(Path.Combine(projectRoot, assetPath));
            string allowedRoot = Path.GetFullPath(Path.Combine(projectRoot, MaterialsPrefix)) ;
            if (!fullPath.StartsWith(allowedRoot, StringComparison.Ordinal))
                throw new InvalidOperationException("Baked texture path escaped allowed output root: " + assetPath);

            Texture2D outTex = new Texture2D(w, h, TextureFormat.RGBA32, false);
            byte[] png;
            try
            {
                outTex.SetPixels32(outPixels);
                outTex.Apply();
                png = outTex.EncodeToPNG();
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(outTex);
            }

            Directory.CreateDirectory(Path.GetDirectoryName(fullPath));
            File.WriteAllBytes(fullPath, png);
            AssetDatabase.ImportAsset(assetPath, ImportAssetOptions.ForceUpdate);
            TextureImporter importer = AssetImporter.GetAtPath(assetPath) as TextureImporter;
            if (importer != null)
            {
                importer.alphaIsTransparency = true;
                importer.wrapMode = mainTex.wrapMode;
                importer.SaveAndReimport();
            }
            Texture2D loaded = AssetDatabase.LoadAssetAtPath<Texture2D>(assetPath);
            if (loaded == null)
                throw new InvalidOperationException("Failed to load baked cheek texture after import: " + assetPath);
            return loaded;
        }

        private static Color32[] ReadTextureViaBlit(Texture src, int w, int h)
        {
            RenderTexture prev = RenderTexture.active;
            RenderTexture rt = new RenderTexture(w, h, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.Default);
            Texture2D tmp = new Texture2D(w, h, TextureFormat.RGBA32, false);
            try
            {
                rt.Create();
                RenderTexture.active = rt;
                Graphics.Blit(src, rt);
                tmp.ReadPixels(new Rect(0, 0, w, h), 0, 0);
                tmp.Apply();
                return tmp.GetPixels32();
            }
            finally
            {
                RenderTexture.active = prev;
                rt.Release();
                UnityEngine.Object.DestroyImmediate(rt);
                UnityEngine.Object.DestroyImmediate(tmp);
            }
        }

        private static void CopyMainTexST(Material src, Material dst, string mainProp, List<string> warnings, string context)
        {
            if (!src.HasProperty("_MainTex")) return;
            try
            {
                dst.SetTextureScale(mainProp, src.GetTextureScale("_MainTex"));
                dst.SetTextureOffset(mainProp, src.GetTextureOffset("_MainTex"));
            }
            catch (Exception ex)
            {
                warnings.Add(context + ": failed to copy _MainTex ST: " + ex.Message);
            }
        }

        private static void ApplyFloats(Material dst, PoiyomiFloatEntry[] entries, List<string> warnings, string context)
        {
            if (entries == null) return;
            foreach (PoiyomiFloatEntry e in entries)
            {
                if (e == null || string.IsNullOrEmpty(e.name)) continue;
                if (!dst.HasProperty(e.name))
                {
                    warnings.Add(context + ": fixed float property missing on target shader: " + e.name);
                    continue;
                }
                dst.SetFloat(e.name, e.value);
            }
        }

        private static void ApplyColors(Material dst, PoiyomiColorEntry[] entries, List<string> warnings, string context)
        {
            if (entries == null) return;
            foreach (PoiyomiColorEntry e in entries)
            {
                if (e == null || string.IsNullOrEmpty(e.name)) continue;
                if (!dst.HasProperty(e.name))
                {
                    warnings.Add(context + ": fixed color property missing on target shader: " + e.name);
                    continue;
                }
                dst.SetColor(e.name, e.value);
            }
        }

        private static void ApplyKeywords(Material dst, string[] enable, string[] disable)
        {
            if (disable != null)
                foreach (string k in disable)
                    if (!string.IsNullOrEmpty(k)) dst.DisableKeyword(k.Trim());
            if (enable != null)
                foreach (string k in enable)
                    if (!string.IsNullOrEmpty(k)) dst.EnableKeyword(k.Trim());
        }

        private static void SetColorIfPresent(Material dst, string candidates, Color value, bool throwIfMissing,
                                              string context, List<string> warnings)
        {
            string prop = FirstProperty(dst, candidates);
            if (string.IsNullOrEmpty(prop))
            {
                if (throwIfMissing)
                    throw new InvalidOperationException(context + ": required color property candidates not found on Poiyomi shader: " + candidates);
                return; // Optional property absent on this Poiyomi version; leave at shader default.
            }
            dst.SetColor(prop, value);
        }

        private static string FirstProperty(Material mat, string csvCandidates)
        {
            if (string.IsNullOrEmpty(csvCandidates)) return "";
            string[] parts = csvCandidates.Split(',');
            foreach (string raw in parts)
            {
                string p = raw.Trim();
                if (p.Length > 0 && mat.HasProperty(p)) return p;
            }
            return "";
        }

        private static string ClassifyShader(string shaderName)
        {
            if (string.IsNullOrEmpty(shaderName)) return CatFallback;
            string s = shaderName;
            const string prefix = "Cygames/3DLive/Chara/";
            string leaf = s.StartsWith(prefix, StringComparison.Ordinal) ? s.Substring(prefix.Length) : s;
            if (s.StartsWith(prefix, StringComparison.Ordinal))
            {
                if (leaf == "CharaDefault" || leaf == "CharaDefaultNoOutLine" || leaf == "CharaDefaultRich")
                    return CatMain;
                if (leaf == "Transparent2Tex") return CatCheek;
                if (leaf == "CharaMayu" || leaf == "CharaMayuRich") return CatMayu;
                return CatFallback; // CharaTex* and other Cygames templates stay on canonical fallback in v1.
            }
            if (s == "Standard" || s.StartsWith("Standard ", StringComparison.Ordinal))
                return CatBuiltin;
            return CatFallback;
        }

        private sealed class PoiyomiShaderCandidate
        {
            public string name = "";
            public string path = "";
            public string guid = "";
            public Shader shader;
            public bool isSupported;
            public string Display()
            {
                return name + " | " + path + " | " + guid + " | supported=" + isSupported;
            }
        }

        private static bool SafeIsSupported(Shader shader)
        {
            if (shader == null) return false;
            try { return shader.isSupported; }
            catch { return false; }
        }

        private static string ShaderLeafName(string shaderName)
        {
            if (string.IsNullOrEmpty(shaderName)) return "";
            int idx = shaderName.LastIndexOf('/');
            return idx >= 0 ? shaderName.Substring(idx + 1) : shaderName;
        }

        private static List<PoiyomiShaderCandidate> DiscoverPoiyomiShaders()
        {
            List<PoiyomiShaderCandidate> result = new List<PoiyomiShaderCandidate>();
            HashSet<string> paths = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            // AssetDatabase.FindAssets with explicit search roots includes VPM/UPM packages under Packages/.
            // GetAllAssetPaths covers immutable Library/PackageCache entries as a fallback.
            try
            {
                foreach (string folder in new[] { "Assets", "Packages" })
                {
                    try
                    {
                        if (!AssetDatabase.IsValidFolder(folder)) continue;
                        foreach (string guid in AssetDatabase.FindAssets("t:Shader", new[] { folder }))
                        {
                            string path = AssetDatabase.GUIDToAssetPath(guid);
                            if (!string.IsNullOrEmpty(path) && path.EndsWith(".shader", StringComparison.OrdinalIgnoreCase))
                                paths.Add(path);
                        }
                    }
                    catch { }
                }
            }
            catch { }
            try
            {
                foreach (string p in AssetDatabase.GetAllAssetPaths())
                {
                    if (!string.IsNullOrEmpty(p) && p.EndsWith(".shader", StringComparison.OrdinalIgnoreCase))
                        paths.Add(p);
                }
            }
            catch { }

            List<string> sortedPaths = new List<string>(paths);
            sortedPaths.Sort(StringComparer.Ordinal);
            foreach (string path in sortedPaths)
            {
                Shader sh = AssetDatabase.LoadAssetAtPath<Shader>(path);
                if (sh == null) continue;
                string shaderName = sh.name ?? "";
                bool isPoiyomi = shaderName.IndexOf("poiyomi", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                 path.IndexOf("poiyomi", StringComparison.OrdinalIgnoreCase) >= 0;
                if (!isPoiyomi) continue;
                PoiyomiShaderCandidate c = new PoiyomiShaderCandidate();
                c.name = shaderName;
                c.path = path;
                c.guid = AssetDatabase.AssetPathToGUID(path);
                c.shader = sh;
                c.isSupported = SafeIsSupported(sh);
                result.Add(c);
            }
            result.Sort((a, b) => string.CompareOrdinal(a.path, b.path));
            return result;
        }

        private static string DescribeShaderMessages(Shader shader)
        {
            try
            {
                ShaderMessage[] messages = ShaderUtil.GetShaderMessages(shader);
                if (messages == null || messages.Length == 0) return " No shader compiler messages were reported.";
                StringBuilder sb = new StringBuilder(" Shader compiler messages:");
                int limit = Math.Min(messages.Length, 8);
                for (int i = 0; i < limit; i++)
                {
                    ShaderMessage m = messages[i];
                    sb.Append(" [").Append(m.severity).Append(" ").Append(m.platform).Append("] ").Append(m.message);
                }
                if (messages.Length > limit) sb.Append(" ... (").Append(messages.Length - limit).Append(" more)");
                return sb.ToString();
            }
            catch (Exception ex)
            {
                return " (Unable to read shader compiler messages: " + ex.Message + ")";
            }
        }

        private static Shader ResolvePoiyomiShader(PoiyomiConversionJob job, out List<string> discoveredOut, List<string> warnings)
        {
            List<PoiyomiShaderCandidate> candidates = DiscoverPoiyomiShaders();
            List<string> discovered = new List<string>();
            foreach (PoiyomiShaderCandidate c in candidates) discovered.Add(c.Display());
            discoveredOut = discovered;
            foreach (string line in discovered)
                warnings.Add("Discovered Poiyomi-related shader: " + line);

            string requestedName = (job.poiyomi_shader_name ?? "").Trim();
            string requestedGuid = (job.poiyomi_shader_guid ?? "").Trim();
            PoiyomiShaderCandidate chosen = null;

            // 1. Explicit GUID is the most reliable lookup (works for VPM packages too) and doubles as version pin.
            if (!string.IsNullOrEmpty(requestedGuid))
            {
                string guidPath = AssetDatabase.GUIDToAssetPath(requestedGuid);
                Shader guidShader = !string.IsNullOrEmpty(guidPath) ? AssetDatabase.LoadAssetAtPath<Shader>(guidPath) : null;
                if (guidShader == null)
                {
                    warnings.Add("Pinned poiyomi_shader_guid not found as a Shader asset: " + requestedGuid + " (path='" + (guidPath ?? "") + "').");
                    return null;
                }
                foreach (PoiyomiShaderCandidate c in candidates)
                    if (string.Equals(c.guid, requestedGuid, StringComparison.OrdinalIgnoreCase)) { chosen = c; break; }
                if (chosen == null)
                {
                    chosen = new PoiyomiShaderCandidate
                    {
                        name = guidShader.name ?? "",
                        path = guidPath,
                        guid = requestedGuid,
                        shader = guidShader,
                        isSupported = SafeIsSupported(guidShader),
                    };
                }
                if (!string.IsNullOrEmpty(requestedName) &&
                    !string.Equals(chosen.name, requestedName, StringComparison.Ordinal) &&
                    !string.Equals(chosen.path, requestedName, StringComparison.OrdinalIgnoreCase) &&
                    !string.Equals(ShaderLeafName(chosen.name), ShaderLeafName(requestedName), StringComparison.OrdinalIgnoreCase))
                {
                    warnings.Add("Poiyomi shader GUID/name mismatch: GUID " + requestedGuid + " resolved to '" + chosen.name + "' (" + chosen.path + "), but job requested name '" + requestedName + "'.");
                    return null;
                }
            }
            else if (!string.IsNullOrEmpty(requestedName))
            {
                // 2. Exact shader name, asset path, or unique leaf-name match (e.g. "Poiyomi Toon" for ".poiyomi/Poiyomi Toon").
                List<PoiyomiShaderCandidate> exact = new List<PoiyomiShaderCandidate>();
                foreach (PoiyomiShaderCandidate c in candidates)
                {
                    if (string.Equals(c.name, requestedName, StringComparison.Ordinal) ||
                        string.Equals(c.path, requestedName, StringComparison.OrdinalIgnoreCase) ||
                        string.Equals(c.guid, requestedName, StringComparison.OrdinalIgnoreCase))
                        exact.Add(c);
                }
                if (exact.Count == 1) chosen = exact[0];
                else if (exact.Count > 1)
                {
                    warnings.Add("Requested poiyomi_shader_name matches multiple shader assets: " + requestedName + ". Pin poiyomi_shader_guid.");
                    return null;
                }
                if (chosen == null)
                {
                    Shader direct = Shader.Find(requestedName);
                    if (direct != null)
                    {
                        string directPath = AssetDatabase.GetAssetPath(direct);
                        chosen = new PoiyomiShaderCandidate
                        {
                            name = direct.name ?? "",
                            path = directPath ?? "",
                            guid = string.IsNullOrEmpty(directPath) ? "" : AssetDatabase.AssetPathToGUID(directPath),
                            shader = direct,
                            isSupported = SafeIsSupported(direct),
                        };
                    }
                }
                if (chosen == null)
                {
                    string reqLeaf = ShaderLeafName(requestedName);
                    List<PoiyomiShaderCandidate> leafMatches = new List<PoiyomiShaderCandidate>();
                    foreach (PoiyomiShaderCandidate c in candidates)
                        if (string.Equals(ShaderLeafName(c.name), reqLeaf, StringComparison.OrdinalIgnoreCase)) leafMatches.Add(c);
                    if (leafMatches.Count == 1) chosen = leafMatches[0];
                    else if (leafMatches.Count > 1)
                    {
                        warnings.Add("Requested poiyomi_shader_name leaf '" + reqLeaf + "' is ambiguous across " + leafMatches.Count + " shaders. Pin poiyomi_shader_guid.");
                        return null;
                    }
                }
                if (chosen == null)
                {
                    warnings.Add("Requested poiyomi_shader_name not found: '" + requestedName + "'. Discovered Poiyomi shader candidates: " +
                                 (discovered.Count == 0 ? "<none>" : string.Join(" ; ", discovered.ToArray())) +
                                 ". Pass the exact ShaderLab name or (preferred) the .shader.meta GUID.");
                    return null;
                }
            }
            else
            {
                // 3. Auto-discovery.
                if (candidates.Count == 1)
                {
                    chosen = candidates[0];
                }
                else
                {
                    List<PoiyomiShaderCandidate> toonNamed = new List<PoiyomiShaderCandidate>();
                    foreach (PoiyomiShaderCandidate c in candidates)
                        if (string.Equals(ShaderLeafName(c.name), "Poiyomi Toon", StringComparison.OrdinalIgnoreCase)) toonNamed.Add(c);
                    if (toonNamed.Count == 1)
                    {
                        chosen = toonNamed[0];
                    }
                    else
                    {
                        warnings.Add("Auto-discovery found " + candidates.Count + " Poiyomi-related shader candidates" +
                                     (toonNamed.Count > 1 ? " (" + toonNamed.Count + " named leaf 'Poiyomi Toon')" : "") +
                                     "; set poiyomi_shader_name and/or poiyomi_shader_guid explicitly. Discovered Poiyomi shader candidates: " +
                                     (discovered.Count == 0 ? "<none>" : string.Join(" ; ", discovered.ToArray())));
                        return null;
                    }
                }
            }

            if (chosen.shader == null || !chosen.isSupported)
            {
                chosen.isSupported = SafeIsSupported(chosen.shader);
                warnings.Add("Chosen Poiyomi shader '" + chosen.name + "' (" + chosen.path + ", guid " + chosen.guid +
                             ") is not supported on the current graphics device " +
                             SystemInfo.graphicsDeviceType + " (" + SystemInfo.graphicsDeviceName + ")." +
                             DescribeShaderMessages(chosen.shader) +
                             (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null
                                 ? " GraphicsDevice is Null (headless/-nographics). Re-run with graphics enabled and -force-vulkan."
                                 : " Ensure Unity was launched with -force-vulkan and shader import/compile finished; check the Poiyomi shader name/version."));
                return null;
            }
            return chosen.shader;
        }

        private static void EnsurePipelineManager(string prefabPath, PoiyomiConversionReport report)
        {
            Type pmType = FindTypeByFullNames(new[]
            {
                "VRC.SDK3.Avatars.Components.PipelineManager",
                "VRC.SDK3.Avatars.Components.VRCPipelineManager",
                "VRC.SDKBase.PipelineManager",
                "VRC.SDKBase.VRCPipelineManager",
                "VRC.Core.PipelineManager",
                "VRC.Core.VRCPipelineManager",
            });
            if (pmType == null || !typeof(Component).IsAssignableFrom(pmType))
            {
                report.pipeline_manager_status = "UNAVAILABLE_SDK";
                return;
            }
            GameObject root = PrefabUtility.LoadPrefabContents(prefabPath);
            try
            {
                if (root == null)
                {
                    report.pipeline_manager_status = "FAILED_LOAD";
                    return;
                }
                if (root.GetComponent(pmType) != null)
                {
                    report.pipeline_manager_status = "PRESENT";
                    return;
                }
                if (root.AddComponent(pmType) == null)
                {
                    report.pipeline_manager_status = "FAILED_ADD";
                    return;
                }
                PrefabUtility.SaveAsPrefabAsset(root, prefabPath);
                report.pipeline_manager_status = "ADDED";
            }
            finally
            {
                if (root != null) PrefabUtility.UnloadPrefabContents(root);
            }
        }

        private static Type FindTypeByFullNames(string[] names)
        {
            System.Reflection.Assembly[] assemblies = AppDomain.CurrentDomain.GetAssemblies();
            foreach (string name in names)
            {
                foreach (System.Reflection.Assembly asm in assemblies)
                {
                    try
                    {
                        Type t = asm.GetType(name, false);
                        if (t != null) return t;
                    }
                    catch { }
                }
            }
            return null;
        }

        private static void ValidateJobPaths(PoiyomiConversionJob job)
        {
            if (!IsSafeAssetFile(job.fbx_path, "Assets/", ".fbx"))
                throw new InvalidOperationException("Invalid fbx_path (must be Assets/**/*.fbx without '..'): " + job.fbx_path);
            if (!IsSafeAssetDir(job.material_output_dir, MaterialsPrefix))
                throw new InvalidOperationException("material_output_dir must start with " + MaterialsPrefix + " (canonical exports are never modified): " + job.material_output_dir);
            if (!IsSafeAssetFile(job.prefab_path, PrefabsPrefix, ".prefab"))
                throw new InvalidOperationException("prefab_path must start with " + PrefabsPrefix + " and end with .prefab: " + job.prefab_path);
            if (job.material_output_dir.StartsWith(CanonicalExportsPrefix, StringComparison.Ordinal) ||
                job.prefab_path.StartsWith(CanonicalExportsPrefix, StringComparison.Ordinal))
                throw new InvalidOperationException("Refusing to write inside canonical CharacterExports.");
            if (job.cheek_mode != "bake_alpha" && job.cheek_mode != "keep_neutral")
                throw new InvalidOperationException("cheek_mode must be bake_alpha or keep_neutral.");
            if (job.mayu_mode != "keep_neutral" && job.mayu_mode != "poiyomi")
                throw new InvalidOperationException("mayu_mode must be keep_neutral or poiyomi.");
        }

        private static bool IsSafeAssetFile(string path, string prefix, string suffix)
        {
            return !string.IsNullOrEmpty(path) && path.StartsWith(prefix, StringComparison.Ordinal) &&
                   path.EndsWith(suffix, StringComparison.OrdinalIgnoreCase) &&
                   path.IndexOf("..", StringComparison.Ordinal) < 0 && path.IndexOf('\\') < 0;
        }

        private static bool IsSafeAssetDir(string path, string prefix)
        {
            return !string.IsNullOrEmpty(path) && path.StartsWith(prefix, StringComparison.Ordinal) &&
                   !path.EndsWith("/", StringComparison.Ordinal) &&
                   path.IndexOf("..", StringComparison.Ordinal) < 0 && path.IndexOf('\\') < 0;
        }

        private static string ResolveReportPath(string projectRoot, string jobReportPath)
        {
            string candidate = string.IsNullOrEmpty(jobReportPath)
                ? Path.Combine(projectRoot, "Reports", "poiyomi_profile", "last_convert_report.json")
                : jobReportPath;
            if (!Path.IsPathRooted(candidate))
                candidate = Path.Combine(projectRoot, candidate);
            string full = Path.GetFullPath(candidate);
            string reportsRoot = Path.GetFullPath(Path.Combine(projectRoot, "Reports")) + Path.DirectorySeparatorChar;
            if (!full.StartsWith(reportsRoot, StringComparison.Ordinal))
                throw new InvalidOperationException("Report path must be inside project Reports/: " + full);
            return full;
        }

        private static void WriteReport(string path, PoiyomiConversionReport report)
        {
            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(path, JsonUtility.ToJson(report, true), new UTF8Encoding(false));
        }

        private static void EnsureAssetFolder(string folder)
        {
            string normalized = folder.TrimEnd('/');
            string[] parts = normalized.Split('/');
            string current = parts[0];
            for (int i = 1; i < parts.Length; i++)
            {
                string next = current + "/" + parts[i];
                if (!AssetDatabase.IsValidFolder(next))
                    AssetDatabase.CreateFolder(current, parts[i]);
                current = next;
            }
        }

        private static string SanitizeFileName(string name)
        {
            char[] invalid = Path.GetInvalidFileNameChars();
            string result = name ?? "material";
            foreach (char c in invalid) result = result.Replace(c, '_');
            return result.Replace('/', '_');
        }

        private static string GetRelativePath(Transform root, Transform target)
        {
            if (root == target) return ".";
            List<string> parts = new List<string>();
            Transform cur = target;
            while (cur != null && cur != root)
            {
                parts.Add(cur.name);
                cur = cur.parent;
            }
            parts.Reverse();
            return string.Join("/", parts.ToArray());
        }

        private static string GetArg(string name)
        {
            string[] args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++)
                if (string.Equals(args[i], name, StringComparison.Ordinal)) return args[i + 1];
            return null;
        }
    }
}
