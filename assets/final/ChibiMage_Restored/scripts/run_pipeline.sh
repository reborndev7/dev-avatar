#!/bin/zsh
# Reproducible end-to-end run. Safe to re-run: only writes inside ChibiMage_Restored/.
# Sources are read-only inputs (Source B zip is extracted to input_B/, the zip itself is untouched).
set -euo pipefail
BLENDER=${BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}
ROOT=${0:A:h:h}
SRC_A=${SRC_A:-$HOME/lnp/dev-avatar/assets/source/chibi_mage_character/chibi_mage_character.fbx}
SRC_A_TEX=${SRC_A_TEX:-$HOME/lnp/dev-avatar/assets/source/chibi_mage_character/textures}
ZIP_B=${ZIP_B:-$HOME/lnp/dev-avatar/assets/source/Meshy_AI_model_1_20261127_animated_mixamo_60fps_All_animation.zip}
STEM_B=Meshy_AI_model_1_20261127_animated_mixamo_60fps_All_animation
RES=${RES:-4096}
cd "$ROOT"
mkdir -p input_B diagnostics intermediate validation
unzip -oq "$ZIP_B" -d input_B
FBX_B="$ROOT/input_B/$STEM_B/$STEM_B.fbx"
run() { "$BLENDER" -b --factory-startup --python "$@" }

echo "== 1. inspect";      run scripts/inspect.py -- "$SRC_A" "$FBX_B" "$ROOT/diagnostics/diagnostic_report.txt" > diagnostics/inspect_log.txt 2>&1
echo "== 1b. previews";    run scripts/preview.py -- "$SRC_A" "$ROOT/diagnostics/A_orig" > diagnostics/prevA.log 2>&1
                           run scripts/preview.py -- "$FBX_B" "$ROOT/diagnostics/B_asis" > diagnostics/prevB.log 2>&1
echo "== 2. align + UV";   run scripts/analyze_align_uv.py -- "$SRC_A" "$FBX_B" "$ROOT/diagnostics/align_uv.json" > diagnostics/align.log 2>&1
echo "== 2b. exact dist";  run scripts/check_rays.py -- "$SRC_A" "$FBX_B" "$ROOT/diagnostics/align_uv.json" > diagnostics/check_rays.log 2>&1
echo "== 3. restore";      run scripts/restore.py -- "$SRC_A" "$FBX_B" "$SRC_A_TEX" "$ROOT/diagnostics/align_uv.json" "$ROOT" $RES > intermediate/restore_stdout.log 2>&1
echo "== 4. validate";     run scripts/validate.py -- "$ROOT/ChibiMage_Restored_Animated.blend" "$ROOT/ChibiMage_Restored_Animated.fbx" "$SRC_A" "$ROOT/diagnostics/align_uv.json" "$ROOT/validation" > validation/validate_stdout.log 2>&1
grep "\[restore\]" intermediate/restore_stdout.log
echo "done"
