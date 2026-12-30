// APPROVED APPROXIMATE TEMPLATE — installed as
// tools/character_pipeline/templates/shaders/Cygames_CharaTexAnim.shader
// in character_neutral_v5 (extending approved character_neutral_v4 only).
// STATUS: APPROXIMATE — neutral reconstruction of Cygames/3DLive/Chara/CharaTexAnim
// Target: Unity 2022.3.22f1, Built-in Render Pipeline.
// NOT original proprietary source; authored from parsed ShaderLab metadata,
// material data, exported textures and decoded mesh UVs. NOT COMPILED/TESTED in Unity.
//
// REVISION CHECKS (against exported textures and mesh UVs; see evidence.json):
// - ROW DIRECTION VERIFIED for the 7x3 sheet (Katagiri / Innocence☆Engine,
//   frameInfo=(40,-250,7,21)): frame index is row-major (row=floor(frame/cols)).
//   Rows progress DOWNWARD in PNG image space (+250 PNG px per row) which is
//   DECREASING Unity V; the signed frameInfo.y=-250 multiplied by +rowIndex gives
//   the correct negative V offset (row 0 -> PNG y 297.5..519; row 1 -> 547.5..769;
//   row 2/frame 20 -> 797.5..1019). Never take abs(frameInfo.y).
// - frameInfo = (frameWidthPx, frameHeightPxSigned, cols, maxFrames) is CONFIRMED
//   against textures/mesh UVs: Abe 125px stride x 8 cols (8 hearts strip);
//   Mika anim1 128px x 4 cols and anim2 192px x 4 cols (bottom atlas strips);
//   Sanae width 40px, signed height -250px, 7 cols, max 21 (7x3 blades; row
//   step downward in UV v = -250/texHeight); Ichinose static (0,0,1,1).
// - Animated submeshes use mesh UVs authored in frame 0; the revision adds the
//   frame offset to those UVs (uv + col*width/texWidth, row*height/texHeight)
//   instead of rescaling/remapping the whole UV. Static frameInfo max<=1 has
//   exactly zero offset. Only the animated material/submesh UV region shifts.
// - luminousSwitch is tested as a per-frame 32-bit bitmask indexed by frameIdx:
//   0=no frames, 1=frame0 only, 2097151 (0x1FFFFF)=all 21 frames for Katagiri
//   (maxFrames=21). Per-frame bit test replaces saturate(luminousSwitch).
//
// CONFIRMED (parsed source metadata):
// - Shader name Cygames/3DLive/Chara/CharaTexAnim; custom editor name
//   CharaTexAnimShaderGUI; canonical shared-library 26-property union; fallback
//   Cygames/3DLive/Chara/CharaDefaultNoOutLine; 2 parsed passes (Main +
//   ShadowCaster); baked shader; no non-modifiable textures.
// - SubShader tags Chara=MyShadow, Mirror=Chara, QUEUE=Geometry-1,
//   RenderType=Opaque; LOD 0. Main opaque state Blend One Zero, ZWrite On,
//   ZTest LEqual, Cull Back, Offset 0,0, ZClip On, AlphaToMask Off, ColorMask RGBA;
//   stencil Ref _StencilValue (material 127), Comp default 8 Always, Pass default
//   2 Replace, Fail/ZFail Keep, masks 255. ShadowCaster: LIGHTMODE=SHADOWCASTER,
//   Blend One Zero, ZWrite On, ZTest LEqual, Cull Back, Offset 1,1, stencil
//   Comp Always / Pass Keep / Ref 0, fogMode 0.
// - 14 material occurrences across 4 costumes/characters; only _MainTex binding
//   (14/14 set/resolved, scale 1,1, offset 0,0); no _SpecTex/_ControlMap.
// STRONGLY INFERRED / APPROXIMATED:
// - _MainTex is a texture atlas/frame sheet; frameInfo.z (cols) and frameInfo.w
//   (max frames) with frequency (Hz) select a flipbook frame; support materials
//   use cols=1/max=1 for a static texture. timeSyncInfo/timeRangeInfo/track0..4/
//   rareFrameFlags/_frameOption are preserved texture-animation controls.
// - _bLuminous/ENABLE_LUMINOUS, luminousSwitch, _texAnimLuminousColor gate/add
//   a conservative bounded luminous term. updateControl/useTrack/trackCount/
//   mode/_UseFaceTex/_TexturePack/_RenderingOrder are preserved controls whose
//   exact compiled behavior is UNKNOWN.
// - Single-pass stereo/instancing macros are an implementation approximation
//   (source metadata reports no instancing variant).
// UNKNOWN / UNSUPPORTED:
// - Exact original frame packing, frameInfo component ordering, track blending,
//   time sync/range math, luminous switch bitmask semantics, _UseFaceTex/
//   _TexturePack/_RenderingOrder, custom editor behavior, HDR/bloom dependency,
//   and visual appearance. Unity compile/render/stereo/visual checks NOT_TESTED.
Shader "Cygames/3DLive/Chara/CharaTexAnim"
{
    Properties
    {
        [Toggle] _UseFaceTex ("UseFaceTex", Float) = 0
        [KeywordEnum(Original, Accessory, Head, Object, Body)] _TexturePack ("TexturePack", Float) = 0
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        _MainTex ("Diffuse Texture", 2D) = "white" {}
        [HideInInspector] updateControl ("UpdateControl", Float) = 0
        [HideInInspector] frequency ("■ Frequency(Hz)", Range(1,120)) = 1
        [HideInInspector] timeSyncInfo ("■ TimeSync", Vector) = (0,60,1,0)
        [HideInInspector] timeRangeInfo ("■ TimeRange", Vector) = (0,60,0,0)
        [HideInInspector] frameInfo ("FrameInfo(width, height, cols, max)", Vector) = (0,0,0,0)
        [HideInInspector] useTrack ("Use track", Float) = 0
        [HideInInspector] trackCount ("Track count", Float) = 0
        [HideInInspector] track0 ("Track0", Vector) = (1,1,0,0)
        [HideInInspector] track1 ("Track1", Vector) = (1,1,1,0)
        [HideInInspector] track2 ("Track2", Vector) = (1,1,1,0)
        [HideInInspector] track3 ("Track3", Vector) = (1,1,1,0)
        [HideInInspector] track4 ("Track4", Vector) = (1,1,1,0)
        [Toggle(ENABLE_LUMINOUS)] _bLuminous ("Enable Luminous", Float) = 1
        [HideInInspector] luminousSwitch ("Luminous switch", Float) = 0
        [HideInInspector] _texAnimLuminousColor ("Luminous color", Color) = (1,1,1,0)
        [HideInInspector] rareFrameFlags ("Rare frame flags", Float) = 0
        [HideInInspector] _frameOption ("Frame option", Vector) = (0,0,0,0)
        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,0)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,0)
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 127
        [HideInInspector] _StencilComparison ("_StencilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StancilPassOperation", Float) = 2

        // Source-serialized compatibility properties (20 names beyond canonical 26).
        [HideInInspector] _BumpScale ("_BumpScale", Float) = 1
        [HideInInspector] _CharaColor ("_CharaColor", Color) = (1,1,1,1)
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
        [HideInInspector] mode ("MODE_FRAME/EMISSION compatibility", Float) = 0
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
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
            #pragma vertex animVert
            #pragma fragment animFrag
            #pragma target 3.5
            #pragma multi_compile_fog
            #pragma multi_compile_instancing
            #pragma shader_feature_local ENABLE_LUMINOUS
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #pragma shader_feature_local ENABLE_SELF_SHADOW
            #pragma shader_feature_local TRANSPARENCY INVERSE_TRANSPARENCY
            #pragma shader_feature_local MODE_FRAME
            #pragma shader_feature_local _EMISSION
            #pragma shader_feature_local _RENDERINGORDER_DEFAULT
            #pragma shader_feature_local _TEXTUREPACK_ORIGINAL
            #include "CharacterCommon.cginc"

            // Unity-provided texel size for frameInfo pixel strides.
            float4 _MainTex_TexelSize;

            // Only properties not already declared by CharacterCommon.cginc.
            float updateControl;
            float frequency;
            float4 timeSyncInfo;
            float4 timeRangeInfo;
            float4 frameInfo;
            float useTrack;
            float trackCount;
            float4 track0;
            float4 track1;
            float4 track2;
            float4 track3;
            float4 track4;
            float _bLuminous;
            float luminousSwitch;
            fixed4 _texAnimLuminousColor;
            float rareFrameFlags;
            float4 _frameOption;
            float mode;

            struct anim_appdata
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                float4 texcoord : TEXCOORD0;
                fixed4 color : COLOR;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct anim_v2f
            {
                float4 pos : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                float3 posWS : TEXCOORD2;
                fixed4 color : COLOR;
                UNITY_FOG_COORDS(3)
                UNITY_VERTEX_OUTPUT_STEREO
            };

            anim_v2f animVert(anim_appdata v)
            {
                anim_v2f o;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_OUTPUT(anim_v2f, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                o.pos = UnityObjectToClipPos(v.vertex);
                o.uv = TRANSFORM_TEX(v.texcoord, _MainTex);
                o.normalWS = UnityObjectToWorldNormal(v.normal);
                o.posWS = mul(unity_ObjectToWorld, v.vertex).xyz;
                o.color = v.color;
                UNITY_TRANSFER_FOG(o, o.pos);
                return o;
            }

            fixed4 animFrag(anim_v2f i) : SV_Target
            {
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);
                // CONFIRMED frameInfo layout from texture/mesh-UV comparison:
                // .x = frame width/stride in pixels; .y = signed frame height/stride
                // (negative moves rows downward in Unity V; unused/0 for one row);
                // .z = cols (columns); .w = maxFrames.
                float maxFrames = max(floor(frameInfo.w), 1.0);
                float cols = clamp(floor(frameInfo.z), 1.0, maxFrames);
                float frameIdx = floor(_Time.y * max(frequency, 0.0));
                frameIdx = fmod(max(frameIdx, 0.0), maxFrames);
                float colIndex = fmod(frameIdx, cols);
                float rowIndex = floor(frameIdx / cols);

                // Additive pixel-stride offset only; mesh UVs already define frame 0.
                // For maxFrames<=1 (Ichinose static materials) offset is exactly zero.
                // Animated UV region only: non-animated materials/submeshes keep UVs.
                // Row direction (verified on 7x3 Katagiri sheet): rowIndex grows
                // downward in the PNG atlas, i.e. decreasing Unity V. Signed
                // frameInfo.y (-250) already carries that direction; keep it signed.
                float2 frameOffsetPx = float2(colIndex * frameInfo.x, rowIndex * frameInfo.y);
                float2 frameOffset = frameOffsetPx * _MainTex_TexelSize.xy;
                float2 frameUV = i.uv + (maxFrames > 1.5 ? frameOffset : float2(0.0, 0.0));
                fixed4 mainTex = tex2D(_MainTex, frameUV);

                float3 lightDir = CharaLightDir();
                float3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);
                half3 col = CharaToonShade(mainTex.rgb, i.normalWS, lightDir, viewDir);

                // Per-frame bitmask test: bit N corresponds to frameIdx N.
                // Values observed: 0 (none), 1 (frame 0), 2097151=0x1FFFFF (bits 0..20).
                float lumOn = _bLuminous;
                #ifdef ENABLE_LUMINOUS
                    lumOn = 1.0;
                #endif
                half frameLumOn = 0.0;
                uint frameIndexU = (uint)clamp(frameIdx, 0.0, 31.0);
                uint switchBits = (uint)max(floor(luminousSwitch + 0.5), 0.0);
                if (frameIndexU < 32u)
                {
                    uint frameBit = 1u << frameIndexU;
                    if ((switchBits & frameBit) != 0u)
                        frameLumOn = 1.0;
                }
                half lumGate = saturate(lumOn) * frameLumOn * 0.25;
                half3 luminous = saturate(_texAnimLuminousColor.rgb) * mainTex.g * lumGate;
                // Headroom cap keeps the additive luminous term from blowing out.
                half3 baseCol = saturate(col);
                half3 lumAdd = saturate(luminous) * saturate(1.0 - baseCol);
                col = saturate(baseCol + lumAdd);

                fixed4 outCol = fixed4(saturate(col), 1.0);
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }

        Pass
        {
            Name "ShadowCaster"
            Tags { "Chara"="MyShadow" "LightMode"="ShadowCaster" "Mirror"="Chara" "QUEUE"="Geometry-1" "RenderType"="Opaque" }
            Cull Back
            ZWrite On
            ZTest LEqual
            Blend One Zero
            Offset 1, 1
            Stencil
            {
                Ref 0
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

            struct anim_shadow_appdata
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct v2f_shadow
            {
                V2F_SHADOW_CASTER;
            };

            v2f_shadow vertShadow(anim_shadow_appdata v)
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
