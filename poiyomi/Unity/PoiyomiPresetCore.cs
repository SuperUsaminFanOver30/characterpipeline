// Shared Poiyomi preset library model + apply logic used by PoiyomiMaterialConverter
// and PoiyomiPresetApplier. No compile-time Poiyomi/VRC SDK references; all property
// access is guarded by Material.HasProperty / ShaderUtil property metadata.
using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;

namespace PoiyomiProfile.EditorTools
{
    [Serializable]
    public class PoiyomiPresetDef
    {
        public string name = "";
        public string source = "inline"; // inline | material
        public string material_path = "";
        public string[] preserve_properties = new string[0];
        public bool copy_textures = false;
        public PoiyomiFloatEntry[] fixed_floats = new PoiyomiFloatEntry[0];
        public PoiyomiColorEntry[] fixed_colors = new PoiyomiColorEntry[0];
        public string[] enable_keywords = new string[0];
        public string[] disable_keywords = new string[0];
        public int render_queue = -1;
    }

    [Serializable]
    public class PoiyomiPresetAssignment
    {
        public string preset = "";
        public string category = ""; // "" | any | main | cheek | mayu
        public string shared_id = "";
        public string variant = "";
        public string material_regex = "";
    }

    [Serializable]
    public class PoiyomiPresetLibrary
    {
        public int schema_version = 1;
        public string kind = "poiyomi_preset_library";
        public PoiyomiPresetDef[] presets = new PoiyomiPresetDef[0];
        public PoiyomiPresetAssignment[] assignments = new PoiyomiPresetAssignment[0];
    }

    [Serializable]
    public class PoiyomiPresetMaterialReport
    {
        public string material_path = "";
        public string shared_id = "";
        public string variant = "";
        public string category = "";
        public string material_name = "";
        public string[] applied_presets = new string[0];
        public string status = "NO_MATCH";
    }

    [Serializable]
    public class PoiyomiPresetApplyReport
    {
        public int schema_version = 1;
        public string operation = "poiyomi_preset_apply";
        public string status = "NOT_TESTED";
        public string unity_version = "";
        public string material_root = "";
        public int materials_scanned = 0;
        public int materials_matched = 0;
        public int assignments_applied = 0;
        public string[] presets_used = new string[0];
        public string[] warnings = new string[0];
        public string[] errors = new string[0];
        public PoiyomiPresetMaterialReport[] materials = new PoiyomiPresetMaterialReport[0];
    }

    public static class PoiyomiPresetRuntime
    {
        public static PoiyomiPresetDef FindPreset(PoiyomiPresetLibrary library, string name)
        {
            if (library == null || library.presets == null || string.IsNullOrEmpty(name)) return null;
            foreach (PoiyomiPresetDef d in library.presets)
            {
                if (d != null && string.Equals(d.name, name, StringComparison.Ordinal)) return d;
            }
            return null;
        }

        private static bool Matches(PoiyomiPresetAssignment a, string sharedId, string variant, string materialName, string category)
        {
            if (a == null) return false;
            string cat = (a.category ?? "").Trim().ToLowerInvariant();
            if (cat.Length > 0 && cat != "any" && cat != "all" && !string.Equals(cat, category, StringComparison.OrdinalIgnoreCase))
                return false;
            if (!string.IsNullOrEmpty(a.shared_id) && !string.Equals(a.shared_id.Trim(), sharedId, StringComparison.Ordinal))
                return false;
            if (!string.IsNullOrEmpty(a.variant) && !string.Equals(a.variant.Trim(), variant, StringComparison.OrdinalIgnoreCase))
                return false;
            if (!string.IsNullOrEmpty(a.material_regex))
            {
                try
                {
                    if (!Regex.IsMatch(materialName ?? "", a.material_regex.Trim())) return false;
                }
                catch (Exception ex)
                {
                    throw new InvalidOperationException("Invalid preset assignment material_regex '" + a.material_regex + "': " + ex.Message);
                }
            }
            return true;
        }

        /// <summary>Apply all matching assignments in order; later assignments override earlier ones.</summary>
        public static List<string> ApplyMatchingPresets(PoiyomiPresetLibrary library, string sharedId, string variant,
                                                       string materialName, string category, Material target,
                                                       List<string> warnings)
        {
            List<string> applied = new List<string>();
            if (library == null || target == null || library.assignments == null) return applied;
            if (library.schema_version != 1)
                throw new InvalidOperationException("PoiyomiPresetLibrary schema_version must be 1 (got " + library.schema_version + ").");
            foreach (PoiyomiPresetAssignment a in library.assignments)
            {
                if (!Matches(a, sharedId, variant, materialName, category)) continue;
                PoiyomiPresetDef def = FindPreset(library, a.preset);
                if (def == null)
                    throw new InvalidOperationException("Preset assignment references missing preset definition: '" + a.preset + "'.");
                ApplyPreset(def, target, materialName, warnings);
                applied.Add(def.name);
            }
            return applied;
        }

        private static HashSet<string> PreserveSet(PoiyomiPresetDef def)
        {
            HashSet<string> set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (def.source == "material" && (def.preserve_properties == null || def.preserve_properties.Length == 0))
            {
                // Defaults when library was hand-authored without preserve_properties.
                set.Add("_MainTex");
                set.Add("_Color");
            }
            if (def.preserve_properties != null)
            {
                foreach (string p in def.preserve_properties)
                    if (!string.IsNullOrEmpty(p)) set.Add(p.Trim());
            }
            return set;
        }

        private static void CopyPropertiesFromMaterial(Material preset, Material target, PoiyomiPresetDef def,
                                                       HashSet<string> preserve, string context, List<string> warnings)
        {
            if (preset.shader == null)
                throw new InvalidOperationException("Preset '" + def.name + "' reference material has no shader: " + def.material_path);
            int count = ShaderUtil.GetPropertyCount(preset.shader);
            for (int i = 0; i < count; i++)
            {
                string prop = ShaderUtil.GetPropertyName(preset.shader, i);
                if (string.IsNullOrEmpty(prop) || preserve.Contains(prop)) continue;
                if (!target.HasProperty(prop)) continue;
                ShaderUtil.ShaderPropertyType type = ShaderUtil.GetPropertyType(preset.shader, i);
                try
                {
                    if (type == ShaderUtil.ShaderPropertyType.Float || type == ShaderUtil.ShaderPropertyType.Range)
                        target.SetFloat(prop, preset.GetFloat(prop));
                    else if (type == ShaderUtil.ShaderPropertyType.Color)
                        target.SetColor(prop, preset.GetColor(prop));
                    else if (type == ShaderUtil.ShaderPropertyType.Vector)
                        target.SetVector(prop, preset.GetVector(prop));
                    else if (type == ShaderUtil.ShaderPropertyType.TexEnv)
                    {
                        if (!def.copy_textures) continue;
                        if (!preset.HasProperty(prop)) continue;
                        target.SetTexture(prop, preset.GetTexture(prop));
                        target.SetTextureScale(prop, preset.GetTextureScale(prop));
                        target.SetTextureOffset(prop, preset.GetTextureOffset(prop));
                    }
                }
                catch (Exception ex)
                {
                    warnings.Add(context + ": preset '" + def.name + "' failed to copy property '" + prop + "': " + ex.Message);
                }
            }
        }

        public static void ApplyPreset(PoiyomiPresetDef def, Material target, string context, List<string> warnings)
        {
            if (def == null) return;
            string source = string.IsNullOrEmpty(def.source) ? "inline" : def.source;
            HashSet<string> preserve = PreserveSet(def);

            if (source == "material")
            {
                Material preset = AssetDatabase.LoadAssetAtPath<Material>(def.material_path);
                if (preset == null)
                    throw new InvalidOperationException("Preset '" + def.name + "' reference material not found: " + def.material_path);
                string[] keywords = preset.shaderKeywords;
                target.shaderKeywords = keywords != null ? (string[])keywords.Clone() : new string[0];
                if (def.render_queue < 0) target.renderQueue = preset.renderQueue;
                CopyPropertiesFromMaterial(preset, target, def, preserve, context, warnings);
            }
            else if (source != "inline")
            {
                throw new InvalidOperationException("Preset '" + def.name + "' has unknown source '" + source + "' (expected inline or material).");
            }

            if (def.fixed_floats != null)
            {
                foreach (PoiyomiFloatEntry e in def.fixed_floats)
                {
                    if (e == null || string.IsNullOrEmpty(e.name)) continue;
                    if (!target.HasProperty(e.name))
                    {
                        warnings.Add(context + ": preset '" + def.name + "' float property missing on target: " + e.name);
                        continue;
                    }
                    target.SetFloat(e.name, e.value);
                }
            }
            if (def.fixed_colors != null)
            {
                foreach (PoiyomiColorEntry e in def.fixed_colors)
                {
                    if (e == null || string.IsNullOrEmpty(e.name)) continue;
                    if (!target.HasProperty(e.name))
                    {
                        warnings.Add(context + ": preset '" + def.name + "' color property missing on target: " + e.name);
                        continue;
                    }
                    target.SetColor(e.name, e.value);
                }
            }
            if (def.disable_keywords != null)
                foreach (string k in def.disable_keywords)
                    if (!string.IsNullOrEmpty(k)) target.DisableKeyword(k.Trim());
            if (def.enable_keywords != null)
                foreach (string k in def.enable_keywords)
                    if (!string.IsNullOrEmpty(k)) target.EnableKeyword(k.Trim());
            if (def.render_queue >= 0) target.renderQueue = def.render_queue;
        }
    }
}
