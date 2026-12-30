// STATUS: APPROXIMATE — shared neutral template reconstruction of Cygames/3DLive/Chara/CharaTexLuminous
// Target: Unity 2022.3.22f1, Built-in Render Pipeline.
// NOT original proprietary source; authored approximation from M9 parsed ShaderLab metadata
// and material data. NOT COMPILED/TESTED in Unity Editor in this container.
//
// CONFIRMED (source metadata): 32-property union names, _bLuminous/_bRich toggles,
// _MainTex/_ControlMap/_OutlineTex declarations & material bindings, opaque render state,
// stencil properties, main + ShadowCaster parsed passes, fallback CharaDefaultNoOutLine.
// STRONGLY INFERRED / APPROXIMATED: additive G-channel-driven luminous contribution
// using _lumBaseColor/_lumChGColor/_lumRange/_lumHighLight/scroll hints; base toon shading;
// clip-space outline approximation; standard shadow caster approximation.
// UNKNOWN / UNSUPPORTED: exact original channel/curve/UV math, bloom/post-process,
// exact _bRich/outline implementation, _ControlMap channel semantics, _lumCurveCtrlPt* curve math.
// Compatibility details: workspace/research/chara_tex_luminous/SHADER_COMPATIBILITY_REPORT.md
// Registry: tools/character_pipeline/templates/shaders/shader_registry.json (status APPROXIMATE)
Shader "Cygames/3DLive/Chara/CharaTexLuminous"
{
    Properties
    {
        [KeywordEnum(Original, Accessory, Head, Object, Body)] _TexturePack ("TexturePack", Float) = 0
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        [Toggle(ENABLE_LUMINOUS)] _bLuminous ("Enable Luminous", Float) = 1
        [Toggle(ENABLE_RICH)] _bRich ("Enable RichLighting", Float) = 1
        _MainTex ("Texture", 2D) = "white" {}
        _ControlMap ("ControlMap", 2D) = "black" {}
        _OutlineTex ("Outline Texture", 2D) = "red" {}
        _outlineParam ("Outline Param : x=Width y=Brightness", Vector) = (1,0.5,0,0)
        _outlineZOffset ("Outline Z Offset", Float) = 0.0015
        _OutlineWidthMultiplier ("Outline Width Multiplier", Float) = 1
        [Toggle] _OutlineEnabled ("Enable Outline", Float) = 1
        _lumBaseColor ("Base color", Color) = (1,1,1,1)
        _lumChGColor ("ChannelG color", Color) = (1,1,1,1)
        _lumRange ("Range", Float) = 0.5
        _lumHighLight ("High light", Range(0,1)) = 0.001
        [KeywordEnum(Scroll_Y, Scroll_X)] _lumScroll ("Scroll axis", Float) = 0
        [Toggle] _lumScrRev ("Scroll reverse", Float) = 0
        _lumScrSpd ("Scroll speed", Range(0.1,3)) = 1
        _lumCurveCtrlPtCnt ("Curve control point count", Float) = 2
        _lumCurveCtrlPt1 ("Curve control point", Vector) = (0,0,0,0)
        _lumCurveCtrlPt2 ("Curve control point", Vector) = (1,1,0,0)
        _lumCurveCtrlPt3 ("Curve control point", Vector) = (0,0,0,0)
        _lumCurveCtrlPt4 ("Curve control point", Vector) = (0,0,0,0)
        _lumScrPos ("Scroll position", Float) = 0
        _RimNormalAdjust ("Rim normal adjust", Range(-2,2)) = 0
        _RimPower ("Rim power", Range(1,16)) = 4
        _RimRate ("Rim rate", Range(0,2)) = 0.5
        _RimColor ("Rim color", Color) = (1,1,1,1)
        _RimShadow ("Rim shadow", Range(0,2)) = 0
        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,0)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,0)
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 127
        [HideInInspector] _StencilComparison ("_StencilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StancilPassOperation", Float) = 2
        // Source-serialized legacy/compatibility properties preserved so material values bind.
        [HideInInspector] _Color ("Tint", Color) = (1,1,1,1)
        [HideInInspector] _EmissionColor ("Emission", Color) = (0,0,0,0)
        [HideInInspector] _CharaColor ("_CharaColor", Color) = (1,1,1,1)
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
        [HideInInspector] _SpecColor ("Specular Color", Color) = (1,1,1,1)
        [HideInInspector] _SpecPower ("Specular Power", Range(1,200)) = 32
        [HideInInspector] _SpecRate ("Specular Rate", Range(0,1)) = 0.2
        [HideInInspector] _RimSpecRate ("Rim Spec Rate", Float) = 0
        [HideInInspector] _RimOverride ("RimOverride", Float) = 0
        [HideInInspector] _RimColorMulti ("RimColorMulti", Color) = (1,1,1,1)
        [HideInInspector] _GlobalRimRate ("GlobalRimRate", Float) = 1
        [HideInInspector] _GlobalRimShadowRate ("GlobalRimShadowRate", Float) = 1
        [HideInInspector] _bSpecular ("Disable Specular", Float) = 0
        [HideInInspector] _SpecTex ("_SpecTex", 2D) = "white" {}
        [HideInInspector] _UVSec ("_UVSec", Float) = 0
        [HideInInspector] _UseFaceTex ("UseFaceTex", Float) = 0
        [HideInInspector] _BumpScale ("_BumpScale", Float) = 1
        [HideInInspector] _Cutoff ("_Cutoff", Range(0,1)) = 0.5
        [HideInInspector] _DetailNormalMapScale ("_DetailNormalMapScale", Float) = 1
        [HideInInspector] _DstBlend ("_DstBlend", Float) = 0
        [HideInInspector] _GlossMapScale ("_GlossMapScale", Float) = 1
        [HideInInspector] _Glossiness ("_Glossiness", Float) = 0
        [HideInInspector] _GlossyReflections ("_GlossyReflections", Float) = 1
        [HideInInspector] _Metallic ("_Metallic", Float) = 0
        [HideInInspector] _Mode ("_Mode", Float) = 0
        [HideInInspector] _OcclusionStrength ("_OcclusionStrength", Float) = 1
        [HideInInspector] _Parallax ("_Parallax", Float) = 0.02
        [HideInInspector] _SmoothnessTextureChannel ("_SmoothnessTextureChannel", Float) = 0
        [HideInInspector] _SpecularHighlights ("_SpecularHighlights", Float) = 1
        [HideInInspector] _SrcBlend ("_SrcBlend", Float) = 1
        [HideInInspector] _ZWrite ("_ZWrite", Float) = 1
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
            #pragma shader_feature_local ENABLE_LUMINOUS
            #pragma shader_feature_local ENABLE_RICH
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #pragma shader_feature_local ENABLE_SELF_SHADOW
            #pragma shader_feature_local TRANSPARENCY INVERSE_TRANSPARENCY
            #pragma shader_feature_local SCROLL_X SCROLL_Y
            #pragma shader_feature_local _LUMSCROLL_SCROLL_X
            #pragma shader_feature_local _LUMSCRREV_ON
            #include "CharacterCommon.cginc"

            // Parsed-source luminous properties (all material-serialized values preserved).
            float _bLuminous;
            float _bRich;
            fixed4 _lumBaseColor;
            fixed4 _lumChGColor;
            float _lumRange;
            float _lumHighLight;
            float _lumScroll;
            float _lumScrRev;
            float _lumScrSpd;
            float _lumCurveCtrlPtCnt;
            float4 _lumCurveCtrlPt1;
            float4 _lumCurveCtrlPt2;
            float4 _lumCurveCtrlPt3;
            float4 _lumCurveCtrlPt4;
            float _lumScrPos;

            fixed4 frag(chara_v2f i) : SV_Target
            {
                fixed4 mainTex = tex2D(_MainTex, i.uv);
                half3 lightDir = CharaLightDir();
                half3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);

                // Base shading reuse: toon base + optional rich rim approximation.
                // _lumBaseColor is used as the "Base color" tint declared by source metadata.
                half3 baseAlbedo = mainTex.rgb * _lumBaseColor.rgb;
                half3 col = CharaToonShade(baseAlbedo, i.normalWS, lightDir, viewDir);
                if (_bRich > 0.5)
                {
                    col += CharaRimTerm(i.normalWS, viewDir, 1.0);
                }

                // Luminous additive term: explicit approximation, NOT original compiled shader math.
                // Source metadata: _bLuminous Toggle(ENABLE_LUMINOUS); _lumChGColor "ChannelG color";
                // _lumBaseColor "Base color"; Range/High light/Scroll/Reverse/Speed/Curve control points.
                float lumEnabled = _bLuminous;
                #ifdef ENABLE_LUMINOUS
                    lumEnabled = 1.0;
                #endif
                #ifndef ENABLE_LUMINOUS
                    if (_bLuminous < 0.5) lumEnabled = 0.0;
                #endif

                float2 lumUV = i.uv;
                float rev = _lumScrRev;
                #ifdef _LUMSCRREV_ON
                    rev = 1.0;
                #endif
                float axisX = step(0.5, _lumScroll);
                #if defined(SCROLL_X) || defined(_LUMSCROLL_SCROLL_X)
                    axisX = 1.0;
                #endif
                #if defined(SCROLL_Y)
                    axisX = 0.0;
                #endif
                float scrollDir = lerp(1.0, -1.0, saturate(rev));
                float scroll = _Time.y * _lumScrSpd * scrollDir + _lumScrPos;
                lumUV += lerp(float2(0.0, scroll), float2(scroll, 0.0), axisX);

                fixed4 lumTex = tex2D(_MainTex, lumUV);
                // Heuristic interpretation: G channel weighted by "ChannelG color"/"Base color",
                // Range/High light shape intensity; curve control points and ControlMap semantics
                // remain UNKNOWN and are not claimed exact.
                half3 gChannel = lumTex.g * _lumChGColor.rgb;
                half rangeScale = saturate(_lumRange * 0.25);
                half highlight = saturate(_lumHighLight + 0.25);
                half3 luminous = gChannel * _lumBaseColor.rgb * rangeScale * highlight * lumEnabled;
                col += luminous;

                fixed4 outCol = fixed4(saturate(col), 1.0);
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }

        Pass
        {
            Name "OUTLINE"
            Tags { "LightMode"="ForwardBase" }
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

        Pass
        {
            Name "ShadowCaster"
            Tags { "LightMode"="ShadowCaster" }
            Cull Back
            ZWrite On
            ZTest LEqual
            Offset 1, 1

            CGPROGRAM
            #pragma vertex vertShadow
            #pragma fragment fragShadow
            #pragma target 3.0
            #pragma multi_compile_shadowcaster
            #include "UnityCG.cginc"

            struct v2f_shadow
            {
                V2F_SHADOW_CASTER;
            };

            v2f_shadow vertShadow(appdata_base v)
            {
                v2f_shadow o;
                TRANSFER_SHADOW_CASTER_NORMALOFFSET(o)
                return o;
            }

            float4 fragShadow(v2f_shadow i) : SV_Target
            {
                SHADOW_CASTER_FRAGMENT(i)
            }
            ENDCG
        }
    }
    Fallback "Cygames/3DLive/Chara/CharaDefaultNoOutLine"
}
