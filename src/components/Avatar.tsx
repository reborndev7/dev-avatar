import * as THREE from 'three'
import { useGLTF } from '@react-three/drei'
import { useFrame } from '@react-three/fiber'
import { useEffect, useMemo, useRef, type MutableRefObject } from 'react'
import { clone as cloneSkinned } from 'three/examples/jsm/utils/SkeletonUtils.js'

// Electron runs offline: copy node_modules/three/examples/jsm/libs/draco/* into your
// public folder as /draco/ so the decoder is loaded locally instead of from a CDN.
const DRACO_PATH = './draco/'

type AvatarProps = {
  standingUrl: string
  sittingUrl: string
  thinking: boolean
  /** Seconds for the full stand -> sit swap */
  transitionSec?: number
  /** Aura and dissolve-edge color */
  auraColor?: THREE.ColorRepresentation
  /** How high the sitting model floats while thinking (scene units) */
  floatHeight?: number
  /** Where to look, radians: yaw (+ = avatar's left / screen right), pitch (+ = down) */
  look?: MutableRefObject<{ yaw: number; pitch: number }>
  /** 0..1 voice loudness; opens the mouth (lip sync) */
  mouth?: { value: number }
  /** Clip to play on the rigged standing model; bump seq to (re)start. name null = back to rest pose. */
  anim?: { name: string | null; loop: boolean; seq: number }
  /** Called once with the standing model's clip names */
  onClips?: (names: string[]) => void
  /** A non-looping clip finished */
  onAnimDone?: () => void
}

const STANDING_HEIGHT = 1.9 // scene units; the camera framing in App.tsx is built around this
const FADE = 0.35 // s cross-fade between clips

// ponytail: eyeball-calibrated against front renders (same proportions as the original standing.glb); tweak if lids look off.
const STANDING_RIG: Rig = {
  eyes: [
    [-0.055, 0.763, 0.037, 0.031],
    [0.061, 0.763, 0.037, 0.031],
  ],
  eyeFrontZ: 0,
  mouth: [0.008, 0.697, 0.024, 0.017],
  skin: '#e8b596',
  lash: '#3a2420',
}

// Debug: #yaw=0.5&pitch=0.2&blink=1 freezes the pose (used for calibration renders).
const DEBUG = Object.fromEntries(new URLSearchParams(location.hash.slice(1))) as Record<string, string>

/**
 * Eyes and mouth are painted in the texture, so blinking paints skin-coloured lids over two ellipses
 * and lip sync paints an opening under the lip line. Both use bind-pose positions, so they follow the
 * face while the skeleton animates. (Head turning is done on the skeleton's Head bone.)
 * All values are fractions of model height, measured from the bbox center-x / bottom / center-z.
 * ponytail: hand-calibrated per model; re-measure if the model changes.
 */
export type Rig = {
  eyes: [number, number, number, number][] // [x, y, rx, ry]
  eyeFrontZ: number // only paint lids on the front of the face
  mouth: [number, number, number, number] // [x, y of the lip line, half-width, max open height]
  skin: THREE.ColorRepresentation
  lash: THREE.ColorRepresentation
}

type DissolveUniforms = {
  uDissolve: { value: number }
  uEdgeColor: { value: THREE.Color }
  uMinY: { value: number }
  uMaxY: { value: number }
  uBlink: { value: number }
  uEyeL: { value: THREE.Vector4 }
  uEyeR: { value: THREE.Vector4 }
  uEyeZ: { value: number }
  uSkin: { value: THREE.Color }
  uLash: { value: THREE.Color }
  uAura: { value: number }
  uMouth: { value: number }
  uMouthP: { value: THREE.Vector4 }
}

const LID_GLSL = /* glsl */ `
  uniform float uBlink;
  uniform vec4 uEyeL;
  uniform vec4 uEyeR;
  uniform float uEyeZ;
  uniform vec3 uSkin;
  uniform vec3 uLash;
  uniform float uMouth;
  uniform vec4 uMouthP;
  // Mouth opening hangs down from the lip line; returns coverage and depth (0 at edge .. 1 in middle).
  vec2 mouthOpen(vec3 p){
    if (uMouth <= 0.01 || p.z < uEyeZ) return vec2(0.0);
    float h = uMouthP.w * uMouth;
    vec2 e = (p.xy - uMouthP.xy) / vec2(uMouthP.z * (1.0 - 0.2 * uMouth), h);
    float d = dot(e, e);
    float below = 1.0 - smoothstep(-0.05, 0.1, e.y); // half-ellipse under the lip line
    return vec2((1.0 - smoothstep(0.8, 1.0, d)) * below, 1.0 - d);
  }
  // 0 = open, 1 = lid fully down. Returns lid coverage and lash-line strength.
  vec2 lid(vec4 eye, vec3 p){
    vec2 e = (p.xy - eye.xy) / eye.zw;
    if (dot(e, e) > 1.0 || p.z < uEyeZ || uBlink <= 0.0) return vec2(0.0);
    float line = 1.0 - 2.0 * uBlink;
    float cover = step(line, e.y);
    float lash = 1.0 - smoothstep(0.0, 0.18, abs(e.y - line));
    return vec2(cover, lash);
  }
`

const NOISE_GLSL = /* glsl */ `
  varying vec3 vPosW;
  uniform float uDissolve;
  uniform vec3 uEdgeColor;
  uniform float uMinY;
  uniform float uMaxY;
  uniform float uAura;
  float hash3(vec3 p){ p=fract(p*0.3183099+0.1); p*=17.0; return fract(p.x*p.y*p.z*(p.x+p.y+p.z)); }
  float noise3(vec3 x){
    vec3 i=floor(x); vec3 f=fract(x); f=f*f*(3.0-2.0*f);
    return mix(mix(mix(hash3(i),hash3(i+vec3(1,0,0)),f.x),mix(hash3(i+vec3(0,1,0)),hash3(i+vec3(1,1,0)),f.x),f.y),
               mix(mix(hash3(i+vec3(0,0,1)),hash3(i+vec3(1,0,1)),f.x),mix(hash3(i+vec3(0,1,1)),hash3(i+vec3(1,1,1)),f.x),f.y),f.z);
  }
`

/** Clones a GLTF scene (skeleton-aware), grounds it at y=0, centers it, and adds a dissolve effect to every material. */
function useDissolveModel(url: string, edgeColor: THREE.Color, rig?: Rig) {
  const gltf = useGLTF(url, DRACO_PATH)

  return useMemo(() => {
    const root = cloneSkinned(gltf.scene)
    // Skinned bounds are computed from bone matrices, which a fresh clone hasn't filled yet.
    root.updateMatrixWorld(true)
    root.traverse((o) => (o as THREE.SkinnedMesh).isSkinnedMesh && (o as THREE.SkinnedMesh).skeleton.update())
    const box = new THREE.Box3().setFromObject(root)
    const center = box.getCenter(new THREE.Vector3())
    root.position.set(-center.x, -box.min.y, -center.z)

    const uniforms: DissolveUniforms = {
      uDissolve: { value: 0 },
      uEdgeColor: { value: edgeColor },
      uMinY: { value: 0 },
      uMaxY: { value: box.max.y - box.min.y },
      uBlink: { value: 0 },
      uEyeL: { value: new THREE.Vector4(0, 0, 1, 1) },
      uEyeR: { value: new THREE.Vector4(0, 0, 1, 1) },
      uEyeZ: { value: 1e9 },
      uSkin: { value: new THREE.Color(rig?.skin ?? 0) },
      uLash: { value: new THREE.Color(rig?.lash ?? 0) },
      uAura: { value: 0 },
      uMouth: { value: 0 },
      uMouthP: { value: new THREE.Vector4(0, -1e9, 1, 1) },
    }

    root.traverse((obj) => {
      const mesh = obj as THREE.Mesh
      if (!mesh.isMesh) return
      mesh.frustumCulled = false // skinned poses can leave the bind-pose bounds
      if (rig) {
        // Rig values are in mesh-local units (quantized positions, Y up, uniform scale).
        mesh.geometry.computeBoundingBox()
        const b = mesh.geometry.boundingBox!
        const h = b.max.y - b.min.y
        const cx = (b.min.x + b.max.x) / 2
        const cz = (b.min.z + b.max.z) / 2
        const eye = (i: number) => {
          const [x, y, rx, ry] = rig.eyes[i]
          return new THREE.Vector4(cx + x * h, b.min.y + y * h, rx * h, ry * h)
        }
        uniforms.uEyeL.value = eye(0)
        uniforms.uEyeR.value = eye(1)
        uniforms.uEyeZ.value = cz + rig.eyeFrontZ * h
        const [mx, my, mw, mh] = rig.mouth
        uniforms.uMouthP.value.set(cx + mx * h, b.min.y + my * h, mw * h, mh * h)
      }
      const mat = (mesh.material as THREE.MeshStandardMaterial).clone()
      mat.onBeforeCompile = (shader) => {
        Object.assign(shader.uniforms, uniforms)
        shader.vertexShader = shader.vertexShader
          .replace('#include <common>', `#include <common>\nvarying vec3 vPosW;\nvarying vec3 vRest;`)
          .replace('#include <begin_vertex>', '#include <begin_vertex>\nvRest = position;')
          .replace(
            '#include <project_vertex>',
            '#include <project_vertex>\nvPosW = (modelMatrix * vec4(transformed, 1.0)).xyz;'
          )
        shader.fragmentShader = shader.fragmentShader
          .replace('#include <common>', `#include <common>\nvarying vec3 vRest;\n${NOISE_GLSL}\n${LID_GLSL}`)
          .replace(
            '#include <map_fragment>',
            `#include <map_fragment>
             vec2 lidL = lid(uEyeL, vRest);
             vec2 lidR = lid(uEyeR, vRest);
             vec2 lidC = max(lidL, lidR);
             diffuseColor.rgb = mix(diffuseColor.rgb, mix(uSkin, uLash, lidC.y), lidC.x);
             vec2 mo = mouthOpen(vRest);
             diffuseColor.rgb = mix(diffuseColor.rgb, mix(vec3(0.07, 0.02, 0.02), vec3(0.30, 0.08, 0.08), clamp(mo.y, 0.0, 1.0) * 0.35), mo.x);`
          )
          .replace(
            '#include <normal_fragment_maps>',
            // drop the eye's normal-map detail under the lid so the iris doesn't ghost through
            '#include <normal_fragment_maps>\nnormal = normalize(mix(normal, nonPerturbedNormal, lidC.x));'
          )
          .replace(
            '#include <clipping_planes_fragment>',
            `#include <clipping_planes_fragment>
             float hNorm = clamp((vPosW.y - uMinY) / max(uMaxY - uMinY, 0.0001), 0.0, 1.0);
             float dn = noise3(vPosW * 9.0) * 0.75 + (1.0 - hNorm) * 0.25;
             if (dn < uDissolve) discard;`
          )
          .replace(
            '#include <emissivemap_fragment>',
            `#include <emissivemap_fragment>
             float edge = (1.0 - smoothstep(uDissolve, uDissolve + 0.05, dn)) * step(0.001, uDissolve);
             totalEmissiveRadiance += uEdgeColor * edge * 4.0;
             // Aura rim: glow along the silhouette while thinking.
             float rim = pow(1.0 - abs(dot(normal, normalize(vViewPosition))), 4.0);
             totalEmissiveRadiance += uEdgeColor * rim * uAura * 1.2;`
          )
      }
      mat.customProgramCacheKey = () => 'dev-dissolve'
      mesh.material = mat
    })

    return { root, uniforms, animations: gltf.animations }
  }, [gltf, edgeColor])
}

/** Mixamo clips can walk/lunge away from the spot: keep only the hips' vertical motion so the avatar stays framed. */
function inPlace(clip: THREE.AnimationClip, hips: THREE.Object3D) {
  const c = clip.clone()
  const up = new THREE.Vector3(0, 1, 0).applyQuaternion(hips.parent!.getWorldQuaternion(new THREE.Quaternion()).invert())
  const rest = hips.position.clone()
  const p = new THREE.Vector3()
  for (const t of c.tracks) {
    if (t.name !== `${hips.name}.position`) continue
    for (let i = 0; i < t.values.length; i += 3) {
      const h = p.fromArray(t.values, i).sub(rest).dot(up)
      p.copy(rest).addScaledVector(up, h).toArray(t.values, i)
    }
  }
  return c
}

const clamp01 = (x: number) => Math.min(1, Math.max(0, x))
const ease = (x: number) => x * x * (3 - 2 * x)

export function Avatar({
  standingUrl,
  sittingUrl,
  thinking,
  transitionSec = 1.4,
  auraColor = '#3dff7a',
  floatHeight = 0.18,
  look,
  mouth,
  anim,
  onClips,
  onAnimDone,
}: AvatarProps) {
  const color = useMemo(() => new THREE.Color(auraColor), [auraColor])
  const standing = useDissolveModel(standingUrl, color, STANDING_RIG)
  const sitting = useDissolveModel(sittingUrl, color)

  const standingGroup = useRef<THREE.Group>(null!)
  const sittingGroup = useRef<THREE.Group>(null!)
  const progress = useRef(0) // 0 = standing, 1 = sitting
  const time = useRef(0)
  const auraStrength = useRef(0)
  const head = useRef({ yaw: 0, pitch: 0 })
  const nextBlink = useRef(2)
  const euler = useMemo(() => new THREE.Euler(0, 0, 0, 'YXZ'), [])
  const qLook = useMemo(() => new THREE.Quaternion(), [])
  const qParent = useMemo(() => new THREE.Quaternion(), [])

  // Normalize the rigged model to the height the camera framing expects (dissolve gradient too).
  const fit = useMemo(() => {
    const k = STANDING_HEIGHT / standing.uniforms.uMaxY.value
    standing.uniforms.uMaxY.value = STANDING_HEIGHT
    return k
  }, [standing])

  // Skeleton animation: one mixer on the standing model, clips made in-place.
  const rig = useMemo(() => {
    const mixer = new THREE.AnimationMixer(standing.root)
    standing.root.updateMatrixWorld(true)
    const hips = standing.root.getObjectByName('mixamorigHips')
    const headBone = standing.root.getObjectByName('mixamorigHead')
    const clips = new Map(standing.animations.map((c) => [c.name, hips ? inPlace(c, hips) : c]))
    // Bind pose, saved as local transforms. (skeleton.pose() assumes an un-rotated armature node; Mixamo's isn't.)
    const bones = standing.root.getObjectsByProperty('isBone', true)
    const rest = bones.map((b) => [b.position.clone(), b.quaternion.clone(), b.scale.clone()] as const)
    const restPose = () => bones.forEach((b, i) => (b.position.copy(rest[i][0]), b.quaternion.copy(rest[i][1]), b.scale.copy(rest[i][2])))
    return { mixer, clips, headBone, headRest: headBone?.quaternion.clone(), restPose }
  }, [standing])
  const current = useRef<THREE.AnimationAction | null>(null)
  const wasRunning = useRef(false)
  const lookWeight = useRef(1)
  const doneRef = useRef(onAnimDone)
  doneRef.current = onAnimDone

  useEffect(() => onClips?.([...rig.clips.keys()]), [rig])
  useEffect(() => {
    const done = (e: { action: THREE.AnimationAction }) => e.action === current.current && doneRef.current?.()
    rig.mixer.addEventListener('finished', done)
    return () => rig.mixer.removeEventListener('finished', done)
  }, [rig])
  useEffect(() => {
    const clip = anim?.name ? rig.clips.get(anim.name) : undefined
    const next = clip ? rig.mixer.clipAction(clip) : null
    const prev = current.current
    if (next) {
      next.reset()
      next.setLoop(anim!.loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity)
      next.clampWhenFinished = true
      if (prev && prev !== next) next.crossFadeFrom(prev, FADE, false).play()
      else next.fadeIn(prev ? 0 : FADE).play()
    } else prev?.fadeOut(FADE)
    current.current = next
  }, [anim?.seq, rig])

  useFrame((_, dt) => {
    time.current += dt
    const dir = thinking || DEBUG.thinking ? 1 : -1
    progress.current = clamp01(progress.current + (dir * dt) / transitionSec)
    const e = ease(progress.current)

    // Standing dissolves out over the first 60%, sitting materializes over the last 60%.
    const standOut = clamp01(e / 0.6)
    const sitIn = clamp01((e - 0.4) / 0.6)

    standing.uniforms.uDissolve.value = standOut
    sitting.uniforms.uDissolve.value = 1 - sitIn
    standingGroup.current.visible = standOut < 1
    sittingGroup.current.visible = sitIn > 0

    // Lift and gentle bob while meditating.
    const bob = Math.sin(time.current * 1.6) * 0.03 * sitIn
    sittingGroup.current.position.y = floatHeight * ease(sitIn) + bob

    auraStrength.current = clamp01((e - 0.6) / 0.4)
    sitting.uniforms.uAura.value = auraStrength.current * (0.8 + 0.2 * Math.sin(time.current * 2.2))

    // Skeleton clips. When the last clip has faded out, snap back to the bind (A-) pose.
    rig.mixer.update(dt)
    // "Running" = still posing the skeleton. Not isRunning(): a clamped clip pauses on its last frame when it ends,
    // and snapping to rest then (before the fade-out starts) flashed the A-pose for a frame.
    const running = [...rig.clips.values()].some((c) => {
      const a = rig.mixer.existingAction(c)
      return !!a && a.isScheduled() && a.getEffectiveWeight() > 0
    })
    if (wasRunning.current && !running) rig.restPose()
    wasRunning.current = running
    const clipName = current.current?.getClip().name
    // Cursor-follow fades out while a clip (other than the calm Idle loop) drives the body.
    const wantLook = !running || clipName === 'Idle' ? 1 : 0
    lookWeight.current += (wantLook - lookWeight.current) * (1 - Math.exp(-dt * 4))

    // Head follows the cursor with a little lag; body turns a quarter as much.
    const target = DEBUG.yaw || DEBUG.pitch ? { yaw: +DEBUG.yaw || 0, pitch: +DEBUG.pitch || 0 } : look?.current
    const k = 1 - Math.exp(-dt * 6)
    head.current.yaw += ((target?.yaw ?? 0) - head.current.yaw) * k
    head.current.pitch += ((target?.pitch ?? 0) - head.current.pitch) * k
    const w = lookWeight.current
    euler.set(head.current.pitch * w, head.current.yaw * 0.8 * w, 0)
    const hb = rig.headBone
    if (hb && rig.headRest) {
      if (!running) hb.quaternion.copy(rig.headRest) // nothing else writes the bone then: don't accumulate
      // World-space look rotation applied in the bone's parent space: q' = P^-1 * look * P * q
      hb.parent!.getWorldQuaternion(qParent)
      qLook.setFromEuler(euler).multiply(qParent).premultiply(qParent.invert())
      hb.quaternion.premultiply(qLook)
    }
    standingGroup.current.rotation.y = head.current.yaw * 0.25 * w

    // Breathing (only in the rest pose; clips breathe on their own).
    standingGroup.current.scale.y = running ? 1 : 1 + Math.sin(time.current * 2.1) * 0.006

    // Blink every 2-6 s, ~150 ms close+open, sometimes a double blink.
    let blink = 0
    const since = time.current - nextBlink.current
    if (since > 0) {
      blink = Math.sin(Math.min(since / 0.15, 1) * Math.PI)
      if (since > 0.15) nextBlink.current = time.current + (Math.random() < 0.2 ? 0.12 : 2 + Math.random() * 4)
    }
    standing.uniforms.uBlink.value = DEBUG.blink ? +DEBUG.blink : blink

    // Lip sync: follow loudness, opening fast and closing a bit slower so it doesn't flutter.
    const want = DEBUG.mouth ? +DEBUG.mouth : (mouth?.value ?? 0)
    const cur = standing.uniforms.uMouth.value
    standing.uniforms.uMouth.value = cur + (want - cur) * (1 - Math.exp(-dt * (want > cur ? 30 : 14)))
  })

  return (
    <group>
      <group ref={standingGroup}>
        <group scale={fit}>
          <primitive object={standing.root} />
        </group>
      </group>
      <group ref={sittingGroup}>
        <primitive object={sitting.root} />
      </group>
    </group>
  )
}

useGLTF.preload('./models/dev-animated.glb', DRACO_PATH)
useGLTF.preload('./models/sitting.glb', DRACO_PATH)
