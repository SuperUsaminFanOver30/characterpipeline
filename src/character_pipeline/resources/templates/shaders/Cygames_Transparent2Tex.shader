// Neutral reconstruction of Cygames/3DLive/Chara/Transparent2Tex for Unity 2022.3.22f1 Built-in RP.
// NOT original source; authored approximation. NOT COMPILED/TESTED in Unity Editor.
// Parsed source pass: Queue Transparent, RenderType Transparent, IgnoreProjector true,
// Blend SrcAlpha OneMinusSrcAlpha, ZWrite Off, ZTest LEqual, Cull Back,
// keywords ENABLE_HALF_LAMBERT/ENABLE_SELF_SHADOW/TRANSPARENCY/INVERSE_TRANSPARENCY.
// Material keyword _ALPHAPREMULTIPLY_ON is preserved. Single premultiplied output with
// Blend One OneMinusSrcAlpha is visually equivalent for both normal and premultiplied
// alpha content; exact original alpha formula is unknown (documented approximation).
Shader "Cygames/3DLive/Chara/Transparent2Tex"
{
    Properties
    {
        [KeywordEnum(Default, A, B, C)] _RenderingOrder ("RenderingOrder", Float) = 0
        _MainTex ("Diffuse Texture", 2D) = "white" {}
        _MainTexAlpha ("Diffuse Alpha Texture", 2D) = "white" {}
        _CharaColor ("Color", Color) = (1,1,1,1)
        [HideInInspector] _StencilValue ("_StencilValue", Float) = 127
        [HideInInspector] _StencilComparison ("_StencilComparison", Float) = 8
        [HideInInspector] _StencilPassOperation ("_StancilPassOperation", Float) = 2
        // Compatibility with serialized source materials that also carry _Color/_EmissionColor.
        [HideInInspector] _Color ("Tint", Color) = (1,1,1,1)
        [HideInInspector] _EmissionColor ("Emission", Color) = (0,0,0,0)
    }

    SubShader
    {
        Tags { "IgnoreProjector"="True" "Queue"="Transparent" "RenderType"="Transparent" }
        LOD 200

        Pass
        {
            Name "MAIN"
            Tags { "LightMode"="ForwardBase" }
            Cull Back
            ZWrite Off
            ZTest LEqual
            Blend One OneMinusSrcAlpha
            Stencil
            {
                Ref [_StencilValue]
                Comp [_StencilComparison]
                Pass [_StencilPassOperation]
            }

            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 3.0
            #pragma multi_compile_fog
            #pragma shader_feature_local _ALPHAPREMULTIPLY_ON
            #pragma shader_feature_local ENABLE_HALF_LAMBERT
            #pragma shader_feature_local ENABLE_SELF_SHADOW
            #pragma shader_feature_local TRANSPARENCY INVERSE_TRANSPARENCY
            #include "CharacterCommon.cginc"

            struct v2f_alpha
            {
                float4 pos : SV_POSITION;
                float2 uv : TEXCOORD0;
                float2 uvAlpha : TEXCOORD1;
                UNITY_FOG_COORDS(2)
            };

            v2f_alpha vert(chara_appdata v)
            {
                v2f_alpha o;
                o.pos = UnityObjectToClipPos(v.vertex);
                o.uv = TRANSFORM_TEX(v.texcoord, _MainTex);
                o.uvAlpha = TRANSFORM_TEX(v.texcoord, _MainTexAlpha);
                UNITY_TRANSFER_FOG(o, o.pos);
                return o;
            }

            fixed4 frag(v2f_alpha i) : SV_Target
            {
                fixed4 mainTex = tex2D(_MainTex, i.uv) * _CharaColor;
                fixed4 alphaTex = tex2D(_MainTexAlpha, i.uvAlpha);
                // Heuristic: grayscale mask sampled from red channel of _MainTexAlpha texture.
                fixed alpha = saturate(alphaTex.r * _CharaColor.a);
#ifdef _ALPHAPREMULTIPLY_ON
                fixed4 outCol = fixed4(mainTex.rgb * alpha, alpha);
#else
                // Same premultiplied output because pass uses Blend One OneMinusSrcAlpha.
                fixed4 outCol = fixed4(mainTex.rgb * alpha, alpha);
#endif
                UNITY_APPLY_FOG(i.fogCoord, outCol);
                return outCol;
            }
            ENDCG
        }
    }
    Fallback "Character/Fallback/UnlitTexture"
}
