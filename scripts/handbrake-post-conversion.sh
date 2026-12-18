#!/bin/sh
CONVERSION_STATUS="$1"
OUTPUT_FILE="$2"
SOURCE_FILE="$3"

if [ "$CONVERSION_STATUS" = "0" ] && [ -n "$OUTPUT_FILE" ] && [ -s "$OUTPUT_FILE" ]; then

  RAW_PARENT=$(basename "$(dirname "$SOURCE_FILE")")
  PARENT_DIR=$(echo "$RAW_PARENT" | tr -cd '[:alnum:] ._-' | sed 's/^ *//;s/ *$//')
  LOWER_DIR=$(echo "$PARENT_DIR" | tr '[:upper:]' '[:lower:]' | tr -d ' _-')
  case "$LOWER_DIR" in
    ""|watch|dvd|dvdvideo|videots|bdmv|disc|disc1|disc2|disk|untitled|unknown|unidentified|volume|movie|video|main|season*)
      ;;
    *)
      OUT_DIR=$(dirname "$OUTPUT_FILE")
      OUT_BASE=$(basename "$OUTPUT_FILE")
      NORM_PD=$(printf "%s" "$PARENT_DIR" | sed -E 's/^[_ ]+//; s/^the[_ ]+//I; s/_?(#[0-9a-f]{3,6}|cd[0-9]{2,4})$//I' | tr -cd '[:alnum:]' | tr '[:upper:]' '[:lower:]')
      NORM_OB=$(printf "%s" "$OUT_BASE" | sed -E 's/^[_ ]+//; s/^the[_ ]+//I; s/_?(#[0-9a-f]{3,6}|cd[0-9]{2,4})$//I' | tr -cd '[:alnum:]' | tr '[:upper:]' '[:lower:]')
      case "$NORM_OB" in
        "$NORM_PD"*) ;;
        *)
          NEW_OUT="$OUT_DIR/${PARENT_DIR} - ${OUT_BASE}"
          mv -f "$OUTPUT_FILE" "$NEW_OUT" && OUTPUT_FILE="$NEW_OUT"
          echo "[post_conversion] Renamed with disc folder: $OUTPUT_FILE"
          ;;
      esac
      ;;
  esac

  if [ -n "$SOURCE_FILE" ] && [ -f "$SOURCE_FILE" ]; then
    SRC_DIR=$(dirname "$SOURCE_FILE")
    rm -f "$SOURCE_FILE" && echo "[post_conversion] Deleted source MKV: $SOURCE_FILE"
    if [ "$SRC_DIR" != "/watch" ] && [ -d "$SRC_DIR" ]; then
      [ -z "$(find "$SRC_DIR" -type f ! -name ".disc_mode" | head -n 1)" ] && rm -f "$SRC_DIR/.disc_mode"; rmdir "$SRC_DIR" 2>/dev/null && echo "[post_conversion] Removed empty disc folder: $SRC_DIR"; rmdir "$(dirname "$SRC_DIR")" 2>/dev/null || true
    fi
  fi

  TRIGGER="/output/.trigger_organizer"
  touch "$TRIGGER"
  echo "[post_conversion] Encode complete: $OUTPUT_FILE — waiting for ripper-ui organizer..."
  TRIES=0
  while [ -f "$TRIGGER" ] && [ "$TRIES" -lt 300 ]; do
    TRIES=$((TRIES + 1))
    sleep 2
  done
  echo "[post_conversion] Organizer finished (polls=$TRIES) — resuming HandBrake queue."
fi
