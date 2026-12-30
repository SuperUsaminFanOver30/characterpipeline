using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.InputSystem;
using UnityEngine.Playables;

namespace __NAMESPACE__
{
    [Serializable]
    public sealed class FacialPoseTarget
    {
        public string path;
        public float[] position;
        public float[] rotation;
    }

    [Serializable]
    public sealed class FacialPoseRestTransform
    {
        public string path;
        public float[] position;
        public float[] rotation;
    }

    [Serializable]
    public sealed class FacialPoseClip
    {
        public string name;
        public float duration;
        public FacialPoseTarget[] targets = new FacialPoseTarget[0];
    }

    [Serializable]
    public sealed class FacialPoseDatabase
    {
        public int schema_version;
        public string note;
        public FacialPoseClip[] clips = new FacialPoseClip[0];
        public FacialPoseRestTransform[] rest_transforms = new FacialPoseRestTransform[0];
    }

    /// <summary>
    /// Minimal prototype harness for the M8 character — costume Unity integration.
    /// It instantiates the integrated character model, remaps reconstructed materials,
    /// renders a neutral ground/camera/lighting setup when needed, and plays facial
    /// AnimationClip assets through direct pose data authored from the source clips
    /// (with the original PlayableGraph path retained as a fallback).
    ///
    /// Unity Editor/runtime compilation and behavior are NOT_TESTED in the container
    /// because no Unity Editor is installed. See workspace/ project documentation.
    /// </summary>
    [DisallowMultipleComponent]
    public sealed class __CONTROLLER__ : MonoBehaviour
    {
        [Header("Character model (Resources path without extension)")]
        public string modelResourcePath = "__MODEL_RESOURCE_PATH__";
        __MATERIAL_MAPPING_FIELD_LINE__
        public string materialVariantFolder = "HQ";
        public Vector3 modelLocalPosition = Vector3.zero;
        public Vector3 modelLocalEulerAngles = Vector3.zero;
        public float modelScale = 1.0f;

        [Header("Prototype environment")]
        public bool ensureEnvironment = true;
        public bool autoFrameCharacter = true;
        public float cameraFrameMargin = 1.12f;
        public float cameraHeightOffset = 0.08f;
        public Vector3 cameraPosition = new Vector3(0.0f, 0.95f, -3.35f);
        public Vector3 cameraTarget = new Vector3(0.0f, 0.85f, 0.0f);
        public float cameraFieldOfView = 32.0f;
        public string groundResourcePath = "__GROUND_RESOURCE_PATH__";
        public Color groundColor = new Color(0.22f, 0.23f, 0.25f, 1.0f);

        [Header("Facial animation playback")]
        public string animationResourceFolder = "__ANIM_RESOURCE_FOLDER__";
        public string facialPoseDataResourcePath = "__FACIAL_POSE_RESOURCE_PATH__";
        public bool autoCycleRepresentatives = false;
        public float autoCycleSeconds = 2.0f;
        public string[] representativeClipNames = new string[0];

        private struct PoseSnapshot
        {
            public Vector3 localPosition;
            public Quaternion localRotation;
            public Vector3 localScale;
        }

        private static readonly Vector3[] PoseBasisCandidates =
        {
            new Vector3(1.0f, 1.0f, 1.0f),
            new Vector3(-1.0f, 1.0f, 1.0f),
            new Vector3(1.0f, -1.0f, 1.0f),
            new Vector3(1.0f, 1.0f, -1.0f),
            new Vector3(-1.0f, -1.0f, 1.0f),
            new Vector3(-1.0f, 1.0f, -1.0f),
            new Vector3(1.0f, -1.0f, -1.0f),
            new Vector3(-1.0f, -1.0f, -1.0f)
        };

        private GameObject characterInstance;
        private Transform animationRoot;
        private Animator characterAnimator;
        private PlayableGraph playableGraph;
        private bool graphCreated;
        private AnimationClipPlayable currentClipPlayable;
        private AnimationClip[] availableClips = new AnimationClip[0];
        private FacialPoseDatabase facialPoseData;
        private readonly Dictionary<string, FacialPoseClip> poseClipsByName =
            new Dictionary<string, FacialPoseClip>(StringComparer.Ordinal);
        private readonly Dictionary<string, Transform> poseTransformCache =
            new Dictionary<string, Transform>(StringComparer.Ordinal);
        private Vector3 poseBasisSigns = Vector3.one;
        private float poseBasisScale = 1.0f;
        private int currentClipIndex = -1;
        private string statusMessage = "Neutral/rest state (no facial clip applied).";
        private readonly Dictionary<Transform, PoseSnapshot> restPose = new Dictionary<Transform, PoseSnapshot>();
        private float nextAutoCycleTime;
        private int autoCycleCursor;

        private void Awake()
        {
            EnsureCharacter();
            if (ensureEnvironment)
            {
                EnsureEnvironment();
            }
            CaptureRestPose();
            LoadAvailableClips();
            LoadFacialPoseData();
            DetectPoseBasis();
            if (availableClips.Length > 0)
            {
                statusMessage = "Neutral/rest state. Available facial clips: " + availableClips.Length;
                if (poseClipsByName.Count > 0)
                {
                    statusMessage += " (direct pose data: " + poseClipsByName.Count + ")";
                }
                else
                {
                    statusMessage += " (direct pose data unavailable; Playable fallback)";
                }
            }
            else
            {
                statusMessage = "Neutral/rest state. No facial AnimationClip assets found in Resources/" + animationResourceFolder + ".";
            }
        }

        private static bool WasClipNumberKeyPressed(Keyboard keyboard, int clipIndex)
        {
            switch (clipIndex)
            {
                case 0: return keyboard.digit1Key.wasPressedThisFrame;
                case 1: return keyboard.digit2Key.wasPressedThisFrame;
                case 2: return keyboard.digit3Key.wasPressedThisFrame;
                case 3: return keyboard.digit4Key.wasPressedThisFrame;
                case 4: return keyboard.digit5Key.wasPressedThisFrame;
                case 5: return keyboard.digit6Key.wasPressedThisFrame;
                case 6: return keyboard.digit7Key.wasPressedThisFrame;
                case 7: return keyboard.digit8Key.wasPressedThisFrame;
                case 8: return keyboard.digit9Key.wasPressedThisFrame;
                default: return false;
            }
        }

        private void Update()
        {
            Keyboard keyboard = Keyboard.current;
            if (keyboard != null &&
                (keyboard.digit0Key.wasPressedThisFrame || keyboard.backquoteKey.wasPressedThisFrame))
            {
                ApplyRestPose();
                return;
            }
            if (availableClips.Length == 0)
            {
                return;
            }
            if (keyboard != null)
            {
                for (int i = 0; i < 9 && i < availableClips.Length; i++)
                {
                    if (WasClipNumberKeyPressed(keyboard, i))
                    {
                        PlayClip(i);
                        return;
                    }
                }
                if (keyboard.nKey.wasPressedThisFrame || keyboard.rightBracketKey.wasPressedThisFrame)
                {
                    PlayClip((currentClipIndex + 1 + availableClips.Length) % availableClips.Length);
                }
                else if (keyboard.pKey.wasPressedThisFrame || keyboard.leftBracketKey.wasPressedThisFrame)
                {
                    PlayClip((currentClipIndex - 1 + availableClips.Length) % availableClips.Length);
                }
            }
            if (autoCycleRepresentatives && representativeClipNames.Length > 0 && Time.unscaledTime >= nextAutoCycleTime)
            {
                nextAutoCycleTime = Time.unscaledTime + Mathf.Max(0.25f, autoCycleSeconds);
                string wanted = representativeClipNames[autoCycleCursor % representativeClipNames.Length];
                autoCycleCursor++;
                int idx = FindClipIndex(wanted);
                if (idx >= 0)
                {
                    PlayClip(idx);
                }
            }
        }

        private static Transform FindDeepChild(Transform parent, string name)
        {
            foreach (Transform child in parent)
            {
                if (child.name == name)
                {
                    return child;
                }
                Transform found = FindDeepChild(child, name);
                if (found != null)
                {
                    return found;
                }
            }
            return null;
        }

        private void EnsureEnvironment()
        {
            Camera cam = Camera.main;
            if (cam == null)
            {
                GameObject camGo = new GameObject("Main Camera");
                camGo.tag = "MainCamera";
                cam = camGo.AddComponent<Camera>();
                camGo.AddComponent<AudioListener>();
            }
            cam.fieldOfView = cameraFieldOfView;
            cam.nearClipPlane = 0.01f;
            cam.farClipPlane = 100.0f;
            cam.clearFlags = CameraClearFlags.SolidColor;
            cam.backgroundColor = new Color(0.12f, 0.13f, 0.15f, 1.0f);

            Vector3 resolvedPosition = cameraPosition;
            Vector3 resolvedTarget = cameraTarget;
            if (autoFrameCharacter && characterInstance != null)
            {
                Bounds bounds;
                if (TryGetCharacterBounds(out bounds))
                {
                    Vector3 forward = ResolveCharacterForward(bounds.center);
                    resolvedTarget = bounds.center;
                    float distance = ComputeAutoCameraDistance(cam, bounds, forward, cameraFrameMargin);
                    resolvedPosition = resolvedTarget + forward * distance + Vector3.up * cameraHeightOffset;
                }
                else
                {
                    Debug.LogWarning("[M8] Character renderer bounds unavailable; using serialized camera position/target.");
                }
            }
            else if (autoFrameCharacter && characterInstance == null)
            {
                Debug.LogWarning("[M8] Character not loaded before camera setup; using serialized camera position/target.");
            }

            cam.transform.position = resolvedPosition;
            cam.transform.LookAt(resolvedTarget, Vector3.up);

            Light existing = FindObjectOfType<Light>();
            if (existing == null)
            {
                GameObject lightGo = new GameObject("Directional Light");
                Light light = lightGo.AddComponent<Light>();
                light.type = LightType.Directional;
                light.intensity = 1.1f;
                light.shadows = LightShadows.Soft;
                lightGo.transform.rotation = Quaternion.Euler(45.0f, -30.0f, 0.0f);
            }

            if (!string.IsNullOrEmpty(groundResourcePath))
            {
                Material groundMaterial = Resources.Load<Material>(groundResourcePath);
                if (groundMaterial != null)
                {
                    GameObject ground = GameObject.CreatePrimitive(PrimitiveType.Plane);
                    ground.name = "PrototypeGround";
                    ground.transform.position = Vector3.zero;
                    ground.transform.localScale = new Vector3(8.0f, 1.0f, 8.0f);
                    Renderer groundRenderer = ground.GetComponent<Renderer>();
                    if (groundRenderer != null)
                    {
                        groundRenderer.sharedMaterial = groundMaterial;
                    }
                }
            }
        }

        private bool TryGetCharacterBounds(out Bounds bounds)
        {
            if (characterInstance == null)
            {
                bounds = new Bounds(Vector3.zero, Vector3.zero);
                return false;
            }
            bounds = new Bounds(characterInstance.transform.position, Vector3.zero);
            Renderer[] renderers = characterInstance.GetComponentsInChildren<Renderer>(true);
            bool any = false;
            foreach (Renderer renderer in renderers)
            {
                if (renderer == null)
                {
                    continue;
                }
                Bounds rendererBounds = renderer.bounds;
                if (rendererBounds.size.sqrMagnitude <= 1e-10f)
                {
                    continue;
                }
                if (!any)
                {
                    bounds = rendererBounds;
                    any = true;
                }
                else
                {
                    bounds.Encapsulate(rendererBounds);
                }
            }
            return any;
        }

        private Vector3 ResolveCharacterForward(Vector3 characterCenter)
        {
            Vector3 origin = characterCenter;
            Vector3 direction = Vector3.zero;
            if (characterInstance != null)
            {
                Transform head = FindDeepChild(characterInstance.transform, "Head");
                Transform nose = FindDeepChild(characterInstance.transform, "Nose");
                Transform eyeL = FindDeepChild(characterInstance.transform, "Eye_L");
                Transform eyeR = FindDeepChild(characterInstance.transform, "Eye_R");
                if (head != null)
                {
                    origin = head.position;
                }
                if (eyeL != null && eyeR != null)
                {
                    direction += (eyeL.position + eyeR.position) * 0.5f - origin;
                }
                if (nose != null)
                {
                    direction += nose.position - origin;
                }
                direction.y = 0.0f;
                if (direction.sqrMagnitude > 1e-10f)
                {
                    return direction.normalized;
                }
                Vector3 fallbackForward = characterInstance.transform.forward;
                fallbackForward.y = 0.0f;
                if (fallbackForward.sqrMagnitude > 1e-8f)
                {
                    return fallbackForward.normalized;
                }
            }
            return Vector3.back;
        }

        private static float ComputeAutoCameraDistance(Camera cam, Bounds bounds, Vector3 forward, float margin)
        {
            float verticalFov = Mathf.Max(1.0f, cam.fieldOfView) * Mathf.Deg2Rad;
            float tanHalfVertical = Mathf.Tan(verticalFov * 0.5f);
            float aspect = Mathf.Max(0.1f, cam.aspect);
            float halfHeight = Mathf.Max(bounds.extents.y, 0.001f);
            float horizontalExtent = Mathf.Abs(forward.z) * bounds.extents.x + Mathf.Abs(forward.x) * bounds.extents.z;
            float depthExtent = Mathf.Abs(forward.x) * bounds.extents.x + Mathf.Abs(forward.z) * bounds.extents.z;
            horizontalExtent = Mathf.Max(horizontalExtent, 0.001f);
            float fitVertical = halfHeight / tanHalfVertical;
            float fitHorizontal = horizontalExtent / (tanHalfVertical * aspect);
            float distance = Mathf.Max(fitVertical, fitHorizontal) * Mathf.Max(1.0f, margin) + depthExtent + 0.05f;
            return Mathf.Clamp(distance, 0.5f, 30.0f);
        }

        private void EnsureCharacter()
        {
            // Prefer a character model pre-placed under this root by the Editor scene builder.
            if (transform.childCount > 0)
            {
                Transform firstChild = transform.GetChild(0);
                if (firstChild.GetComponentInChildren<Renderer>(true) != null)
                {
                    characterInstance = firstChild.gameObject;
                }
            }
            if (characterInstance == null && !string.IsNullOrEmpty(modelResourcePath))
            {
                GameObject modelAsset = Resources.Load<GameObject>(modelResourcePath);
                if (modelAsset != null)
                {
                    characterInstance = Instantiate(modelAsset, transform);
                    characterInstance.name = modelAsset.name;
                    characterInstance.transform.localPosition = modelLocalPosition;
                    characterInstance.transform.localEulerAngles = modelLocalEulerAngles;
                    characterInstance.transform.localScale = Vector3.one * modelScale;
                }
                else
                {
                    Debug.LogError("[M8] Character model not found in Resources: " + modelResourcePath);
                }
            }
            if (characterInstance == null)
            {
                return;
            }
            // Facial clips use canonical armature-relative paths starting at root bone
            // Position (Position/Root/Waist/Chest/Neck/Head/<leaf>). The direct pose
            // resolver and Playable fallback both resolve relative to the armature
            // transform (parent of Position).
            Transform rootBone = FindDeepChild(characterInstance.transform, "Position");
            animationRoot = rootBone != null && rootBone.parent != null
                ? rootBone.parent
                : characterInstance.transform;
            Animator[] existingAnimators = characterInstance.GetComponentsInChildren<Animator>(true);
            foreach (Animator existing in existingAnimators)
            {
                if (existing != null && existing.gameObject != animationRoot.gameObject)
                {
                    existing.enabled = false;
                }
            }
            characterAnimator = animationRoot.GetComponent<Animator>();
            if (characterAnimator == null)
            {
                characterAnimator = animationRoot.gameObject.AddComponent<Animator>();
            }
            characterAnimator.applyRootMotion = false;
            characterAnimator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            RemapMaterials(characterInstance);
        }

        private void RemapMaterials(GameObject root)
        {
            CharacterMaterialSlotMappingFile mapping = CharacterMaterialSlotMap.LoadFromResources(__LOAD_MAPPING_ARG__);
            CharacterVariantMapping variantMapping = CharacterMaterialSlotMap.FindVariant(mapping, materialVariantFolder);
            if (variantMapping == null || variantMapping.slots == null)
            {
                Debug.LogWarning("[M8] Canonical material slot mapping unavailable for variant: " + materialVariantFolder);
                return;
            }
            int remapped = 0;
            foreach (CharacterSlotMapping slot in variantMapping.slots)
            {
                if (slot == null || string.IsNullOrEmpty(slot.renderer) || slot.slotIndex < 0)
                {
                    continue;
                }
                Renderer target = null;
                foreach (Renderer renderer in root.GetComponentsInChildren<Renderer>(true))
                {
                    if (renderer != null && renderer.name == slot.renderer)
                    {
                        target = renderer;
                        break;
                    }
                }
                if (target == null)
                {
                    Debug.LogWarning("[M8] Renderer not found for material slot mapping: " + slot.renderer);
                    continue;
                }
                Material material = Resources.Load<Material>(slot.materialResourcePath);
                if (material == null)
                {
                    Debug.LogWarning("[M8] Material resource missing for slot mapping: " + slot.materialResourcePath);
                    continue;
                }
                Material[] materials = target.sharedMaterials;
                if (materials == null || slot.slotIndex >= materials.Length)
                {
                    Debug.LogWarning("[M8] Slot index out of range: " + slot.renderer + "[" + slot.slotIndex + "]");
                    continue;
                }
                materials[slot.slotIndex] = material;
                target.sharedMaterials = materials;
                remapped++;
            }
            Debug.Log("[M8] Canonical material slot mapping applied for variant " + variantMapping.variant + ": " + remapped + "/" + variantMapping.slots.Length + " slots");
        }

        private void CaptureRestPose()
        {
            restPose.Clear();
            if (characterInstance == null)
            {
                return;
            }
            foreach (Transform t in characterInstance.GetComponentsInChildren<Transform>(true))
            {
                restPose[t] = new PoseSnapshot
                {
                    localPosition = t.localPosition,
                    localRotation = t.localRotation,
                    localScale = t.localScale
                };
            }
        }

        private void RestoreRestTransforms()
        {
            foreach (KeyValuePair<Transform, PoseSnapshot> entry in restPose)
            {
                if (entry.Key == null)
                {
                    continue;
                }
                entry.Key.localPosition = entry.Value.localPosition;
                entry.Key.localRotation = entry.Value.localRotation;
                entry.Key.localScale = entry.Value.localScale;
            }
        }

        private void LoadAvailableClips()
        {
            if (string.IsNullOrEmpty(animationResourceFolder))
            {
                availableClips = new AnimationClip[0];
                return;
            }
            AnimationClip[] loaded = Resources.LoadAll<AnimationClip>(animationResourceFolder);
            Array.Sort(loaded, (a, b) => string.CompareOrdinal(a.name, b.name));
            availableClips = loaded;
        }

        private void LoadFacialPoseData()
        {
            facialPoseData = null;
            poseClipsByName.Clear();
            poseTransformCache.Clear();
            if (string.IsNullOrEmpty(facialPoseDataResourcePath))
            {
                return;
            }
            TextAsset poseAsset = Resources.Load<TextAsset>(facialPoseDataResourcePath);
            if (poseAsset == null)
            {
                Debug.LogWarning("[M8] Facial pose data TextAsset not found: Resources/" + facialPoseDataResourcePath);
                return;
            }
            try
            {
                facialPoseData = JsonUtility.FromJson<FacialPoseDatabase>(poseAsset.text);
            }
            catch (Exception exception)
            {
                Debug.LogError("[M8] Failed to parse facial pose data: " + exception.Message);
                facialPoseData = null;
            }
            if (facialPoseData == null || facialPoseData.clips == null)
            {
                return;
            }
            foreach (FacialPoseClip clip in facialPoseData.clips)
            {
                if (clip != null && !string.IsNullOrEmpty(clip.name))
                {
                    poseClipsByName[clip.name] = clip;
                }
            }
            Debug.Log("[M8] Loaded direct facial pose data clips: " + poseClipsByName.Count);
        }

        private Transform ResolvePoseTransform(string path)
        {
            if (string.IsNullOrEmpty(path))
            {
                return null;
            }
            Transform cached;
            if (poseTransformCache.TryGetValue(path, out cached))
            {
                return cached;
            }
            Transform found = null;
            if (animationRoot != null)
            {
                found = animationRoot.Find(path);
            }
            if (found == null && characterInstance != null)
            {
                found = characterInstance.transform.Find(path);
            }
            if (found == null && characterInstance != null)
            {
                string leaf = path;
                int slash = leaf.LastIndexOf('/');
                if (slash >= 0)
                {
                    leaf = leaf.Substring(slash + 1);
                }
                found = FindDeepChild(characterInstance.transform, leaf);
            }
            poseTransformCache[path] = found;
            return found;
        }

        private void DetectPoseBasis()
        {
            poseBasisSigns = Vector3.one;
            poseBasisScale = 1.0f;
            if (facialPoseData == null || facialPoseData.rest_transforms == null ||
                facialPoseData.rest_transforms.Length == 0)
            {
                return;
            }
            float bestError = float.PositiveInfinity;
            Vector3 bestSigns = Vector3.one;
            float bestScale = 1.0f;
            int sampleCount = 0;
            foreach (Vector3 candidate in PoseBasisCandidates)
            {
                double dotSum = 0.0;
                double lengthSum = 0.0;
                int candidateSamples = 0;
                foreach (FacialPoseRestTransform rest in facialPoseData.rest_transforms)
                {
                    if (rest == null || rest.position == null || rest.position.Length < 3)
                    {
                        continue;
                    }
                    Transform target = ResolvePoseTransform(rest.path);
                    if (target == null)
                    {
                        continue;
                    }
                    Vector3 source = new Vector3(
                        rest.position[0] * candidate.x,
                        rest.position[1] * candidate.y,
                        rest.position[2] * candidate.z);
                    if (source.sqrMagnitude <= 1e-12f)
                    {
                        continue;
                    }
                    Vector3 actual = target.localPosition;
                    dotSum += Vector3.Dot(actual, source);
                    lengthSum += source.sqrMagnitude;
                    candidateSamples++;
                }
                if (lengthSum <= 1e-12 || candidateSamples == 0)
                {
                    continue;
                }
                float scale = (float)(dotSum / lengthSum);
                if (float.IsNaN(scale) || float.IsInfinity(scale) || scale <= 0.0f)
                {
                    scale = 1.0f;
                }
                float maxError = 0.0f;
                foreach (FacialPoseRestTransform rest in facialPoseData.rest_transforms)
                {
                    if (rest == null || rest.position == null || rest.position.Length < 3)
                    {
                        continue;
                    }
                    Transform target = ResolvePoseTransform(rest.path);
                    if (target == null)
                    {
                        continue;
                    }
                    Vector3 source = new Vector3(
                        rest.position[0] * candidate.x,
                        rest.position[1] * candidate.y,
                        rest.position[2] * candidate.z) * scale;
                    Vector3 error = target.localPosition - source;
                    float magnitude = error.magnitude;
                    if (magnitude > maxError)
                    {
                        maxError = magnitude;
                    }
                }
                if (maxError < bestError)
                {
                    bestError = maxError;
                    bestSigns = candidate;
                    bestScale = scale;
                    sampleCount = candidateSamples;
                }
            }
            if (sampleCount == 0)
            {
                Debug.LogWarning("[M8] Facial pose basis detection found no matching rest transforms; using identity basis.");
                return;
            }
            poseBasisSigns = bestSigns;
            poseBasisScale = bestScale;
            string message = "[M8] Facial pose basis signs=(" + poseBasisSigns.x + "," + poseBasisSigns.y + "," +
                             poseBasisSigns.z + ") scale=" + poseBasisScale.ToString("0.######") +
                             " maxRestError=" + bestError.ToString("0.######");
            if (bestError > 0.002f)
            {
                Debug.LogWarning(message + " (high rest mismatch; using best fit)");
            }
            else
            {
                Debug.Log(message);
            }
        }

        private static Quaternion TransformPoseRotation(Quaternion rotation, Vector3 signs)
        {
            float determinant = signs.x * signs.y * signs.z;
            float x = rotation.x * determinant * signs.x;
            float y = rotation.y * determinant * signs.y;
            float z = rotation.z * determinant * signs.z;
            Quaternion transformed = new Quaternion(x, y, z, rotation.w);
            float lengthSq = transformed.x * transformed.x + transformed.y * transformed.y +
                             transformed.z * transformed.z + transformed.w * transformed.w;
            if (lengthSq <= 1e-12f)
            {
                return Quaternion.identity;
            }
            return transformed.normalized;
        }

        private bool ApplyFacialPose(FacialPoseClip poseClip, out int appliedCount, out int missingCount)
        {
            appliedCount = 0;
            missingCount = 0;
            if (poseClip == null || poseClip.targets == null || poseClip.targets.Length == 0)
            {
                return false;
            }
            RestoreRestTransforms();
            foreach (FacialPoseTarget targetData in poseClip.targets)
            {
                if (targetData == null || string.IsNullOrEmpty(targetData.path))
                {
                    continue;
                }
                Transform target = ResolvePoseTransform(targetData.path);
                if (target == null)
                {
                    missingCount++;
                    continue;
                }
                if (targetData.position != null && targetData.position.Length >= 3)
                {
                    Vector3 position = new Vector3(
                        targetData.position[0],
                        targetData.position[1],
                        targetData.position[2]);
                    target.localPosition = new Vector3(
                        position.x * poseBasisSigns.x,
                        position.y * poseBasisSigns.y,
                        position.z * poseBasisSigns.z) * poseBasisScale;
                }
                if (targetData.rotation != null && targetData.rotation.Length >= 4)
                {
                    Quaternion rotation = new Quaternion(
                        targetData.rotation[0],
                        targetData.rotation[1],
                        targetData.rotation[2],
                        targetData.rotation[3]);
                    target.localRotation = TransformPoseRotation(rotation, poseBasisSigns);
                }
                appliedCount++;
            }
            if (missingCount > 0)
            {
                Debug.LogWarning("[M8] Facial pose '" + poseClip.name + "' unresolved targets: " + missingCount);
            }
            return appliedCount > 0;
        }

        private FacialPoseClip FindFacialPoseClip(string clipName)
        {
            if (string.IsNullOrEmpty(clipName))
            {
                return null;
            }
            FacialPoseClip pose;
            if (poseClipsByName.TryGetValue(clipName, out pose))
            {
                return pose;
            }
            foreach (KeyValuePair<string, FacialPoseClip> entry in poseClipsByName)
            {
                if (entry.Key.EndsWith(clipName, StringComparison.Ordinal) ||
                    clipName.EndsWith(entry.Key, StringComparison.Ordinal))
                {
                    return entry.Value;
                }
            }
            return null;
        }

        private int FindClipIndex(string clipNameOrSuffix)
        {
            if (string.IsNullOrEmpty(clipNameOrSuffix))
            {
                return -1;
            }
            for (int i = 0; i < availableClips.Length; i++)
            {
                if (string.Equals(availableClips[i].name, clipNameOrSuffix, StringComparison.Ordinal) ||
                    availableClips[i].name.EndsWith(clipNameOrSuffix, StringComparison.Ordinal))
                {
                    return i;
                }
            }
            return -1;
        }

        private void PlayClip(int index)
        {
            if (index < 0 || index >= availableClips.Length)
            {
                return;
            }
            DestroyGraph();
            AnimationClip clip = availableClips[index];
            FacialPoseClip poseClip = FindFacialPoseClip(clip.name);
            int appliedCount = 0;
            int missingCount = 0;
            if (poseClip != null && ApplyFacialPose(poseClip, out appliedCount, out missingCount))
            {
                currentClipIndex = index;
                statusMessage = "Facial clip [" + (index + 1) + "/" + availableClips.Length + "]: " + clip.name +
                                " (applied " + appliedCount + " pose targets" +
                                (missingCount > 0 ? ", " + missingCount + " missing" : "") + ")";
                return;
            }
            if (characterAnimator == null)
            {
                return;
            }
            playableGraph = PlayableGraph.Create("__PLAYABLE_GRAPH_NAME__");
            playableGraph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            AnimationPlayableOutput output = AnimationPlayableOutput.Create(playableGraph, "FacialOutput", characterAnimator);
            currentClipPlayable = AnimationClipPlayable.Create(playableGraph, clip);
            currentClipPlayable.SetApplyFootIK(false);
            currentClipPlayable.SetTime(0.0);
            currentClipPlayable.SetSpeed(0.0);
            // AnimationPlayableOutput is an output endpoint, not an IPlayable input node,
            // so it is bound directly as the output source playable instead of being
            // passed to the graph connect API (single-playable graph topology).
            output.SetSourcePlayable(currentClipPlayable);
            playableGraph.Play();
            // Single-pose clips are evaluated at time 0 with speed 0; use a non-zero manual
            // step so the first animation evaluation is guaranteed to process and apply pose.
            playableGraph.Evaluate(1.0f / 60.0f);
            graphCreated = true;
            currentClipIndex = index;
            statusMessage = "Facial clip [" + (index + 1) + "/" + availableClips.Length + "]: " + clip.name +
                            " (Playable fallback; length=" + clip.length.ToString("0.###") + "s, legacy=" + clip.legacy + ")";
        }

        private void ApplyRestPose()
        {
            DestroyGraph();
            RestoreRestTransforms();
            currentClipIndex = -1;
            statusMessage = "Neutral/rest state restored.";
        }

        private void DestroyGraph()
        {
            if (graphCreated && playableGraph.IsValid())
            {
                playableGraph.Destroy();
            }
            graphCreated = false;
        }

        private void OnDestroy()
        {
            DestroyGraph();
        }

        private void OnGUI()
        {
            GUILayout.BeginArea(new Rect(12, 12, 520, 140), GUI.skin.box);
            GUILayout.Label("M8 character — costume Prototype (runtime/visual NOT_TESTED in container)");
            GUILayout.Label(statusMessage);
            GUILayout.Label("Keys: 0 neutral/rest | 1-9 clips | P/N prev/next | Backquote rest");
            if (availableClips.Length > 0)
            {
                GUILayout.BeginHorizontal();
                if (GUILayout.Button("Rest")) { ApplyRestPose(); }
                if (GUILayout.Button("Prev")) { PlayClip((currentClipIndex - 1 + availableClips.Length) % availableClips.Length); }
                if (GUILayout.Button("Next")) { PlayClip((currentClipIndex + 1 + availableClips.Length) % availableClips.Length); }
                GUILayout.EndHorizontal();
            }
            GUILayout.EndArea();
        }
    }
}
