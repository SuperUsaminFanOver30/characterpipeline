// STATUS: APPROXIMATE — shared neutral template reconstruction of Cygames/3DLive/Chara/CharaTexFlake
// Target: Unity 2022.3.22f1, Built-in Render Pipeline.
// NOT original proprietary source; authored from parsed ShaderLab metadata and
// material data. NOT COMPILED/TESTED in Unity Editor in this container.
//
// CONFIRMED (parsed source metadata):
// - Shader name Cygames/3DLive/Chara/CharaTexFlake; embedded 22 / shared 24 declared
//   properties; fallback Cygames/3DLive/Chara/CharaDefaultNoOutLine; tags
//   Chara=MyShadow, Mirror=Chara, Queue=Geometry-1, RenderType=Opaque; 2 parsed
//   passes (Main + ShadowCaster).
// - Main opaque state: Blend One Zero, ZWrite On, ZTest LEqual, Cull Back;
//   stencil _StencilValue/_StencilComparison/_StencilPassOperation with effective
//   defaults Ref 127 / Comp Always (8) / Pass Replace (2); shadow caster state
//   Blend One Zero, ZWrite On, ZTest LEqual, Cull Back, Offset 1,1, stencil
//   Comp Always / Pass Keep.
// - Material mt_body3102_lum_hq serialized values and keywords are preserved in
//   the generated .mat: ENABLE_LUMINOUS ENABLE_RICH _LUMSCROLL_SCROLL_Y
//   _TEXTUREPACK_ORIGINAL; _MainTex/_SpecTex ("Flake Texture")/_ControlMap bindings.
// - Source material floats include _StencilValue 127, _flakeDecrease 0.22,
//   _flakeIntensity 1.7, _flakePower 2, _RimPower 3, _RimRate 1, _EnvBias 1.5,
//   _bLuminous 1, _bRich 1; colors include _flakeColor (0.572549, 0.784314,
//   0.784314, 0), _Color (1,1,1,1), _RimColor/_RimColorMulti/_lumBaseColor/
//   _lumChGColor (1,1,1,1), _HeightLightColor/_EmissionColor (0,0,0,0).
// STRONGLY INFERRED / APPROXIMATED:
// - _SpecTex samples a flake highlight pattern; _flakeColor/_flakeIntensity/
//   _flakePower/_flakeDecrease shape a separate bounded additive flake term.
//   _ControlMap masking is INFERRED (channel meaning is unverified); a
//   conservative max-RGB mask is applied only to the separate flake term.
// - Base toon shading reuses the neutral CharacterCommon approximation. Luminous
//   term follows the conservative CharaTexLuminous approximation (G-channel of
//   _MainTex weighted by _lumChGColor/_lumBaseColor/_lumRange/_lumHighLight/scroll).
// - _bRich selects an optional neutral rim term.
// UNKNOWN / UNSUPPORTED:
// - Exact original compiled math, _ControlMap channel/UV semantics, flake/luminous
//   formulas, legacy/undeclared property binding, outline/rim/env/heightlight
//   interactions, HDR/bloom dependency, appearance.
// - Static single-pass stereo macros are included; Unity/D3D11 compilation and
//   stereo rendering are NOT_TESTED. See research/chara_tex_flake/D3D_STATIC_REVIEW.md.
Shader "Cygames/3DLive/Chara/CharaTexFlake"
{
    Properties
    {
        [KeywordEnum(Original, Accessory, Head, Object, Body)] _TexturePack ("TexturePack", Float) = 0
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        _MainTex ("Diffuse Texture", 2D) = "white" {}
        _SpecTex ("Flake Texture", 2D) = "white" {}
        _ControlMap ("Control Map", 2D) = "white" {}
        [Toggle(ENABLE_LUMINOUS)] _bLuminous ("Enable Luminous", Float) = 1

        _RimNormalAdjust ("_RimNormalAdjust", Range(-2,2)) = 0
        _RimPower ("_RimPower", Range(1,16)) = 4
        _RimRate ("_RimRate", Range(0,2)) = 0.5
        _RimColor ("_RimColor", Color) = (1,1,1,1)
        _RimShadow ("_RimShadow", Range(0,2)) = 0
        _RimColorMulti ("_RimColorMulti", Color) = (1,1,1,1)
        _EnvRate ("_EnvRate", Range(0,1)) = 0.5
        _EnvBias ("_EnvBias", Range(0,8)) = 1

        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,0)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,0)

        _flakeDecrease ("Flake Decrease", Range(0,1)) = 0
        _flakeColor ("Flake color", Color) = (1,1,1,0)
        _flakeIntensity ("* Flake intensity", Range(0,2)) = 1
        _flakePower ("* Flake Power", Range(2,5)) = 2
        [HideInInspector] _calcedColor ("Cacled color", Color) = (1,1,1,0)

        // Confirmed effective stencil state: Ref 127 (default/source material),
        // Comp Always (8), Pass Replace (2), Fail/ZFail Keep.
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 127
        [HideInInspector] _StencilComparison ("_StencilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StancilPassOperation", Float) = 2

        // Material-serialized properties not declared by the parsed shader property
        // list; preserved as hidden compatibility fields so source values bind.
        [HideInInspector] _bRich ("_bRich", Float) = 1
        [HideInInspector] _Color ("Tint", Color) = (1,1,1,1)
        [HideInInspector] _EmissionColor ("Emission", Color) = (0,0,0,0)
        [HideInInspector] _CharaColor ("_CharaColor", Color) = (1,1,1,1)
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
        [HideInInspector] _lumBaseColor ("Base color", Color) = (1,1,1,1)
        [HideInInspector] _lumChGColor ("ChannelG color", Color) = (1,1,1,1)
        [HideInInspector] _lumRange ("Range", Float) = 0.5
        [HideInInspector] _lumHighLight ("High light", Float) = 0
        [HideInInspector] _lumScroll ("Scroll axis", Float) = 0
        [HideInInspector] _lumScrRev ("Scroll reverse", Float) = 0
        [HideInInspector] _lumScrSpd ("Scroll speed", Float) = 1
        [HideInInspector] _lumCurveCtrlPtCnt ("Curve control point count", Float) = 2
        [HideInInspector] _lumCurveCtrlPt1 ("Curve control point", Vector) = (0,0,0,0)
        [HideInInspector] _lumCurveCtrlPt2 ("Curve control point", Vector) = (1,1,0,0)
        [HideInInspector] _lumCurveCtrlPt3 ("Curve control point", Vector) = (0,0,0,0)
        [HideInInspector] _lumCurveCtrlPt4 ("Curve control point", Vector) = (0,0,0,0)
        [HideInInspector] _lumScrPos ("Scroll position", Float) = 0
        [HideInInspector] _outlineParam ("Outline Param", Vector) = (0.7,0.65,0,0)
        [HideInInspector] _outlineZOffset ("Outline Z Offset", Float) = 0.0015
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
        [HideInInspector] _UVSec ("_UVSec", Float) = 0
        [HideInInspector] _ZWrite ("_ZWrite", Float) = 1
    }

    SubShader
    {
        Tags { "Chara"="MyShadow" "Mirror"="Chara" "Queue"="Geometry-1" "RenderType"="Opaque" }
        LOD 0

        Pass
        {
            Name "Main"
            Tags { "Chara"="MyShadow" "Mirror"="Chara" "Queue"="Geometry-1" "RenderType"="Opaque" "LightMode"="ForwardBase" }
            Cull Back
            ZWrite On
            ZTest LEqual
            Blend One Zero
            Stencil
            {
                Ref [_StencilValue]
                Comp [_StencilComparison]
                Pass [_StencilPassOperation]
                Fail Keep
                ZFail Keep
            }

            CGPROGRAM
            #pragma vertex flakeVert
            #pragma fragment flakeFrag
            #pragma target 3.5
            #pragma multi_compile_fog
            #pragma multi_compile_instancing
            #pragma shader_feature_local ENABLE_LUMINOUS
            #pragma shader_feature_local ENABLE_RICH
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #pragma shader_feature_local ENABLE_SELF_SHADOW
            #pragma shader_feature_local TRANSPARENCY INVERSE_TRANSPARENCY
            #pragma shader_feature_local _LUMSCROLL_SCROLL_Y
            #pragma shader_feature_local _TEXTUREPACK_ORIGINAL
            #include "CharacterCommon.cginc"

            float _bLuminous;
            float _bRich;
            fixed4 _flakeColor;
            float _flakeDecrease;
            float _flakeIntensity;
            float _flakePower;
            fixed4 _lumBaseColor;
            fixed4 _lumChGColor;
            float _lumRange;
            float _lumHighLight;
            float _lumScroll;
            float _lumScrRev;
            float _lumScrSpd;
            float _lumScrPos;
            float _lumCurveCtrlPtCnt;
            float4 _lumCurveCtrlPt1;
            float4 _lumCurveCtrlPt2;
            float4 _lumCurveCtrlPt3;
            float4 _lumCurveCtrlPt4;
            fixed4 _RimColor;
            fixed4 _RimColorMulti;
            float _RimPower;
            float _RimRate;
            float _RimShadow;
            float _RimNormalAdjust;
            float _EnvRate;
            float _EnvBias;

            struct flake_appdata
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                float4 texcoord : TEXCOORD0;
                fixed4 color : COLOR;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct flake_v2f
            {
                float4 pos : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                float3 posWS : TEXCOORD2;
                fixed4 color : COLOR;
                UNITY_FOG_COORDS(3)
                UNITY_VERTEX_OUTPUT_STEREO
            };

            flake_v2f flakeVert(flake_appdata v)
            {
                flake_v2f o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_OUTPUT(flake_v2f, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.pos = UnityObjectToClipPos(v.vertex);
                o.uv = TRANSFORM_TEX(v.texcoord, _MainTex);
                o.normalWS = UnityObjectToWorldNormal(v.normal);
                o.posWS = mul(unity_ObjectToWorld, v.vertex).xyz;
                o.color = v.color;
                UNITY_TRANSFER_FOG(o, o.pos);
                return o;
            }

            fixed4 flakeFrag(flake_v2f i) : SV_Target
            {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                fixed4 mainTex = tex2D(_MainTex, i.uv);
                float3 lightDir = CharaLightDir();
                float3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);

                // Base toon approximation (shared neutral helper supplies _Color/_CharaColor once).
                half3 col = CharaToonShade(mainTex.rgb, i.normalWS, lightDir, viewDir);
                if (_bRich > 0.5)
                {
                    col += CharaRimTerm(i.normalWS, viewDir, saturate(_RimRate));
                }

                // Approximate luminous term (same conservative status as CharaTexLuminous):
                // source properties/keywords preserved; exact proprietary math UNKNOWN.
                float lumEnabled = _bLuminous;
                #ifdef ENABLE_LUMINOUS
                    lumEnabled = 1.0;
                #endif
                #ifndef ENABLE_LUMINOUS
                    if (_bLuminous < 0.5) lumEnabled = 0.0;
                #endif
                float axisX = step(0.5, _lumScroll);
                #if defined(_LUMSCROLL_SCROLL_Y)
                    axisX = 0.0;
                #endif
                float rev = lerp(1.0, -1.0, saturate(_lumScrRev));
                float scroll = _Time.y * _lumScrSpd * rev + _lumScrPos;
                float2 lumUV = i.uv + lerp(float2(0.0, scroll), float2(scroll, 0.0), axisX);
                fixed4 lumTex = tex2D(_MainTex, lumUV);
                half3 luminous = lumTex.g * _lumChGColor.rgb * _lumBaseColor.rgb
                                 * saturate(_lumRange * 0.25) * saturate(_lumHighLight + 0.25) * saturate(lumEnabled);
                col += luminous;

                // Separate flake layer: INFERRED _ControlMap masking and approximate
                // _SpecTex/_flake* shaping. When _flakeIntensity is 0 the flake weight
                // is exactly 0, so base+luminous output is unchanged.
                // _ControlMap channel semantics are INFERRED; use a conservative max-RGB
                // mask only for this separate term.
                fixed4 controlMap = tex2D(_ControlMap, i.uv);
                half controlMask = saturate(max(controlMap.r, max(controlMap.g, controlMap.b)));
                fixed4 flakeTex = tex2D(_SpecTex, i.uv);
                half flakeLuma = dot(flakeTex.rgb, half3(0.299, 0.587, 0.114));
                half flakeShape = pow(max(saturate(flakeLuma - _flakeDecrease), 1e-5), max(_flakePower, 1.0));
                half flakeStrength = saturate(_flakeIntensity) * controlMask;
                half flakeWeight = min(flakeShape * flakeStrength, 0.35);
                half3 flakeTerm = saturate(_flakeColor.rgb) * flakeWeight;
                // Bound flake addition by remaining dark headroom so it cannot blow out
                // a dark base to solid white (additive cap <= 0.35; zero when col is white).
                half darkHeadroom = 1.0 - saturate(dot(saturate(col), half3(0.333, 0.333, 0.333)));
                col += flakeTerm * darkHeadroom;

                fixed4 outCol = fixed4(saturate(col), 1.0);
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }

        Pass
        {
            Name "ShadowCaster"
            Tags { "Chara"="MyShadow" "LIGHTMODE"="SHADOWCASTER" "Mirror"="Chara" "Queue"="Geometry-1" "RenderType"="Opaque" }
            Cull Back
            ZWrite On
            ZTest LEqual
            Offset 1, 1
            Stencil
            {
                Ref [_StencilValue]
                Comp Always
                Pass Keep
            }

            CGPROGRAM
            #pragma vertex vertShadow
            #pragma fragment fragShadow
            #pragma target 3.5
            #pragma multi_compile_instancing
            #pragma multi_compile_shadowcaster
            #include "UnityCG.cginc"

            struct flake_shadow_appdata
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct v2f_shadow
            {
                V2F_SHADOW_CASTER;
            };

            v2f_shadow vertShadow(flake_shadow_appdata v)
            {
                v2f_shadow o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                TRANSFER_SHADOW_CASTER_NORMALOFFSET(o)
                return o;
            }

            float4 fragShadow(v2f_shadow i) : SV_Target
            {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                SHADOW_CASTER_FRAGMENT(i)
            }
            ENDCG
        }
    }
    Fallback "Cygames/3DLive/Chara/CharaDefaultNoOutLine"
}
