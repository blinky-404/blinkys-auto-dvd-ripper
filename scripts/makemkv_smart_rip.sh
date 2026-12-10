#!/bin/sh
echo "[smart_rip] Starting Blinky Smart Min+Max Length Ripper..."
SEEN_0=""
SEEN_1=""

get_disc_sig() {
  DEV="$1"
  [ -b "$DEV" ] || return 1
  BNAME=$(basename "$DEV")
  SZ=$(cat "/sys/block/$BNAME/size" 2>/dev/null || echo 0)
  [ "${SZ:-0}" -gt 0 ] || return 1
  LBL=$(blkid -o value -s LABEL "$DEV" 2>/dev/null | tr -cd 'A-Za-z0-9._-')
  [ -n "$LBL" ] || LBL="DISC_${BNAME}"
  echo "${LBL}_${SZ}"
}

rip_drive() {
  DEV="$1"
  IDX="$2"
  SIG="$3"
  LBL=$(echo "$SIG" | sed 's/_[0-9]*$//')

  MODE="movie"
  TV_MIN=15
  MOV_MIN=40
  if [ -f /storage/organizer.conf ]; then
    while IFS='=' read -r k v; do
      v=$(echo "$v" | tr -d "\"'\r")
      case "$k" in
        DISC_MODE) [ -n "$v" ] && MODE="$v" ;;
        TV_MIN_RIP_MINS) [ -n "$v" ] && TV_MIN="$v" ;;
        MOVIE_MIN_RIP_MINS) [ -n "$v" ] && MOV_MIN="$v" ;;
      esac
    done < /storage/organizer.conf
  fi

  if [ "$MODE" = "tv" ]; then
    MIN_SEC=$((TV_MIN * 60))
    MAX_SEC=4680
  else
    MIN_SEC=$((MOV_MIN * 60))
    MAX_SEC=0
  fi

  echo "[smart_rip] Disc detected in drive $IDX ($DEV): $LBL [mode=$MODE, min=${MIN_SEC}s, max=${MAX_SEC}s]"
  INFO=$(makemkvcon -r info "dev:$DEV" 2>/dev/null)
  TITLES=$(echo "$INFO" | awk -F',' -v min="$MIN_SEC" -v max="$MAX_SEC" '
    /^TINFO:[0-9]+,9,0,/ {
      split($1, a, ":"); id = a[2]
      gsub(/"/, "", $4)
      split($4, t, ":")
      sec = (t[1] * 3600) + (t[2] * 60) + t[3]
      if (sec >= min && (max == 0 || sec <= max)) {
        printf "%s ", id
      } else {
        printf "[smart_rip] Skipping title #%s (%ss outside %s..%ss)\n", id, sec, min, max > "/dev/stderr"
      }
    }
  ')

  if [ -z "$(echo "$TITLES" | tr -d ' ')" ]; then
    echo "[smart_rip] No titles matched length filter on $DEV ($LBL) — ejecting."
    eject "$DEV" 2>/dev/null || true
    return
  fi

  OUTDIR="/output/$LBL"
  [ -e "$OUTDIR" ] && OUTDIR="/output/${LBL}-$$"
  mkdir -p "$OUTDIR"

  echo "[smart_rip] Ripping title IDs [$TITLES] from $DEV -> $OUTDIR"
  for TID in $TITLES; do
    makemkvcon --minlength="$MIN_SEC" mkv "dev:$DEV" "$TID" "$OUTDIR"
  done

  chown -R "${USER_ID:-1000}:${GROUP_ID:-1000}" "$OUTDIR" 2>/dev/null || true
  echo "[smart_rip] Copy complete for $LBL ($DEV). Ejecting disc..."
  eject "$DEV" 2>/dev/null || true
}

while true; do
  SIG0=$(get_disc_sig /dev/sr0)
  if [ -n "$SIG0" ]; then
    if [ "$SIG0" != "$SEEN_0" ]; then
      SEEN_0="$SIG0"
      rip_drive /dev/sr0 0 "$SIG0"
    fi
  else
    SEEN_0=""
  fi

  SIG1=$(get_disc_sig /dev/sr1)
  if [ -n "$SIG1" ]; then
    if [ "$SIG1" != "$SEEN_1" ]; then
      SEEN_1="$SIG1"
      rip_drive /dev/sr1 1 "$SIG1"
    fi
  else
    SEEN_1=""
  fi

  sleep 4
done
