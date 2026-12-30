// APPROVED APPROXIMATE TEMPLATE — installed as
// tools/character_pipeline/templates/shaders/Cygames_CharaTexScroll.shader
// in character_neutral_v7 (extending approved character_neutral_v6 only).
// STATUS: APPROXIMATE — neutral reconstruction of Cygames/3DLive/Chara/CharaTexScroll
// Target: Unity 2022.3.22f1, Built-in Render Pipeline.
// NOT original proprietary source; authored from parsed ShaderLab metadata,
// material data, decoded mesh UVs and exported textures. NOT COMPILED/TESTED in Unity.
//
// MESH / UV EVIDENCE (CONFIRMED by decoded base+HQ M_Body source data):
// - Material slot 0 on SkinnedMeshRenderer M_Body maps to submesh 0 only:
//   mt_body1107_scroll (base) / mt_body1107_scroll_hq (HQ), 160 triangles,
//   global triangle indices 0..159, index buffer [0..479] bytes [0..959],
//   vertex indices 0..161 (base) / 0..193 (HQ).
// - Submesh 0 UV0 occupies a narrow bottom atlas strip:
//   u 0.00945..0.99109 (full width), v 0.00391..0.06205 (about 60 px high on
//   1024 texture; bbox area ~5.7%). Texture content there is a horizontally
//   repeating star/border trim; pixels above v~0.062 are unrelated atlas art.
// - Other body submeshes (5991/6015 tris and 862 tris) use other materials.
// REVISION: scroll/pendulum offsets are confined to horizontal U motion with
// wrap (frac) inside the authored V band; V is never offset, so sampling cannot
// bleed into atlas art outside the strip. Material direction is X and appendLayer
// is None (_SpecTex unset), matching this revision. Y-direction/pendulum-V exact
// source math remains UNKNOWN and is intentionally not applied outside the band.
//
// CONFIRMED (parsed source metadata):
// - Shader name Cygames/3DLive/Chara/CharaTexScroll; canonical 22-property form
//   (all 3 parser occurrences identical); custom editor empty; fallback
//   Cygames/3DLive/Chara/CharaDefaultNoOutLine; 2 parsed passes (Main +
//   ShadowCaster); baked; no non-modifiable textures.
// - SubShader tags Chara=MyShadow, Mirror=Chara, QUEUE=Geometry-1,
//   RenderType=Opaque; LOD 0; Main opaque state Blend One Zero, ZWrite On,
//   ZTest LEqual, Cull Back, Offset 0,0, ZClip On, AlphaToMask Off, ColorMask
//   RGBA; stencil Ref _StencilValue (material 127), Comp default 8 Always, Pass
//   default 2 Replace, Fail/ZFail Keep, masks 255. ShadowCaster LIGHTMODE=
//   SHADOWCASTER, Blend One Zero, Offset 1,1, stencil Comp Always/Pass Keep/Ref 0.
// - 2 material occurrences (Abe Nana / Twilight Usamin base + HQ); only
//   _MainTex set/resolved (scale 1,1 offset 0,0); _SpecTex unset/default black;
//   material keywords APPENDLAYER_NONE DIRECTION_X ENABLE_LUMINOUS
//   _TEXTUREPACK_ORIGINAL; base material also serializes extra CharaTexAnim-like
//   frame/track fields (preserved as compatibility properties).
// STRONGLY INFERRED / APPROXIMATED:
// - _MainTex is scrolled in UV space. scrollInfo/scrollSpeed (60,60,60,60),
//   direction (KeywordEnum X,Y; material X), appendLayer (KeywordEnum None,R,RG,
//   RGB; material None), _scroll/_pendulum/_power, pendulumInfo/pendulumSpeed,
//   powerInfo/powerInfo and _SpecTex supply scroll/pendulum/append-layer controls.
// - _bLuminous/ENABLE_LUMINOUS with _texAnimLuminousColor/_EmissionColor supplies
//   a conservative bounded luminous term; _isRich/ENABLE_RICH optionally adds
//   neutral rim shading. _UseFaceTex/_TexturePack/_RenderingOrder are preserved.
// - Single-pass stereo/instancing macros are an implementation approximation
//   (source metadata reports no instancing variant).
// UNKNOWN / UNSUPPORTED:
// - Exact UV scroll/pendulum equations and coordinate order of scrollInfo/
//   scrollSpeed/pendulumInfo/pendulumSpeed, append-layer channel composition,
//   _SpecTex semantics when unset/default black, _isRich/_UseFaceTex/_TexturePack/
//   _RenderingOrder, material keyword prefix mapping (APPENDLAYER_NONE/
//   DIRECTION_X/_TEXTUREPACK_ORIGINAL vs parsed pass keyword table), keyboard/
//   editor behavior, HDR/bloom dependency, visual appearance.
// - Unity compile/render/stereo/visual checks are NOT_TESTED.
Shader "Cygames/3DLive/Chara/CharaTexScroll"
{
    Properties
    {
        [Toggle] _UseFaceTex ("UseFaceTex", Float) = 0
        [KeywordEnum(Original, Accessory, Head, Object, Body)] _TexturePack ("TexturePack", Float) = 0
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        [Toggle(ENABLE_LUMINOUS)] _bLuminous ("Enable Luminous", Float) = 1
        [Toggle(ENABLE_RICH)] _isRich ("Rich", Float) = 0
        [KeywordEnum(X, Y)] direction ("Direction", Float) = 0
        [KeywordEnum(None, R, RG, RGB)] appendLayer ("Append layer", Float) = 0
        scrollInfo ("■ Scroll", Vector) = (0,0,0,0)
        scrollSpeed ("Scroll speed", Vector) = (60,60,60,60)
        pendulumInfo ("■ Pendulum", Vector) = (0,0,0,0)
        pendulumSpeed ("Pendulum speed", Vector) = (60,60,60,60)
        powerInfo ("Power", Color) = (1,1,1,1)
        _MainTex ("Texture", 2D) = "white" {}
        _SpecTex ("SpecTex", 2D) = "black" {}
        [HideInInspector] _scroll ("_Scroll", Vector) = (0,0,0,0)
        [HideInInspector] _pendulum ("_Pendulum", Vector) = (0,0,0,0)
        [HideInInspector] _power ("_Power", Vector) = (1,1,1,1)
        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,0)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,0)
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 127
        [HideInInspector] _StencilComparison ("_StencilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StancilPassOperation", Float) = 2

        // Source-serialized compatibility properties (30 beyond canonical 22).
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
        [HideInInspector] _frameOption ("_frameOption", Color) = (0,0,0,0)
        [HideInInspector] _texAnimLuminousColor ("_texAnimLuminousColor", Color) = (1,1,1,0)
        [HideInInspector] frameInfo ("frameInfo", Color) = (0,0,0,0)
        [HideInInspector] frequency ("frequency", Float) = 1
        [HideInInspector] luminousSwitch ("luminousSwitch", Float) = 0
        [HideInInspector] track0 ("track0", Color) = (1,1,0,0)
        [HideInInspector] track1 ("track1", Color) = (1,1,1,0)
        [HideInInspector] track2 ("track2", Color) = (1,1,1,0)
        [HideInInspector] track3 ("track3", Color) = (1,1,1,0)
        [HideInInspector] track4 ("track4", Color) = (1,1,1,0)
        [HideInInspector] trackCount ("trackCount", Float) = 0
        [HideInInspector] useTrack ("useTrack", Float) = 0
        // Neutral helper compatibility defaults (not source-serialized).
        [HideInInspector] _CharaColor ("_CharaColor", Color) = (1,1,1,1)
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
        [HideInInspector] _RimColor ("_RimColor", Color) = (1,1,1,1)
        [HideInInspector] _RimColorMulti ("_RimColorMulti", Color) = (1,1,1,1)
        [HideInInspector] _RimPower ("_RimPower", Range(1,16)) = 4
        [HideInInspector] _RimRate ("_RimRate", Range(0,2)) = 0.5
        [HideInInspector] _RimShadow ("_RimShadow", Range(0,2)) = 0
        [HideInInspector] _RimNormalAdjust ("_RimNormalAdjust", Range(-2,2)) = 0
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
            Tags { "Chara"="MyShadow" "Mirror"="Chara" "QUEUE"="Geometry-1" "RenderType"="Opaque" "LightMode"="ForwardBase" }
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
            #pragma vertex scrollVert
            #pragma fragment scrollFrag
            #pragma target 3.5
            #pragma multi_compile_fog
            #pragma multi_compile_instancing
            #pragma shader_feature_local ENABLE_LUMINOUS
            #pragma shader_feature_local ENABLE_RICH
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #pragma shader_feature_local ENABLE_SELF_SHADOW
            #pragma shader_feature_local TRANSPARENCY INVERSE_TRANSPARENCY
            #pragma shader_feature_local ENABLE_LAYER_R ENABLE_LAYER_RG ENABLE_LAYER_RGB
            #pragma shader_feature_local SCROLL_X SCROLL_Y
            #pragma shader_feature_local APPENDLAYER_NONE
            #pragma shader_feature_local DIRECTION_X
            #pragma shader_feature_local _TEXTUREPACK_ORIGINAL
            #include "CharacterCommon.cginc"

            // Only properties not already declared by CharacterCommon.cginc.
            float _isRich;
            float appendLayer;
            float direction;
            float4 scrollInfo;
            float4 scrollSpeed;
            float4 pendulumInfo;
            float4 pendulumSpeed;
            fixed4 powerInfo;
            float4 _scroll;
            float4 _pendulum;
            float4 _power;
            float _bLuminous;
            fixed4 _texAnimLuminousColor;

            struct scroll_appdata
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                float4 texcoord : TEXCOORD0;
                fixed4 color : COLOR;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct scroll_v2f
            {
                float4 pos : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                float3 posWS : TEXCOORD2;
                fixed4 color : COLOR;
                UNITY_FOG_COORDS(3)
                UNITY_VERTEX_OUTPUT_STEREO
            };

            scroll_v2f scrollVert(scroll_appdata v)
            {
                scroll_v2f o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_OUTPUT(scroll_v2f, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.pos = UnityObjectToClipPos(v.vertex);
                o.uv = TRANSFORM_TEX(v.texcoord, _MainTex);
                o.normalWS = UnityObjectToWorldNormal(v.normal);
                o.posWS = mul(unity_ObjectToWorld, v.vertex).xyz;
                o.color = v.color;
                UNITY_TRANSFER_FOG(o, o.pos);
                return o;
            }

            fixed4 scrollFrag(scroll_v2f i) : SV_Target
            {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                // REVISED UV animation: only horizontal U offset inside the authored
                // bottom strip. V is kept unchanged so movement never samples atlas
                // art above v~0.062 (no vertical scroll/pendulum bleed). frac() wraps
                // horizontally within the repeating trim. Source materials use
                // direction=X, scrollSpeed=60, scrollInfo=(0,0,0,-0.5),
                // pendulumSpeed=60, pendulumInfo=0, appendLayer=None; component
                // semantics beyond the observed X case remain UNKNOWN.
                float scrollU = _Time.y * max(abs(scrollSpeed.x), 0.0) * 0.001
                              + scrollInfo.x * 0.01 + _scroll.x;
                float pendulumU = sin(_Time.y * max(abs(pendulumSpeed.x), 0.0) * 0.01) * 0.02
                                + _pendulum.x * 0.01 + pendulumInfo.x * 0.01;
                float2 bandUV = float2(frac(i.uv.x + scrollU + pendulumU), i.uv.y);
                fixed4 mainTex = tex2D(_MainTex, bandUV);

                float3 lightDir = CharaLightDir();
                float3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);
                half3 col = CharaToonShade(mainTex.rgb, i.normalWS, lightDir, viewDir);
                if (_isRich > 0.5)
                {
                    col += CharaRimTerm(i.normalWS, viewDir, 0.5);
                }

                // INFERRED append layer using _SpecTex (default black / unset): None=0,
                // R=1, RG=2, RGB=3. Material source has appendLayer=0.
                fixed4 specTex = tex2D(_SpecTex, bandUV);
                half3 appendRGB = specTex.rgb;
                if (appendLayer < 0.5)
                    appendRGB = half3(0.0, 0.0, 0.0);
                else if (appendLayer < 1.5)
                    appendRGB *= half3(1.0, 0.0, 0.0);
                else if (appendLayer < 2.5)
                    appendRGB *= half3(1.0, 1.0, 0.0);
                col += appendRGB * 0.5;

                // INFERRED bounded luminous term; _power/_powerInfo are preserved
                // tint controls (material values 1,1,1,1).
                half lumOn = saturate(_bLuminous);
                #ifdef ENABLE_LUMINOUS
                    lumOn = 1.0;
                #endif
                half3 luminous = mainTex.rgb * _texAnimLuminousColor.rgb
                               * saturate(_power.rgb * powerInfo.rgb) * lumOn * 0.25;
                col += luminous;

                fixed4 outCol = fixed4(saturate(col), 1.0);
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }

        Pass
        {
            Name "ShadowCaster"
            Tags { "Chara"="MyShadow" "LIGHTMODE"="SHADOWCASTER" "Mirror"="Chara" "QUEUE"="Geometry-1" "RenderType"="Opaque" }
            Cull Back
            ZWrite On
            ZTest LEqual
            ZClip On
            Offset 1, 1
            Blend One Zero
            ColorMask RGBA
            AlphaToMask Off
            Stencil
            {
                Ref 0
                Comp Always
                Pass Keep
                Fail Keep
                ZFail Keep
            }

            CGPROGRAM
            #pragma vertex vertShadow
            #pragma fragment fragShadow
            #pragma target 3.5
            #pragma multi_compile_instancing
            #pragma multi_compile_shadowcaster
            #include "UnityCG.cginc"

            struct scroll_shadow_appdata
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct v2f_shadow
            {
                V2F_SHADOW_CASTER;
            };

            v2f_shadow vertShadow(scroll_shadow_appdata v)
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
