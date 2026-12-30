// CharacterCommon.cginc
// Neutral character reconstruction helper include (M8 neutral template).
// Target: Unity 2022.3.22f1 Built-in Render Pipeline (legacy ShaderLab/CG).
// STATUS: AUTHORED ONLY - NOT COMPILED/TESTED in Unity Editor (no Unity Editor in container).
//
// This is NOT the original Cygames shader source. Original bundles contain only parsed
// metadata and opaque compiled GPU blobs. All lighting/rim/outline math below is an
// approximate toon reconstruction derived from property names, defaults, render states
// and visual inspection. See MATERIAL_RECONSTRUCTION_REPORT.md and SHADER_COMPATIBILITY_REPORT.md.

#ifndef CHARACTER_COMMON_INCLUDED
#define CHARACTER_COMMON_INCLUDED

#include "UnityCG.cginc"
#include "Lighting.cginc"

sampler2D _MainTex;
float4 _MainTex_ST;
sampler2D _OutlineTex;
float4 _OutlineTex_ST;
sampler2D _SpecTex;
float4 _SpecTex_ST;
sampler2D _ControlMap;
float4 _ControlMap_ST;
sampler2D _MainTexAlpha;
float4 _MainTexAlpha_ST;

fixed4 _Color;
fixed4 _CharaColor;
fixed4 _EmissionColor;
fixed4 _HeightLightColor;
float4 _HeightLightParam;
fixed4 _RimColor;
fixed4 _RimColorMulti;
fixed4 _ShadowColor;
// _SpecColor is declared by Unity's built-in Lighting.cginc (UnityLightingCommon.cginc)
// included above. Do not redeclare it here: doing so causes a shader redefinition error
// (observed on glcore). The ShaderLab Properties _SpecColor entry and CharaSpecTerm()
// below bind to/use the built-in _SpecColor uniform without changing the material interface.
float4 _outlineParam;
// Global outline trim/disable controls shared by every outline-capable template.
float _OutlineWidthMultiplier;
float _OutlineEnabled;

float _outlineZOffset;
float _SpecPower;
float _SpecRate;
float _RimPower;
float _RimRate;
float _RimSpecRate;
float _RimShadow;
float _RimNormalAdjust;
float _RimOverride;
float _GlobalRimRate;
float _GlobalRimShadowRate;
float _EnvRate;
float _EnvBias;
float _bSpecular;
float _RenderingOrder;
float _TexturePack;
float _UseFaceTex;
float _Cutoff;
float _StencilValue;
float _StencilComparison;
float _StencilPassOperation;

struct chara_appdata {
    float4 vertex : POSITION;
    float3 normal : NORMAL;
    float4 texcoord : TEXCOORD0;
    fixed4 color : COLOR;
};

struct chara_v2f {
    float4 pos : SV_POSITION;
    float2 uv : TEXCOORD0;
    float3 normalWS : TEXCOORD1;
    float3 posWS : TEXCOORD2;
    fixed4 color : COLOR;
    UNITY_FOG_COORDS(3)
};

struct chara_outline_v2f {
    float4 pos : SV_POSITION;
    float2 uv : TEXCOORD0;
};

inline float3 CharaLightDir()
{
    // ForwardBase main directional light. Point/spot lights are not reconstructed.
    float3 l = _WorldSpaceLightPos0.xyz;
    float len = length(l);
    return len > 1e-5 ? (l / len) : float3(0.0, 1.0, 0.0);
}

inline half CharaToonRamp(float ndl)
{
// Keyword names preserved from parsed source pass m_NameIndices.
#ifdef ENABLE_HALF_LAMBERT
    half ramp = saturate(ndl * 0.5 + 0.5);
#else
    half ramp = saturate(ndl);
#endif
    // Two-step toon ramp approximation; original ramp lookup/math is opaque.
    return smoothstep(0.42, 0.54, ramp);
}

inline half3 CharaToonShade(half3 albedo, half3 normalWS, half3 lightDir, half3 viewDirWS)
{
    half ndl = dot(normalize(normalWS), lightDir);
    half toon = CharaToonRamp(ndl);
    half3 ambient = ShadeSH9(half4(normalWS, 1.0)) + UNITY_LIGHTMODEL_AMBIENT.rgb;
    half3 shadowRamp = lerp(_ShadowColor.rgb * 0.72, half3(1.0, 1.0, 1.0), toon);
    half3 direct = _LightColor0.rgb * lerp(0.35, 1.0, toon);
    half3 col = albedo * shadowRamp * (ambient + direct);

#ifdef ENABLE_SELF_SHADOW
    // No shadowmap/self-shadow reconstruction. Keep keyword as accepted variant and
    // apply a small stable face/normal bias so variant compiles visibly distinct.
    col *= lerp(0.94, 1.0, saturate(normalWS.y * 0.5 + 0.5));
#endif

    // Height light (very approximate additive highlight with defaults 0 in source).
    half heightTerm = saturate(normalWS.y) * _HeightLightParam.y;
    col += albedo * _HeightLightColor.rgb * heightTerm;

    col *= _CharaColor.rgb * _Color.rgb;
    return col;
}

inline half3 CharaRimTerm(half3 normalWS, half3 viewDirWS, half rimMask)
{
    half ndv = saturate(dot(normalize(normalWS), normalize(viewDirWS)));
    half rim = pow(saturate(1.0 - ndv), max(_RimPower, 0.001));
    half shadowFactor = lerp(1.0, saturate(normalWS.y * 0.5 + 0.5), saturate(_RimShadow));
    half rate = lerp(_RimRate, 1.0, saturate(_RimOverride)) * _GlobalRimRate;
    half shadowRate = _GlobalRimShadowRate;
    half3 tint = lerp(_RimColor.rgb, _RimColorMulti.rgb, saturate(_RimOverride));
    // _RimNormalAdjust is kept as an authoring input but not applied to the normal
    // (original meaning unverified); documented approximation.
    return tint * rim * rate * shadowFactor * shadowRate * max(rimMask, 0.0);
}

inline half3 CharaSpecTerm(half3 normalWS, half3 lightDir, half3 viewDirWS, half specMask)
{
    half disabled = step(0.5, _bSpecular);
#ifdef DISABLE_SPECULAR
    disabled = 1.0;
#endif
    half3 h = normalize(lightDir + viewDirWS);
    half spec = pow(saturate(dot(normalize(normalWS), h)), max(_SpecPower, 1.0));
    return _SpecColor.rgb * _LightColor0.rgb * spec * max(_SpecRate, 0.0) * max(specMask, 0.0) * (1.0 - disabled);
}

// Outline distance reference. Up to the reference distance (at the reference
// vertical FOV) the existing close-up screen-space width is preserved. Beyond
// it the screen width shrinks as referenceDepth/clipPos.w, i.e. like a constant
// world-space line. The camera FOV ratio keeps the transition aligned with the
// subject's apparent size when FOV changes.
#define CHARACTER_OUTLINE_REFERENCE_DISTANCE 4.0
#define CHARACTER_OUTLINE_REFERENCE_FOV_DEG 32.0

inline float4 CharaOutlinePosition(chara_appdata v)
{
    // Screen-space inverted-hull outline. The source "_outlineParam" x=Width,
    // y=Brightness and "_outlineZOffset" are mapped to a small NDC width and
    // offset along the projected normal. Object-space extrusion made the shell
    // huge when Unity's imported/skinned vertex scale differed from source units,
    // producing pale duplicate/zoomed silhouette copies; clip-space offset is
    // independent of the mesh's local/world scale.
    float4 clipPos = UnityObjectToClipPos(v.vertex);
    float3 worldNormal = UnityObjectToWorldNormal(normalize(v.normal));
    float3 viewNormal = mul(UNITY_MATRIX_V, float4(worldNormal, 0.0)).xyz;
    float3 clipNormal = mul(UNITY_MATRIX_P, float4(viewNormal, 0.0)).xyz;
    float2 offsetDir = clipNormal.xy;
    float dirLen = length(offsetDir);
    offsetDir = dirLen > 1e-5 ? offsetDir / dirLen : float2(0.0, 0.0);

    float baseWidthNdc = max(_outlineParam.x, 0.0) * max(_outlineZOffset, 0.0) * 4.0;
    float widthMultiplier = max(_OutlineWidthMultiplier, 0.0) * saturate(_OutlineEnabled);

    // Perspective reference depth scales with the camera's vertical projection
    // scale (cot(fov/2)): wider FOV shrinks the subject on screen, so the outline
    // should start shrinking sooner. Clip w is view depth for perspective; for
    // orthographic cameras w=1 and distance scaling is disabled.
    float referenceProjectionY = 1.0 / tan(radians(CHARACTER_OUTLINE_REFERENCE_FOV_DEG * 0.5));
    float fovRatio = max(abs(UNITY_MATRIX_P._m11), 1e-5) / referenceProjectionY;
    float referenceDepth = CHARACTER_OUTLINE_REFERENCE_DISTANCE * fovRatio;
    float distanceScale = saturate(referenceDepth / max(clipPos.w, 1e-4));
    distanceScale = lerp(1.0, distanceScale, 1.0 - saturate(unity_OrthoParams.w));

    float widthNdc = baseWidthNdc * widthMultiplier * distanceScale;
    if (widthNdc <= 1e-8)
    {
        // Disabled/zero width: clip the outline shell outside the view volume.
        return float4(2.0, 2.0, 2.0, 1.0);
    }
    clipPos.xy += offsetDir * widthNdc * clipPos.w;
    return clipPos;
}

inline chara_v2f CharaMainVert(chara_appdata v)
{
    chara_v2f o;
    o.pos = UnityObjectToClipPos(v.vertex);
    o.uv = TRANSFORM_TEX(v.texcoord, _MainTex);
    o.normalWS = UnityObjectToWorldNormal(v.normal);
    o.posWS = mul(unity_ObjectToWorld, v.vertex).xyz;
    o.color = v.color;
    UNITY_TRANSFER_FOG(o, o.pos);
    return o;
}

inline chara_outline_v2f CharaOutlineVert(chara_appdata v)
{
    chara_outline_v2f o;
    o.pos = CharaOutlinePosition(v);
    o.uv = TRANSFORM_TEX(v.texcoord, _OutlineTex);
    return o;
}

inline fixed4 CharaOutlineFrag(chara_outline_v2f i) : SV_Target
{
    // Outline texture is usually the same diffuse atlas; brightness from
    // _outlineParam.y. Exact original outline color math is opaque/unverified.
    fixed4 tex = tex2D(_OutlineTex, i.uv);
    fixed3 col = tex.rgb * max(_outlineParam.y, 0.0);
    return fixed4(col, 1.0);
}

#endif // CHARACTER_COMMON_INCLUDED
