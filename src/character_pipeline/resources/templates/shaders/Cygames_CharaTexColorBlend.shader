// APPROVED APPROXIMATE TEMPLATE — installed as
// tools/character_pipeline/templates/shaders/Cygames_CharaTexColorBlend.shader
// in character_neutral_v6 (extending approved character_neutral_v5 only).
// STATUS: APPROXIMATE — neutral reconstruction of Cygames/3DLive/Chara/CharaTexColorBlend
// Target: Unity 2022.3.22f1, Built-in Render Pipeline.
// NOT original proprietary source; authored from parsed ShaderLab metadata,
// material data and raw material curve dumps. NOT COMPILED/TESTED in Unity Editor.
//
// REVISION CHECKS (raw material JSON):
// - Curve point vectors read as (time=x/r, value=y/g, tangent z=b, tangent w=a).
//   Export converts source non-finite tangent pairs to a finite stepped flag
//   (1.0 in .b/.a), so exported materials contain only finite numbers. Stepped
//   flag keys hold the previous value until the next key time, then jump.
//   Finite zero tangents (observed on other curves) use linear interpolation.
//   This preserves the stepped Kirarin Holiday color/luminous curves without
//   any material or shader depending on non-finite values.
// - Exact compiled tangent/Hermite math remains UNKNOWN; finite tangents in
//   observed materials are zero, so only stepped vs finite-zero is observable.
// - Chevalier of Dawn material mt_body2710_ble_hq source texture slots
//   (_MainTex/_OutlineTex/_ControlMap) are unset (PathID 0). Revised approval:
//   variant-aware inferred _MainTex = tx_body2710_hq only; _OutlineTex and
//   _ControlMap remain unset. Missing/ambiguous variant matches fail
//   REQUIRES_REVIEW; Unity visual validation remains NOT_TESTED.
//
// CONFIRMED (parsed source metadata):
// - Shader name Cygames/3DLive/Chara/CharaTexColorBlend; custom editor
//   CharaTexColorBlendShaderGUI; canonical 40-property form (all 8 occurrences
//   match); fallback Cygames/3DLive/Chara/CharaDefaultNoOutLine; 1 parsed pass
//   (Main only); baked; no non-modifiable textures; no parsed dependencies.
// - SubShader tags Chara=MyShadow, Mirror=Chara, QUEUE=Geometry-1,
//   RenderType=Opaque; LOD 0; opaque Blend One Zero, ZWrite On, ZTest LEqual,
//   Cull Back, Offset 0,0, ZClip On, AlphaToMask Off, ColorMask RGBA; stencil
//   Ref _StencilValue (material 127), Comp default 8 Always, Pass default 2
//   Replace, Fail/ZFail Keep, masks 255; no ShadowCaster/OUTLINE pass.
// - 9 material occurrences across 4 costumes/characters; all keyword strings
//   empty; _MainTex/_ControlMap/_OutlineTex bindings vary including unset values
//   and Chevalier of Dawn's approved variant-aware _MainTex override; see
//   report/evidence.
// STRONGLY INFERRED / APPROXIMATED:
// - _MainTex is base diffuse; _ControlMap (default black) is used only when
//   _bMasking / ENABLE_MASK is enabled to mask color/luminous blending;
//   _OutlineTex/outline properties are preserved but no separate outline pass is
//   present in parsed metadata.
// - _clrStart/_clrEnd/_clrSec/_clrCurveCnt/_clrCurvePt1..5/_clrPrgOffset drive a
//   time-based color curve; _lumSec/_lumCurveCnt/_lumCurvePt1..5/_lumPrgOffset
//   with _bLuminous drive a time-based luminous curve; _blendMode Additive vs
//   Multiply shapes the color blend. Curve points are approximated as (time,
//   value) samples using finite .r/.g; stepped tangent flags arrive as finite
//   values from export (no non-finite material values are emitted or read).
// - _bRich/ENABLE_RICH adds neutral rim; _Rim*/_HeightLight* follow neutral toon
//   approximation. Single-pass stereo/instancing macros are an implementation
//   approximation (source metadata reports no instancing variant).
// UNKNOWN / UNSUPPORTED:
// - Exact compiled color/luminous curve math, _blendInfo semantics, exact
//   _ControlMap channel masking, Additive/Multiply mixing formula, outline
//   property behavior with no outline pass, keyword prefix mapping, HDR/bloom
//   dependency, visual appearance.
// - Unity compile/render/stereo/visual checks are NOT_TESTED.
Shader "Cygames/3DLive/Chara/CharaTexColorBlend"
{
    Properties
    {
        [KeywordEnum(Original, Accessory, Head, Object, Body)] _TexturePack ("TexturePack", Float) = 0
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        [Toggle(ENABLE_LUMINOUS)] _bLuminous ("Enable Luminous", Float) = 1
        [Toggle(ENABLE_RICH)] _bRich ("Enable RichLighting", Float) = 1
        [Toggle(ENABLE_MASK)] _bMasking ("Enable Masking", Float) = 0
        _MainTex ("Texture", 2D) = "white" {}
        _ControlMap ("ControlMap", 2D) = "black" {}
        _OutlineTex ("Outline Texture", 2D) = "red" {}
        _outlineParam ("Outline Param : x=Width y=Brightness", Vector) = (1,0.5,0,0)
        _outlineZOffset ("Outline Z Offset", Float) = 0.0015
        _RimNormalAdjust ("Rim normal adjust", Range(-2,2)) = 0
        _RimPower ("Rim power", Range(1,16)) = 4
        _RimRate ("Rim rate", Range(0,2)) = 0.5
        _RimColor ("Rim color", Color) = (1,1,1,1)
        _RimShadow ("Rim shadow", Range(0,2)) = 0
        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,1)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,1)
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 127
        [HideInInspector] _StencilComparison ("_StencilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StancilPassOperation", Float) = 2
        [KeywordEnum(Additive, Multiply)] _blendMode ("BlendMode", Float) = 0
        [HideInInspector] _lumSec ("UpdateTime(Luminous)", Float) = 1
        [HideInInspector] _lumCurveCnt ("LuminousCurve control point count", Float) = 2
        [HideInInspector] _lumCurvePt1 ("LuminousCurve control point", Vector) = (0,0,0,0)
        [HideInInspector] _lumCurvePt2 ("LuminousCurve control point", Vector) = (1,1,0,0)
        [HideInInspector] _lumCurvePt3 ("LuminousCurve control point", Vector) = (0,0,0,0)
        [HideInInspector] _lumCurvePt4 ("LuminousCurve control point", Vector) = (0,0,0,0)
        [HideInInspector] _lumCurvePt5 ("LuminousCurve control point", Vector) = (0,0,0,0)
        [HideInInspector] _lumPrgOffset ("Curve progress offset (Luminous)", Float) = 0
        [HideInInspector] _clrStart ("StartColor", Color) = (0,0,0,0)
        [HideInInspector] _clrEnd ("EndColor", Color) = (0,0,0,0)
        [HideInInspector] _clrSec ("UpdateTime(Color)", Float) = 1
        [HideInInspector] _clrCurveCnt ("ColorCurve control point count", Float) = 2
        [HideInInspector] _clrCurvePt1 ("ColorCurve control point", Vector) = (0,0,0,0)
        [HideInInspector] _clrCurvePt2 ("ColorCurve control point", Vector) = (1,1,0,0)
        [HideInInspector] _clrCurvePt3 ("ColorCurve control point", Vector) = (0,0,0,0)
        [HideInInspector] _clrCurvePt4 ("ColorCurve control point", Vector) = (0,0,0,0)
        [HideInInspector] _clrCurvePt5 ("ColorCurve control point", Vector) = (0,0,0,0)
        [HideInInspector] _clrPrgOffset ("Curve progress offset (Color)", Float) = 0
        [HideInInspector] _blendInfo ("BlendInfo", Color) = (0,0,0,0)

        // Source-serialized compatibility properties (18 names beyond canonical 40).
        [HideInInspector] _BumpScale ("_BumpScale", Float) = 1
        [HideInInspector] _Color ("Tint", Color) = (1,1,1,1)
        [HideInInspector] _Cutoff ("_Cutoff", Range(0,1)) = 0.5
        [HideInInspector] _DetailNormalMapScale ("_DetailNormalMapScale", Float) = 1
        [HideInInspector] _DstBlend ("_DstBlend", Float) = 0
        [HideInInspector] _EmissionColor ("Emission", Color) = (0,0,0,0)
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
        [HideInInspector] _UVSec ("_UVSec", Float) = 0
        [HideInInspector] _ZWrite ("_ZWrite", Float) = 1
        // Neutral helper compatibility defaults (not source-serialized).
        [HideInInspector] _CharaColor ("_CharaColor", Color) = (1,1,1,1)
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
        [HideInInspector] _RimColorMulti ("_RimColorMulti", Color) = (1,1,1,1)
        [HideInInspector] _RimOverride ("_RimOverride", Float) = 0
        [HideInInspector] _GlobalRimRate ("_GlobalRimRate", Float) = 1
        [HideInInspector] _GlobalRimShadowRate ("_GlobalRimShadowRate", Float) = 1
        [HideInInspector] _RimSpecRate ("_RimSpecRate", Float) = 0
    }

    SubShader
    {
        Tags { "Chara"="MyShadow" "Mirror"="Chara" "QUEUE"="Geometry-1" "RenderType"="Opaque" }
        LOD 0

        Pass
        {
            Name "Main"
            Tags { "LightMode"="ForwardBase" }
            Cull Back
            ZWrite On
            ZTest LEqual
            Blend One Zero
            Offset 0, 0
            ColorMask RGBA
            Stencil
            {
                Ref [_StencilValue]
                Comp [_StencilComparison]
                Pass [_StencilPassOperation]
                Fail Keep
                ZFail Keep
            }

            CGPROGRAM
            #pragma vertex colorBlendVert
            #pragma fragment colorBlendFrag
            #pragma target 3.5
            #pragma multi_compile_fog
            #pragma multi_compile_instancing
            #pragma shader_feature_local ENABLE_LUMINOUS
            #pragma shader_feature_local ENABLE_RICH
            #pragma shader_feature_local ENABLE_MASK
            #pragma shader_feature_local _BLENDMODE_ADDITIVE _BLENDMODE_MULTIPLY
            #include "CharacterCommon.cginc"

            // Only properties not declared by CharacterCommon.cginc.
            float _bLuminous;
            float _bRich;
            float _bMasking;
            float _blendMode;
            float _lumSec;
            float _lumCurveCnt;
            float4 _lumCurvePt1;
            float4 _lumCurvePt2;
            float4 _lumCurvePt3;
            float4 _lumCurvePt4;
            float4 _lumCurvePt5;
            float _lumPrgOffset;
            fixed4 _clrStart;
            fixed4 _clrEnd;
            float _clrSec;
            float _clrCurveCnt;
            float4 _clrCurvePt1;
            float4 _clrCurvePt2;
            float4 _clrCurvePt3;
            float4 _clrCurvePt4;
            float4 _clrCurvePt5;
            float _clrPrgOffset;
            fixed4 _blendInfo;

            struct colorBlend_appdata
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                float4 texcoord : TEXCOORD0;
                fixed4 color : COLOR;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct colorBlend_v2f
            {
                float4 pos : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                float3 posWS : TEXCOORD2;
                fixed4 color : COLOR;
                UNITY_FOG_COORDS(3)
                UNITY_VERTEX_OUTPUT_STEREO
            };

            colorBlend_v2f colorBlendVert(colorBlend_appdata v)
            {
                colorBlend_v2f o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_OUTPUT(colorBlend_v2f, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.pos = UnityObjectToClipPos(v.vertex);
                o.uv = TRANSFORM_TEX(v.texcoord, _MainTex);
                o.normalWS = UnityObjectToWorldNormal(v.normal);
                o.posWS = mul(unity_ObjectToWorld, v.vertex).xyz;
                o.color = v.color;
                UNITY_TRANSFER_FOG(o, o.pos);
                return o;
            }

            // Export converts non-finite source curve tangents into a finite
            // stepped flag (1.0 in z/w). Materials and this shader only ever see
            // finite numbers; the flag test is a simple finite threshold.
            bool CharaKeyHasSteppedTangents(float4 p)
            {
                return abs(p.z) > 0.5 || abs(p.w) > 0.5;
            }

            half CharaCurveSegment(float t, float xa, half va, float4 pa, float xb, half vb, float4 pb)
            {
                // Stepped/hold key: hold previous value until next key time, then jump.
                // This preserves Kirarin Holiday stepped keys instead of smoothing them.
                if (CharaKeyHasSteppedTangents(pa) || CharaKeyHasSteppedTangents(pb))
                    return (t < xb) ? va : vb;
                // Finite tangent pairs observed are zero; exact Hermite math is UNKNOWN,
                // so fall back to conservative linear segment interpolation.
                return lerp(va, vb, (half)saturate((t - xa) / max(xb - xa, 1e-4)));
            }

            half CharaEvalColorCurve(float t, float4 p1, float4 p2, float4 p3, float4 p4, float4 p5, float cnt)
            {
                t = saturate(t);
                float x1 = saturate(p1.r), x2 = saturate(p2.r), x3 = saturate(p3.r), x4 = saturate(p4.r);
                half v = (half)clamp(p1.g, -2.0, 2.0);
                if (cnt >= 2.0)
                    v = CharaCurveSegment(t, x1, v, p1, x2, (half)clamp(p2.g, -2.0, 2.0), p2);
                if (cnt >= 3.0)
                    v = CharaCurveSegment(t, x2, v, p2, x3, (half)clamp(p3.g, -2.0, 2.0), p3);
                if (cnt >= 4.0)
                    v = CharaCurveSegment(t, x3, v, p3, x4, (half)clamp(p4.g, -2.0, 2.0), p4);
                if (cnt >= 5.0)
                    v = CharaCurveSegment(t, x4, v, p4, 1.0, (half)clamp(p5.g, -2.0, 2.0), p5);
                return v;
            }

            fixed4 colorBlendFrag(colorBlend_v2f i) : SV_Target
            {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                fixed4 mainTex = tex2D(_MainTex, i.uv);
                fixed4 controlMap = tex2D(_ControlMap, i.uv);
                float3 lightDir = CharaLightDir();
                float3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);
                half3 col = CharaToonShade(mainTex.rgb, i.normalWS, lightDir, viewDir);
                if (_bRich > 0.5)
                {
                    col += CharaRimTerm(i.normalWS, viewDir, saturate(_RimRate));
                }

                // INFERRED control-map mask; source _ControlMap default is black.
                half mask = 1.0;
                if (_bMasking > 0.5)
                    mask = saturate(dot(controlMap.rgb, half3(0.3333, 0.3333, 0.3333)));

                // INFERRED time-based color curve blended additively/multiplicatively.
                float clrT = frac((_Time.y + _clrPrgOffset) / max(_clrSec, 0.001));
                half clrCurve = saturate(CharaEvalColorCurve(clrT, _clrCurvePt1, _clrCurvePt2, _clrCurvePt3,
                                                             _clrCurvePt4, _clrCurvePt5, _clrCurveCnt));
                half3 clrTint = lerp(_clrStart.rgb, _clrEnd.rgb, clrCurve);
                half additiveMode = step(0.5, _blendMode);
                #ifdef _BLENDMODE_MULTIPLY
                    additiveMode = 1.0;
                #endif
                half3 additiveTint = clrTint * 0.5;
                half3 multiplyTint = lerp(half3(1.0, 1.0, 1.0), saturate(clrTint), 0.5);
                half3 blended = lerp(col + additiveTint, col * multiplyTint, additiveMode);
                col = lerp(col, blended, mask);

                // INFERRED time-based luminous curve; use finite .rg curve points only.
                float lumT = frac((_Time.y + _lumPrgOffset) / max(_lumSec, 0.001));
                half lumCurve = saturate(CharaEvalColorCurve(lumT, _lumCurvePt1, _lumCurvePt2, _lumCurvePt3,
                                                             _lumCurvePt4, _lumCurvePt5, _lumCurveCnt));
                half lumOn = saturate(_bLuminous);
                #ifdef ENABLE_LUMINOUS
                    lumOn = 1.0;
                #endif
                half3 luminous = (mainTex.rgb * 0.25 + _EmissionColor.rgb) * lumCurve * lumOn * mask;
                col += luminous;

                fixed4 outCol = fixed4(saturate(col), 1.0);
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }
    }
    Fallback "Cygames/3DLive/Chara/CharaDefaultNoOutLine"
}
