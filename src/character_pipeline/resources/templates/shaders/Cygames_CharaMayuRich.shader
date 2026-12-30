// Neutral reconstruction of Cygames/3DLive/Chara/CharaMayuRich for Unity 2022.3.22f1 Built-in RP.
// NOT original source; authored approximation. NOT COMPILED/TESTED in Unity Editor.
// Parsed source metadata is close to CharaMayu: single overlay pass, ZWrite Off,
// keywords ENABLE_HALF_LAMBERT/ENABLE_SELF_SHADOW/TRANSPARENCY/INVERSE_TRANSPARENCY,
// plus stencil properties (_StencilValue default 0, _StencilComparison 8, _StencilPassOperation 0).
Shader "Cygames/3DLive/Chara/CharaMayuRich"
{
    Properties
    {
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        _MainTex ("Diffuse Texture", 2D) = "white" {}
        _OutlineTex ("Outline Texture", 2D) = "red" {}
        _outlineParam ("Outline Param : x=Width y=Brightness", Vector) = (1,0.5,0,0)
        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,0)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,0)
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 0
        [HideInInspector] _StencilComparison ("_StancilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StencilPassOperation", Float) = 0
        [HideInInspector] _Color ("Tint", Color) = (1,1,1,1)
        [HideInInspector] _CharaColor ("_CharaColor", Color) = (1,1,1,1)
        [HideInInspector] _EmissionColor ("Emission", Color) = (0,0,0,0)
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
        [HideInInspector] _outlineZOffset ("Outline Z Offset", Float) = 0.0015
    }

    SubShader
    {
        Tags { "IgnoreProjector"="True" "Mirror"="Chara" "Queue"="Geometry-1" "RenderType"="Opaque" }
        LOD 200

        Pass
        {
            Name "MAIN"
            Tags { "LightMode"="ForwardBase" }
            Cull Back
            ZWrite Off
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
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #pragma shader_feature_local ENABLE_SELF_SHADOW
            #pragma shader_feature_local TRANSPARENCY INVERSE_TRANSPARENCY
            #include "CharacterCommon.cginc"

            fixed4 frag(chara_v2f i) : SV_Target
            {
                fixed4 mainTex = tex2D(_MainTex, i.uv);
                half3 lightDir = CharaLightDir();
                half3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);
                half3 col = CharaToonShade(mainTex.rgb, i.normalWS, lightDir, viewDir);
                col += _EmissionColor.rgb;
                fixed4 outCol = fixed4(saturate(col), mainTex.a);
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }
    }
    Fallback "Character/Fallback/UnlitTexture"
}
