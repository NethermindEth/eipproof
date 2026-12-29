fetch_state() {
  local ref="refs/heads/$DATA_BRANCH" attempt
  for attempt in 1 2 3; do
    if git ls-remote --exit-code origin "$ref"; then
      break
    elif [ "$?" = 2 ]; then
      branch_exists=false
      return 0
    fi
    if [ "$attempt" = 3 ]; then return 1; fi
    sleep "$attempt"
  done
  branch_exists=true
  for attempt in 1 2 3; do
    if git fetch -q --depth=1 origin "$ref"; then return 0; fi
    if [ "$attempt" != 3 ]; then sleep "$attempt"; fi
  done
  echo "::error::Could not fetch $DATA_BRANCH after three attempts"
  return 1
}
