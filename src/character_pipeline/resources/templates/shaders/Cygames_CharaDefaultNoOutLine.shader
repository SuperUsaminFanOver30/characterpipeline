// Neutral reconstruction of Cygames/3DLive/Chara/CharaDefaultNoOutLine for Unity 2022.3.22f1 Built-in RP.
// NOT original source; authored approximation. NOT COMPILED/TESTED in Unity Editor.
// No character material references this shader directly; it is embedded as a fallback/dependency.
// Parsed metadata still shows 2 passes (second pass has Offset 1,1); this ambiguity is documented.
Shader "Cygames/3DLive/Chara/CharaDefaultNoOutLine"
{
    Properties
    {
        _MainTex ("Diffuse Texture", 2D) = "white" {}
        _OutlineTex ("Outline Texture", 2D) = "red" {}
        _outlineParam ("Outline Param : x=Width y=Brightness", Vector) = (1,0.5,0,0)
        [HideInInspector] _outlineZOffset ("Outline Z Offset", Float) = 0.0015
        _OutlineWidthMultiplier ("Outline Width Multiplier", Float) = 1
        [Toggle] _OutlineEnabled ("Enable Outline", Float) = 1
        [HideInInspector] _CharaColor ("_CharaColor", Color) = (1,1,1,1)
        [HideInInspector] _Color ("Tint", Color) = (1,1,1,1)
        [HideInInspector] _ShadowColor ("Shadow Tint", Color) = (1,1,1,1)
        [HideInInspector] _HeightLightParam ("_HeightLightParam", Vector) = (0,1,0,0)
        [HideInInspector] _HeightLightColor ("_HeightLightColor", Color) = (0,0,0,0)
        [HideInInspector] _SpecTex ("Diffuse1 Texture", 2D) = "white" {}
        [HideInInspector] _SpecColor ("Specular Color", Color) = (1,1,1,1)
        [HideInInspector] _SpecPower ("Specular Power", Range(1,200)) = 32
        [HideInInspector] _SpecRate ("Specular Rate", Range(0,1)) = 0.2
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

            CGPROGRAM
            #pragma vertex CharaMainVert
            #pragma fragment frag
            #pragma target 3.0
            #pragma multi_compile_fog
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #include "CharacterCommon.cginc"

            fixed4 frag(chara_v2f i) : SV_Target
            {
                fixed4 mainTex = tex2D(_MainTex, i.uv);
                half3 lightDir = CharaLightDir();
                half3 viewDir = normalize(_WorldSpaceCameraPos - i.posWS);
                half3 col = CharaToonShade(mainTex.rgb, i.normalWS, lightDir, viewDir);
                fixed4 outCol = fixed4(saturate(col), 1.0);
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }

        Pass
        {
            Name "OUTLINE_METADATA_PASS_1"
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
    Fallback "Character/Fallback/UnlitTexture"
}
