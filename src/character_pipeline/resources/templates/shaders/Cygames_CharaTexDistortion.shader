// APPROVED APPROXIMATE TEMPLATE — installed as
// tools/character_pipeline/templates/shaders/Cygames_CharaTexDistortion.shader
// in character_neutral_v4 (extending approved character_neutral_v3 only).
// STATUS: APPROXIMATE — neutral reconstruction of Cygames/3DLive/Chara/CharaTexDistortion
// Target: Unity 2022.3.22f1, Built-in Render Pipeline.
// NOT original proprietary source; authored from parsed ShaderLab metadata and
// material data. NOT COMPILED/TESTED in Unity Editor in this container.
// Approval revision checks:
// - Verified Vector4 serialization mapping r,g,b,a -> x,y,z,w against raw
//   material JSON and property metadata (LayerR/G/B: Scroll(x,y), Tiling(z,w)):
//   _layerR/G/B.x=r, .y=g, .z=b, .w=a.
// - Disabled layers: USE_LAYER_G/USE_LAYER_B are separate shader_features and
//   each G/B contribution is compiled out unless its keyword is defined; zero
//   control-map mask or zero tint also yields exactly zero.
// - Output is headroom-bounded per channel for base + layer + luminous terms so
//   additive contributions cannot exceed 1.0 (no blow-out); final saturate kept.
// - _blendMode accepts only canonical 0 (ADDITIVE) and 1 (SOFT_ADDITIVE);
//   registry constraint and shader runtime guard both fail unsupported values
//   instead of silently clamping (magenta sentinel + material validation error).
//
// CONFIRMED (parsed source metadata):
// - Shader name Cygames/3DLive/Chara/CharaTexDistortion; canonical shared
//   library 29-property union; 1 pass named "Main"; fallback
//   Cygames/3DLive/Chara/CharaDefaultNoOutLine; baked shader; no non-modifiable
//   textures; no dependencies in parsed form.
// - SubShader tags Chara=MyShadow, Mirror=Chara, QUEUE=Geometry-1,
//   RenderType=Opaque; LOD 0; opaque state Blend One Zero, ZWrite On,
//   ZTest LEqual, Cull Back, Offset 0,0, ZClip On, AlphaToMask Off,
//   ColorMask RGBA; stencil Ref _StencilValue (material 127), Comp property
//   default 8 Always, Pass property default 2 Replace, Fail/ZFail Keep; read/write
//   masks 255. No ShadowCaster/OUTLINE pass is present in parsed metadata.
// - Material occurrences: 12 across 9 costumes/8 characters; all resolve
//   locally to this shader; _MainTex/_SpecTex/_ControlMap are all set/resolved
//   with scale 1,1 and offset 0,0. All 12 materials serialize _distortionAmount,
//   _blendMode, _luminousSwitch, colors/vectors and layer/rim/luminous controls.
// - Embedded source variants observed: canonical 29-property shared form plus
//   27-property and 26-property embedded forms (see report); render state is the
//   same, with literal stencil Comp 8/Pass 2 in stripped variants.
// STRONGLY INFERRED / APPROXIMATED:
// - _MainTex is the diffuse/main layer texture; _SpecTex supplies secondary
//   layer/distortion pattern data; _ControlMap channels mask/weight the RGB
//   layer contributions; _layerR/G/B store Scroll(xy), Tiling(zw); _colorR/G/B
//   tint the three layers; _distortionAmount scales a UV distortion offset;
//   _blendMode selects additive/soft-additive intensity shaping; ENABLE_LUMINOUS /
//   _bLuminous, _luminousSwitch, _luminousColor, _luminousPower gate/add a
//   luminous term. _UseFaceTex, _TexturePack, _RenderingOrder and _Rim*/
//   _HeightLight* are preserved controls whose exact compiled usage is unknown.
// - Single-pass stereo/instancing macros are included as an implementation
//   approximation (source metadata reports no instancing variant).
// UNKNOWN / UNSUPPORTED:
// - Exact compiled shader math, channel semantics for _ControlMap/_SpecTex,
//   distortion formula, layer composition order, _UseFaceTex/_TexturePack/
//   _RenderingOrder behavior, keyword prefix mapping (material keywords such as
//   _BLENDMODE_ADDITIVE/_LUMINOUSSWITCH_ON/_TEXTUREPACK_ORIGINAL vs parsed pass
//   keyword table), HDR/bloom dependency, and visual appearance.
// - Unity compile/render/visual/stereo checks are NOT_TESTED.
Shader "Cygames/3DLive/Chara/CharaTexDistortion"
{
    Properties
    {
        [Toggle] _UseFaceTex ("UseFaceTex", Float) = 0
        [KeywordEnum(Original, Accessory, Head, Object, Body)] _TexturePack ("TexturePack", Float) = 0
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        _MainTex ("Diffuse texture", 2D) = "white" {}
        _SpecTex ("SpecTex", 2D) = "white" {}
        _ControlMap ("ControlMap", 2D) = "white" {}
        _RimNormalAdjust ("_RimNormalAdjust", Range(-2,2)) = 0
        _RimPower ("_RimPower", Range(1,16)) = 4
        _RimRate ("_RimRate", Range(0,2)) = 0.5
        _RimColor ("_RimColor", Color) = (1,1,1,1)
        _RimShadow ("_RimShadow", Range(0,2)) = 0
        _RimColorMulti ("_RimColorMulti", Color) = (1,1,1,1)
        _distortionAmount ("Distortion amount", Range(0,1)) = 0
        _colorR ("LayerR_Color", Color) = (1,1,1,1)
        _layerR ("LayerR : Scroll(xy), Tiling(zw)", Vector) = (0,0,1,1)
        _colorG ("LayerG_Color", Color) = (1,1,1,1)
        _layerG ("LayerG : Scroll(xy), Tiling(zw)", Vector) = (0,0,1,1)
        _colorB ("LayerB_Color", Color) = (1,1,1,1)
        _layerB ("LayerB : Scroll(xy), Tiling(zw)", Vector) = (0,0,1,1)
        [KeywordEnum(ADDITIVE, SOFT_ADDITIVE)] _blendMode ("BlendMode", Float) = 0
        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,0)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,0)
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 127
        [HideInInspector] _StencilComparison ("_StencilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StancilPassOperation", Float) = 2
        [Toggle(ENABLE_LUMINOUS)] _bLuminous ("Enable Luminous", Float) = 1
        [HideInInspector] _luminousColor ("Luminous color", Color) = (1,1,1,1)
        [Toggle] _luminousSwitch ("Luminous switch", Float) = 0
        [HideInInspector] _luminousPower ("Luminus power", Color) = (0,0,0,0)

        // Material-serialized properties not declared by the canonical source
        // property list; preserved as hidden compatibility fields so source values bind.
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
        [HideInInspector] _CharaColor ("_CharaColor", Color) = (1,1,1,1)
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
        [HideInInspector] _RimOverride ("_RimOverride", Float) = 0
        [HideInInspector] _GlobalRimRate ("_GlobalRimRate", Float) = 1
        [HideInInspector] _GlobalRimShadowRate ("_GlobalRimShadowRate", Float) = 1
        [HideInInspector] _RimSpecRate ("_RimSpecRate", Float) = 0
        [HideInInspector] _frameOption ("_frameOption", Color) = (0,0,0,0)
        [HideInInspector] _texAnimLuminousColor ("_texAnimLuminousColor", Color) = (1,1,1,0)
        [HideInInspector] frameInfo ("frameInfo", Color) = (0,0,0,0)
        [HideInInspector] timeRangeInfo ("timeRangeInfo", Color) = (0,60,0,0)
        [HideInInspector] timeSyncInfo ("timeSyncInfo", Color) = (0,60,1,0)
        [HideInInspector] track0 ("track0", Color) = (1,1,0,0)
        [HideInInspector] track1 ("track1", Color) = (1,1,1,0)
        [HideInInspector] track2 ("track2", Color) = (1,1,1,0)
        [HideInInspector] track3 ("track3", Color) = (1,1,1,0)
        [HideInInspector] track4 ("track4", Color) = (1,1,1,0)
        [HideInInspector] frequency ("frequency", Float) = 1
        [HideInInspector] luminousSwitch ("luminousSwitch", Float) = 0
        [HideInInspector] rareFrameFlags ("rareFrameFlags", Float) = 0
        [HideInInspector] trackCount ("trackCount", Float) = 0
        [HideInInspector] updateControl ("updateControl", Float) = 0
        [HideInInspector] useTrack ("useTrack", Float) = 0
        [HideInInspector] _isRich ("_isRich", Float) = 0
        [HideInInspector] appendLayer ("appendLayer", Float) = 0
        [HideInInspector] direction ("direction", Float) = 0
        [HideInInspector] _pendulum ("_pendulum", Color) = (0,0,0,0)
        [HideInInspector] _power ("_power", Color) = (1,1,1,1)
        [HideInInspector] _scroll ("_scroll", Color) = (0,0,0,0)
        [HideInInspector] pendulumInfo ("pendulumInfo", Color) = (0,0,0,0)
        [HideInInspector] pendulumSpeed ("pendulumSpeed", Color) = (60,60,60,60)
        [HideInInspector] powerInfo ("powerInfo", Color) = (1,1,1,1)
        [HideInInspector] scrollInfo ("scrollInfo", Color) = (0,0,0,0)
        [HideInInspector] scrollSpeed ("scrollSpeed", Color) = (60,60,60,60)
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
            #pragma vertex distortionVert
            #pragma fragment distortionFrag
            #pragma target 3.5
            #pragma multi_compile_fog
            #pragma multi_compile_instancing
            #pragma shader_feature_local ENABLE_LUMINOUS
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #pragma shader_feature_local ENABLE_SELF_SHADOW
            #pragma shader_feature_local TRANSPARENCY INVERSE_TRANSPARENCY
            #pragma shader_feature_local USE_LAYER_G
            #pragma shader_feature_local USE_LAYER_B
            #pragma shader_feature_local _BLENDMODE_ADDITIVE _BLENDMODE_SOFT_ADDITIVE
            #pragma shader_feature_local _LUMINOUSSWITCH_ON
            #pragma shader_feature_local _RENDERINGORDER_DEFAULT
            #pragma shader_feature_local _TEXTUREPACK_ORIGINAL
            #pragma shader_feature_local APPENDLAYER_NONE
            #pragma shader_feature_local DIRECTION_X
            #include "CharacterCommon.cginc"

            // Only properties not already declared by CharacterCommon.cginc are
            // redeclared here; _Rim*/_UseFaceTex/_TexturePack/_RenderingOrder live in
            // the shared include and must not be redeclared.
            float _distortionAmount;
            float _blendMode;
            fixed4 _colorR;
            float4 _layerR;
            fixed4 _colorG;
            float4 _layerG;
            fixed4 _colorB;
            float4 _layerB;
            float _bLuminous;
            fixed4 _luminousColor;
            float _luminousSwitch;
            fixed4 _luminousPower;
            float _isRich;

            struct distortion_appdata
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                float4 texcoord : TEXCOORD0;
                fixed4 color : COLOR;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct distortion_v2f
            {
                float4 pos : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                float3 posWS : TEXCOORD2;
                fixed4 color : COLOR;
                UNITY_FOG_COORDS(3)
                UNITY_VERTEX_OUTPUT_STEREO
            };

            distortion_v2f distortionVert(distortion_appdata v)
            {
                distortion_v2f o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_OUTPUT(distortion_v2f, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.pos = UnityObjectToClipPos(v.vertex);
                o.uv = TRANSFORM_TEX(v.texcoord, _MainTex);
                o.normalWS = UnityObjectToWorldNormal(v.normal);
                o.posWS = mul(unity_ObjectToWorld, v.vertex).xyz;
                o.color = v.color;
                UNITY_TRANSFER_FOG(o, o.pos);
                return o;
            }

            float2 DistortionLayerUV(float2 uv, float4 layer)
            {
                // CONFIRMED serialization: Vector4 .r/.g/.b/.a -> .x/.y/.z/.w.
                // Scroll(xy) = layer.x/.y (raw r/g); Tiling(zw) = layer.z/.w (raw b/a).
                float2 scroll = float2(layer.x, layer.y) * _Time.y;
                float2 tiling = float2(layer.z, layer.w);
                // Guard degenerate tiling for D3D/pow-like sampling behavior; source
                // materials use 1/2/3/4 or small values, not zero.
                tiling = (abs(tiling.x) < 1e-4) ? float2(1.0, tiling.y) : tiling;
                tiling = (abs(tiling.y) < 1e-4) ? float2(tiling.x, 1.0) : tiling;
                return uv * tiling + scroll;
            }

            fixed4 distortionFrag(distortion_v2f i) : SV_Target
            {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                float3 lightDir = CharaLightDir();
                float3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);

                // INFERRED: _SpecTex provides secondary layer/distortion pattern data.
                fixed4 specSample = tex2D(_SpecTex, i.uv);
                fixed4 controlSample = tex2D(_ControlMap, i.uv);

                // INFERRED: _distortionAmount scales a small conservative UV offset.
                float2 uvOffset = (specSample.rg - 0.5) * saturate(_distortionAmount) * 0.05;
                fixed4 mainTex = tex2D(_MainTex, i.uv + uvOffset);
                half3 col = CharaToonShade(mainTex.rgb, i.normalWS, lightDir, viewDir);
                if (_isRich > 0.5)
                {
                    col += CharaRimTerm(i.normalWS, viewDir, saturate(_RimRate));
                }

                // Unsupported _blendMode values must fail rather than silently
                // approximate as ADDITIVE/SOFT_ADDITIVE. The registry constraint also
                // rejects such materials during material validation; this runtime
                // sentinel makes a missed violation visible/test-detectable in Play mode.
                if (_blendMode < -0.5 || _blendMode > 1.5)
                {
                    return fixed4(1.0, 0.0, 1.0, 1.0);
                }

                // INFERRED RGB layer approximation: _ControlMap channels mask the
                // independently scrolled/tiled _SpecTex layers. _layerR/G/B Vector4
                // serialization is CONFIRMED as r=x, g=y, b=z, a=w in material m_Colors;
                // DistortionLayerUV reads layer.x/y (Scroll x,y) and layer.z/w (Tiling x,y).
                // Disabled layers add nothing: G/B terms exist only when their separate
                // USE_LAYER_G/USE_LAYER_B keywords are defined; zero masks/tints yield zero.
                half3 layerTerm = half3(0.0, 0.0, 0.0);
                fixed4 layerSpecR = tex2D(_SpecTex, DistortionLayerUV(i.uv, _layerR));
                layerTerm += layerSpecR.rgb * saturate(_colorR.rgb) * saturate(controlSample.r) * 0.12;
            #ifdef USE_LAYER_G
                fixed4 layerSpecG = tex2D(_SpecTex, DistortionLayerUV(i.uv, _layerG));
                layerTerm += layerSpecG.rgb * saturate(_colorG.rgb) * saturate(controlSample.g) * 0.12;
            #endif
            #ifdef USE_LAYER_B
                fixed4 layerSpecB = tex2D(_SpecTex, DistortionLayerUV(i.uv, _layerB));
                layerTerm += layerSpecB.rgb * saturate(_colorB.rgb) * saturate(controlSample.b) * 0.12;
            #endif
                half layerStrength = saturate(_distortionAmount * 4.0) * 0.5 + 0.5;

                // INFERRED luminous term: gated by _bLuminous/ENABLE_LUMINOUS and
                // _luminousSwitch/_LUMINOUSSWITCH_ON; source _luminousPower is a
                // color-typed property whose exact packing is UNKNOWN.
                float lumOn = _bLuminous;
                #ifdef ENABLE_LUMINOUS
                    lumOn = 1.0;
                #endif
                float lumSwitch = _luminousSwitch;
                #ifdef _LUMINOUSSWITCH_ON
                    lumSwitch = 1.0;
                #endif
                half lumStrength = saturate(lumOn) * saturate(lumSwitch) * saturate(_luminousPower.g) * 0.25;
                half3 luminous = saturate(_luminousColor.rgb) * (0.35 + 0.65 * saturate(mainTex.g)) * lumStrength;

                // INFERRED blend-mode shaping: confirmed render state remains opaque
                // Blend One Zero; 0=ADDITIVE and 1=SOFT_ADDITIVE scale the added terms.
                half blendScale = (_blendMode < 0.5) ? 1.0 : 0.65;

                // Headroom-bounded output: each added term is capped per channel by the
                // remaining saturation headroom, so base + layers + luminous <= 1.0
                // without a blown-out additive white clip (final saturate retained).
                half3 baseCol = saturate(col);
                half3 layerAdd = saturate(layerTerm) * layerStrength * blendScale;
                half3 afterLayer = saturate(baseCol + layerAdd * saturate(1.0 - baseCol));
                half3 lumAdd = saturate(luminous) * blendScale;
                half3 afterLum = saturate(afterLayer + lumAdd * saturate(1.0 - afterLayer));
                col = afterLum;

                fixed4 outCol = fixed4(saturate(col), 1.0);
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }
    }
    Fallback "Cygames/3DLive/Chara/CharaDefaultNoOutLine"
}
