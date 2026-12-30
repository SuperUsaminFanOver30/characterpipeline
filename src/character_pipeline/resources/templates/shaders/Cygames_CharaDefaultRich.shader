// Neutral reconstruction of Cygames/3DLive/Chara/CharaDefaultRich for Unity 2022.3.22f1 Built-in RP.
// NOT original source; authored approximation. NOT COMPILED/TESTED in Unity Editor.
// INFERRED control mask: max(_ControlMap.rgb) replaces the previous unverified R=spec/G=rim mapping.
// _SpecTex remains bound for compatibility but is no longer used as a brightness mask.
// Diagnostic toggles and optional Base-parity guards are off by default; source values remain in use.
Shader "Cygames/3DLive/Chara/CharaDefaultRich"
{
    Properties
    {
        [Toggle] _UseFaceTex ("UseFaceTex", Float) = 0
        [KeywordEnum(Original, Accessory, Head, Object, Body)] _TexturePack ("TexturePack", Float) = 0
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        _MainTex ("Diffuse Texture", 2D) = "white" {}
        _ControlMap ("_ControlMap", 2D) = "white" {}
        _RimNormalAdjust ("_RimNormalAdjust", Range(-2,2)) = 0
        _RimPower ("_RimPower", Range(1,16)) = 4
        _RimRate ("_RimRate", Range(0,2)) = 0.5
        _RimColor ("_RimColor", Color) = (1,1,1,1)
        _RimShadow ("_RimShadow", Range(0,2)) = 0
        _SpecTex ("_SpecTex", 2D) = "white" {}
        _bSpecular ("Disable Specular", Float) = 0
        _SpecPower ("_SpecPower", Range(1,200)) = 32
        _SpecRate ("_SpecRate", Range(0,1)) = 0.2
        _SpecColor ("_SpecColor", Color) = (1,1,1,1)
        _EnvRate ("_EnvRate", Range(0,1)) = 0.5
        _EnvBias ("_EnvBias", Range(0,8)) = 1
        [Space(10)] [Toggle] _DisableSpecular ("Diagnostic: Disable Specular", Float) = 0
        [Toggle] _DisableRim ("Diagnostic: Disable Rim", Float) = 0
        [Toggle] _DisableControlMap ("Diagnostic: Disable ControlMap (mask=white)", Float) = 0
        [Toggle] _UseBaseParityGuards ("Optional: Base Parity Guards (32/0.2/4/0.5)", Float) = 0
        _OutlineTex ("Outline Texture", 2D) = "red" {}
        _outlineParam ("Outline Param : x=Width y=Brightness", Vector) = (1,0.5,0,0)
        _outlineZOffset ("Outline Z Offset", Float) = 0.0015
        _OutlineWidthMultiplier ("Outline Width Multiplier", Float) = 1
        [Toggle] _OutlineEnabled ("Enable Outline", Float) = 1
        [Space(15)] [Toggle] _RimOverride ("RimOverride", Float) = 0
        _RimColorMulti ("RimColorMulti", Color) = (1,1,1,1)
        _GlobalRimRate ("GlobalRimRate", Float) = 1
        _GlobalRimShadowRate ("GlobalRimShadowRate", Float) = 1
        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,0)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,0)
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 127
        [HideInInspector] _StencilComparison ("_StencilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StancilPassOperation", Float) = 2
        // Legacy/source-material compatibility properties
        [HideInInspector] _Color ("Tint", Color) = (1,1,1,1)
        [HideInInspector] _EmissionColor ("Emission", Color) = (0,0,0,0)
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
        [HideInInspector] _Cutoff ("Alpha Cutoff", Range(0,1)) = 0.5
        [HideInInspector] _RimSpecRate ("Rim Spec Rate", Float) = 0
        [HideInInspector] _CharaColor ("_CharaColor", Color) = (1,1,1,1)
    }

    SubShader
    {
        Tags { "Chara"="MyShadow" "Mirror"="Chara" "Queue"="Geometry-1" "RenderType"="Opaque" }
        LOD 200

        Pass
        {
            Name "MAIN"
            Tags { "LightMode"="ForwardBase" }
            Cull Back
            ZWrite On
            ZTest LEqual
            Blend One Zero
            Stencil
            {
                Ref [_StencilValue]
                Comp [_StencilComparison]
                Pass [_StencilPassOperation]
            }

            CGPROGRAM
            #pragma vertex CharaMainVert
            #pragma fragment frag
            #pragma target 3.0
            #pragma multi_compile_fog
            #pragma shader_feature_local DISABLE_SPECULAR
            #pragma shader_feature_local ENABLE_DECAL
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #pragma shader_feature_local ENABLE_SELF_SHADOW
            #pragma shader_feature_local TRANSPARENCY INVERSE_TRANSPARENCY
            #include "CharacterCommon.cginc"

            // Rich-only shader uniforms; no Base template or shared include is modified.
            float _DisableSpecular;
            float _DisableRim;
            float _DisableControlMap;
            float _UseBaseParityGuards;

            // Rich-only specular approximation. Base templates continue to call
            // CharaSpecTerm() from CharacterCommon.cginc unchanged.
            inline half3 CharaRichSpecTerm(half3 normalWS, half3 lightDir, half3 viewDirWS, half specMask)
            {
                half disabled = max(step(0.5, _bSpecular), step(0.5, _DisableSpecular));
#ifdef DISABLE_SPECULAR
                disabled = 1.0;
#endif
                half guard = step(0.5, _UseBaseParityGuards);
                half specPower = lerp(max(_SpecPower, 1.0), max(_SpecPower, 32.0), guard);
                half specRate = lerp(max(_SpecRate, 0.0), min(max(_SpecRate, 0.0), 0.2), guard);
                half3 h = normalize(lightDir + viewDirWS);
                half spec = pow(saturate(dot(normalize(normalWS), h)), specPower);
                return _SpecColor.rgb * _LightColor0.rgb * spec * specRate
                     * max(specMask, 0.0) * (1.0 - disabled);
            }

            // Rich-only rim approximation. Base templates continue to call
            // CharaRimTerm() from CharacterCommon.cginc unchanged.
            inline half3 CharaRichRimTerm(half3 normalWS, half3 viewDirWS, half rimMask)
            {
                half ndv = saturate(dot(normalize(normalWS), normalize(viewDirWS)));
                half guard = step(0.5, _UseBaseParityGuards);
                half rimPower = lerp(max(_RimPower, 0.001), max(_RimPower, 4.0), guard);
                half rim = pow(saturate(1.0 - ndv), rimPower);
                half shadowFactor = lerp(1.0, saturate(normalWS.y * 0.5 + 0.5), saturate(_RimShadow));
                half rate = lerp(_RimRate, 1.0, saturate(_RimOverride)) * _GlobalRimRate;
                rate = lerp(max(rate, 0.0), clamp(rate, 0.0, 0.5), guard);
                half shadowRate = _GlobalRimShadowRate;
                half3 tint = lerp(_RimColor.rgb, _RimColorMulti.rgb, saturate(_RimOverride));
                half disabled = step(0.5, _DisableRim);
                return tint * rim * rate * shadowFactor * shadowRate * max(rimMask, 0.0)
                     * (1.0 - disabled);
            }

            fixed4 frag(chara_v2f i) : SV_Target
            {
                fixed4 mainTex = tex2D(_MainTex, i.uv);
                fixed3 control = tex2D(_ControlMap, i.uv).rgb;
                half3 lightDir = CharaLightDir();
                half3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);

                // INFERRED: use the strongest populated control channel as a single
                // mask. Original Rich channel semantics are unknown/unverified.
                // _SpecTex stays bound for compatibility but no longer drives brightness.
                half controlMask = max(control.r, max(control.g, control.b));
                controlMask = lerp(controlMask, 1.0, saturate(_DisableControlMap));
                half specMask = controlMask;
                half rimMask = controlMask;

                half3 col = CharaToonShade(mainTex.rgb, i.normalWS, lightDir, viewDir);
                col += CharaRichSpecTerm(i.normalWS, lightDir, viewDir, specMask);
                col += CharaRichRimTerm(i.normalWS, viewDir, rimMask);
                col += _EmissionColor.rgb;
                // Environment term approximation (probe sampling math not recoverable).
                col *= 1.0 + max(_EnvRate, 0.0) * max(_EnvBias - 1.0, 0.0) * 0.05;

                fixed4 outCol = fixed4(saturate(col), 1.0);
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }

        Pass
        {
            Name "OUTLINE"
            Cull Front
            ZWrite On
            ZTest LEqual
            Offset 1, 1
            Blend One Zero

            CGPROGRAM
            #pragma vertex CharaOutlineVert
            #pragma fragment CharaOutlineFrag
            #pragma target 3.0
            #include "CharacterCommon.cginc"
            ENDCG
        }
    }
    Fallback "Cygames/3DLive/Chara/CharaDefaultNoOutLine"
}
