#!/usr/bin/env bash
#
# Layer-level leak scan for the PUBLIC demo images (backend AND frontend).
#
# Why layer tarballs and not `docker run ... find`: the merged/final
# filesystem hides files that were added in one layer and deleted in a later
# one ("rm in a later layer"). Those files are still physically present in the
# image's layer blobs and would ship to anyone who pulls the image. So we
# `docker save` each image and inspect EVERY layer blob directly — both its tar
# listing (to catch real-only file PATHS) and its extracted contents (to catch
# real-only marker STRINGS).
#
# Both images are scanned because the demo bundle pushes BOTH publicly.
#
# Markers were validated in three directions before being trusted: each is
# (a) present in the real proprietary package's source, (b) absent from the
# build-time stub that replaces it in the public image, and (c) absent from
# the third-party code that legitimately ships in the images (host venv/ and
# node_modules/ checked to zero) so a bundled LLM library cannot false-positive.
#
# NOTE: the marker names below are redacted/generic examples for this public
# exhibit, not the actual proprietary package/path/string names used in
# production — the scanning technique is the point, not the literal values.
set -euo pipefail

# Images to scan (override by passing one or more image refs as args).
if [ "$#" -gt 0 ]; then
  IMAGES=("$@")
else
  IMAGES=(
    "registry.example.com/demo-backend:latest"
    "registry.example.com/demo-frontend:latest"
  )
fi

# Real-only FILE PATHS — files that exist in the real proprietary package but
# NOT in the stub. Matched against each layer's tar listing. (These cover the
# real-only modules; the stub's same-named files, e.g. core.py, are caught by
# the CONTENT markers below instead.) Generic/redacted examples:
PATH_MARKERS=(
  "proprietary_pkg/engine_core.py"
  "proprietary_pkg/model_loader.py"
  "proprietary_pkg/settings.py"
  "proprietary_pkg/pkg_logging.py"
  "proprietary_pkg/prompts/"
)

# Real-only CONTENT STRINGS — distinctive identifiers/phrases from the real
# proprietary source, chosen so that EVERY real module the stub also carries
# at the same path (e.g. core.py, batch_processor.py, llm_wrapper.py,
# llm_providers.py, preset.py) has at least one marker, and none collides
# with the stub or with bundled third-party code. Generic/redacted examples
# of the mapping, matching the structure used in production:
#   core.py            -> a distinctive internal class/function name
#   batch_processor.py -> a distinctive internal helper function name
#   llm_wrapper.py      -> a distinctive wrapper class name
#   llm_providers.py    -> a distinctive base-class name
#   preset.py           -> a distinctive docstring phrase
#   prompts/*.txt        -> distinctive prompt boilerplate phrases
#
# NOTE ON MARKER SELECTION: markers must be validated against the BUILT IMAGE's
# dependencies, not the host venv — the image installs the full requirements.txt
# (langchain, transformers, ...) which the host venv may lack. Candidates that
# collide with a bundled third-party library (e.g. a common helper name that
# also exists in a vendored LLM SDK) get rejected in favor of underscore/domain
# identifiers that cannot appear in generic LLM libraries.
CONTENT_MARKERS=(
  "proprietary_engine_core"
  "ProprietaryEngineCore"
  "run_internal_analysis_stage"
  "You are following the INTERNAL PROCESSING RULES"
  "_dedupe_internal_batch_results"
  "ProprietaryOutputWrapper"
  "ProprietaryLLMProviderBase"
  "CONFIDENTIAL PROMPT BOILERPLATE"
  "the internal sample edition"
)

OVERALL_DIRTY=0

scan_image() {
  local IMG="$1"
  echo "==> Scanning image: $IMG"
  if ! docker image inspect "$IMG" >/dev/null 2>&1; then
    echo "FATAL: image not found locally: $IMG" >&2
    OVERALL_DIRTY=1
    return
  fi

  local TMP
  TMP="$(mktemp -d)"
  # shellcheck disable=SC2064
  trap "rm -rf '$TMP'" RETURN

  local SAVE="$TMP/img.tar"
  docker save "$IMG" -o "$SAVE"
  mkdir -p "$TMP/save"
  tar -xf "$SAVE" -C "$TMP/save"

  local DIRTY=0
  local LISTING="$TMP/all-layer-paths.txt"
  : > "$LISTING"
  mkdir -p "$TMP/merged"

  # A docker-save archive is either legacy (<hash>/layer.tar + manifest.json) or
  # OCI/containerd (blobs/sha256/<hash>, gzip-compressed, no extension). Rather
  # than guess the layout, treat EVERY regular file in the save as a candidate
  # and keep the ones that `tar` can actually read (tar auto-detects gzip).
  local LAYER_COUNT=0
  local cand
  while IFS= read -r cand; do
    if tar -tf "$cand" >/dev/null 2>&1; then
      LAYER_COUNT=$((LAYER_COUNT + 1))
      tar -tf "$cand" 2>/dev/null >> "$LISTING" || true
      tar -xf "$cand" -C "$TMP/merged" 2>/dev/null || true
    fi
  done < <(find "$TMP/save" -type f)

  echo "    inspected $LAYER_COUNT layer blob(s)"

  local m
  # --- Path-marker scan (tar listings across all layers) ---
  for m in "${PATH_MARKERS[@]}"; do
    if grep -qF "$m" "$LISTING"; then
      echo "DIRTY: real-pipeline PATH present in a layer: $m"
      DIRTY=1
    fi
  done

  # --- Content-marker scan (extracted contents of all layers) ---
  for m in "${CONTENT_MARKERS[@]}"; do
    if grep -rqF "$m" "$TMP/merged" 2>/dev/null; then
      echo "DIRTY: real-pipeline STRING present in a layer: [$m]"
      grep -rlF "$m" "$TMP/merged" 2>/dev/null | sed 's/^/         at: /' | head
      DIRTY=1
    fi
  done

  if [ "$DIRTY" -eq 0 ]; then
    echo "    CLEAN: no pipeline code, prompts, or markers in any layer of $IMG"
  else
    echo "    DIRTY: leak detected in $IMG"
    OVERALL_DIRTY=1
  fi
}

for img in "${IMAGES[@]}"; do
  scan_image "$img"
done

echo "----------------------------------------------------------------------"
if [ "$OVERALL_DIRTY" -eq 0 ]; then
  echo "CLEAN: all scanned images are free of pipeline code, prompts, and markers"
  exit 0
else
  echo "DIRTY: pipeline leak detected — do NOT push these images."
  exit 1
fi
