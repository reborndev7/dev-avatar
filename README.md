# Dev — desktop avatar assistant

Personal desktop assistant widget: an original chibi sorcerer avatar (based on my own face) shown as an Electron overlay.

## Contents
- `public/models/dev-animated.glb` – standing model, Mixamo-rigged (10k tris, 2K WebP textures) with 11 clips: Agree_Gesture, All_Night_Dance, Arise, Boom_Dance, Casual_Walk, Dead, Idle, Running, Triple_Combo_Attack, Walking, You_Groove. Exported from `~/Downloads/ChibiMage_Restored/` (`scripts/export_glb.py`).
- `public/models/standing.glb` – original unrigged A-pose export (~1.6M tris); no longer loaded
- `public/models/sitting.glb` – meditating model, ribbons and halo ring removed, Draco + WebP (6.6 MB)
- `public/models/sitting-compatible.glb` – same sitting model without Draco, JPEG textures (for viewers)
- `src/components/Avatar.tsx` – React Three Fiber component: dissolve transition standing -> sitting, float/bob, cyan aura while `thinking`, skeleton clips (cross-faded, kept in place), head-follow on the Head bone

## Run
```
brew install whisper-cpp
curl -L -o whisper/ggml-base.en.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
npm install
npm start
```
Claude CLI must be logged in (`claude` then `/login`). For webpage control, the Claude in Chrome extension must be installed and connected.

- Click avatar or press ⌥Space: talk. It stops listening after ~1.2 s of silence.
- Same click while thinking cancels; while speaking it stops the speech.
- Drag avatar anywhere (any screen); its spot is remembered. Right-click: open chat, new conversation, voice, Animations (every clip, plus Stop), quit.
- Ask it to dance any way ("show me how you dance", "bust a move", "let's see your moves"): plays a random dance clip locally, no Claude call. Matcher: `src/commands.ts`, check with `node scripts/check-commands.ts`.
- After 5 min in idle with no interaction the Idle clip loops until you click, talk or right-click (`IDLE_ANIM_AFTER_MS` in `src/App.tsx`).
- Click the speech cloud (or right-click › Open chat) for the full conversation; you can also type there. `public/portrait.png` is a render of the model. Size: `SCALE` in `electron/main.cjs`.
- Voice menu lists every English voice Apple's speech API can use, Premium/Enhanced first (download them in Settings › Accessibility › Spoken Content › System Voice › Manage Voices). `native/devsay` is built on first `npm start`; rerun `npm run build:native` after editing it.

Flow: mic → `src/recorder.ts` (16 kHz WAV) → `whisper-cli` → `claude -p --chrome` (Sonnet, low effort, your global hooks/plugins/connectors off, streamed) → each finished sentence → WAV via `native/devsay` or `say` → `src/player.ts` plays it and its loudness drives the mouth.
Allowed tools live in `ALLOWED_TOOLS` in `electron/main.cjs`; anything else is refused.

## Setup notes
- Copy `node_modules/three/examples/jsm/libs/draco/` to `public/draco/` so the Draco decoder loads offline in Electron.
- Window: transparent, frameless, alwaysOnTop, skipTaskbar; `setIgnoreMouseEvents(true, { forward: true })` except over the avatar.
- Cursor follow: main polls `screen.getCursorScreenPoint()` ~30 Hz; the skeleton's Head bone turns (faded out during clips other than Idle), eyes blink via shader-painted lids. Calibration lives in `STANDING_RIG` in Avatar.tsx; check with `#yaw=0.5&pitch=0.2&blink=1` in the page URL.

## Next steps
- Reduce both models to ~50k tris and 2K textures.
- Split head and astrolabe into separately pivoted parts for head tracking and astrolabe spin.
- Scaffold the Electron + R3F app around `Avatar.tsx`.
