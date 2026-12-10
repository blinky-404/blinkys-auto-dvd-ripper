#!/bin/sh
TARGET="/etc/services.d/autodiscripper/run"
[ -f "$TARGET" ] || exit 0
grep -q "rip_filtered_titles" "$TARGET" && exit 0

cat << 'HELPER' > /tmp/rip_helper.sh
rip_filtered_titles() {
  R_SRC="$1"
  R_OUT="$2"
  R_MODE="movie"
  R_TV_MIN=15
  R_MOV_MIN=40
  if [ -f /storage/organizer.conf ]; then
    while IFS='=' read -r k v; do
      v=$(echo "$v" | tr -d "\"'\r")
      case "$k" in
        DISC_MODE) [ -n "$v" ] && R_MODE="$v" ;;
        TV_MIN_RIP_MINS) [ -n "$v" ] && R_TV_MIN="$v" ;;
        MOVIE_MIN_RIP_MINS) [ -n "$v" ] && R_MOV_MIN="$v" ;;
      esac
    done < /storage/organizer.conf
  fi
  if [ "$R_MODE" = "tv" ]; then
    R_MIN=$((R_TV_MIN * 60))
    R_MAX=4680
    log "[max_length] TV Mode active: scanning titles for ${R_MIN}s..${R_MAX}s (skipping >78m Play-All tracks)..."
    R_TIDS=$($MAKEMKV_CLI -r info "$R_SRC" 2>/dev/null | awk -F',' -v min="$R_MIN" -v max="$R_MAX" '
      /^TINFO:[0-9]+,9,0,/ {
        split($1, a, ":"); id = a[2]
        gsub(/"/, "", $4)
        split($4, t, ":")
        sec = (t[1] * 3600) + (t[2] * 60) + t[3]
        if (sec >= min && sec <= max) printf "%s ", id
      }
    ')
    if [ -n "$(echo "$R_TIDS" | tr -d ' ')" ]; then
      log "[max_length] Ripping filtered episode title IDs: $R_TIDS"
      RC=0
      for TID in $R_TIDS; do
        $MAKEMKV_CLI $(echo "$(echo "$MAKEMKV_COMMON_OPTS" | sed "s/--minlength=[0-9]*//g")" | sed "s/--minlength=[0-9]*//g") --minlength="$R_MIN" mkv "$R_SRC" "$TID" "$R_OUT" | process_makemkvcon_output "$R_SRC" || RC=$?
      done
      return $RC
    fi
  fi
  R_MIN=$((R_MOV_MIN * 60))
  $MAKEMKV_CLI $(echo "$(echo "$MAKEMKV_COMMON_OPTS" | sed "s/--minlength=[0-9]*//g")" | sed "s/--minlength=[0-9]*//g") --minlength="$R_MIN" mkv "$R_SRC" all "$R_OUT" | process_makemkvcon_output "$R_SRC"
}
HELPER

awk '
  /^log\(\)/ { print; while ((getline line < "/tmp/rip_helper.sh") > 0) print line; next }
  /\$MAKEMKV_CLI \$(echo "$(echo "$MAKEMKV_COMMON_OPTS" | sed "s/--minlength=[0-9]*//g")" | sed "s/--minlength=[0-9]*//g") mkv "\$SRC" all "\$OUTPUT_DIR"/ {
    print "        rip_filtered_titles \"$SRC\" \"$OUTPUT_DIR\""
    next
  }
  { print }
' "$TARGET" > /tmp/autodiscripper.patched && cat /tmp/autodiscripper.patched > "$TARGET" && chmod +x "$TARGET"
rm -f /tmp/rip_helper.sh /tmp/autodiscripper.patched
echo "[cont-init] 99-max-length.sh: Patched autodiscripper with live TV/Movie Min+Max length filter."
