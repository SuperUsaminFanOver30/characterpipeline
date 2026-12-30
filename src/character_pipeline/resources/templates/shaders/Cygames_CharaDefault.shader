// Neutral reconstruction of Cygames/3DLive/Chara/CharaDefault for Unity 2022.3.22f1 Built-in RP.
// NOT original source; authored approximation. NOT COMPILED/TESTED in Unity Editor.
Shader "Cygames/3DLive/Chara/CharaDefault"
{
    Properties
    {
        [Toggle] _UseFaceTex ("UseFaceTex", Float) = 0
        [KeywordEnum(Original, Accessory, Head, Object, Body)] _TexturePack ("TexturePack", Float) = 0
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        _MainTex ("Diffuse Texture", 2D) = "white" {}
        _SpecTex ("Diffuse1 Texture", 2D) = "white" {}
        _CharaColor ("_CharaColor", Color) = (1,1,1,1)
        _OutlineTex ("Outline Texture", 2D) = "red" {}
        _outlineParam ("Outline Param : x=Width y=Brightness", Vector) = (1,0.5,0,0)
        _outlineZOffset ("Outline Z Offset", Float) = 0.0015
        _OutlineWidthMultiplier ("Outline Width Multiplier", Float) = 1
        [Toggle] _OutlineEnabled ("Enable Outline", Float) = 1
        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,0)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,0)
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 127
        [HideInInspector] _StencilComparison ("_StencilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StancilPassOperation", Float) = 2
        // Legacy/standard properties found in serialized source materials for this shader
        // family but not declared in the parsed CharaDefault property list. Declared so
        // source material values remain bindable to the approximation.
        [HideInInspector] _Color ("Tint", Color) = (1,1,1,1)
        [HideInInspector] _EmissionColor ("Emission", Color) = (0,0,0,0)
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
        [HideInInspector] _SpecColor ("Specular Color", Color) = (1,1,1,1)
        [HideInInspector] _SpecPower ("Specular Power", Range(1,200)) = 32
        [HideInInspector] _SpecRate ("Specular Rate", Range(0,1)) = 0.2
        [HideInInspector] _RimColor ("Rim Color", Color) = (1,1,1,1)
        [HideInInspector] _RimPower ("Rim Power", Range(1,16)) = 4
        [HideInInspector] _RimRate ("Rim Rate", Range(0,2)) = 0.5
        [HideInInspector] _RimSpecRate ("Rim Spec Rate", Float) = 0
        [HideInInspector] _RimShadow ("Rim Shadow", Range(0,2)) = 0
        [HideInInspector] _RimNormalAdjust ("Rim Normal Adjust", Range(-2,2)) = 0
        [HideInInspector] _ToonRate ("Toon Rate", Float) = 0
        [HideInInspector] _ToonOffset ("Toon Offset", Float) = 0
        [HideInInspector] _Cutoff ("Alpha Cutoff", Range(0,1)) = 0.5
    }

    SubShader
    {
        Tags { "Queue"="Geometry-1" "RenderType"="Opaque" }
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
            #pragma shader_feature_local ENABLE_DECAL
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #pragma shader_feature_local TRANSPARENCY INVERSE_TRANSPARENCY
            #include "CharacterCommon.cginc"

            fixed4 frag(chara_v2f i) : SV_Target
            {
                fixed4 mainTex = tex2D(_MainTex, i.uv);
                fixed4 specTex = tex2D(_SpecTex, i.uv);
                half3 lightDir = CharaLightDir();
                half3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);

                // Vertex color channel exists in source meshes; its original use is
                // not readable from compiled shaders, so it is intentionally not applied.
                half3 col = CharaToonShade(mainTex.rgb, i.normalWS, lightDir, viewDir);
                half specMask = dot(specTex.rgb, half3(0.3333, 0.3333, 0.3333));
                col += CharaSpecTerm(i.normalWS, lightDir, viewDir, specMask);
                col += CharaRimTerm(i.normalWS, viewDir, 1.0);
                col += _EmissionColor.rgb;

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
