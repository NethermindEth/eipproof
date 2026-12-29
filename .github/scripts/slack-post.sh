#!/usr/bin/env bash
set -u

blocks_payload=$1
text_payload=$2
max_time=${SLACK_POST_MAX_TIME:-30}

if [ -z "${SLACK_WEBHOOK_URL:-}" ]; then
  echo "SLACK_WEBHOOK_URL is not set" >&2
  exit 2
fi

answer=$(mktemp)
trap 'rm -f "$answer"' EXIT

send() {
  printf 'url = "%s"\n' "$SLACK_WEBHOOK_URL" | curl -s --config - -o "$answer" -w '%{http_code}' --max-time "$max_time" \
    -X POST -H 'Content-Type: application/json' --data-binary @"$1"
}

answer_text() {
  head -c 200 "$answer" | tr -c '[:alnum:]_ .:-' ' '
}

status=$(send "$blocks_payload")
sent=$?
if [ "$sent" != 0 ]; then
  echo "block payload: no HTTP answer (curl exit $sent); not sent again, it may have been posted" >&2
  exit 3
fi
case "$status" in
  2??) echo "block payload posted (HTTP $status)" >&2; echo blocks; exit 0 ;;
  400|403|404|410|413) ;;
  *) echo "block payload HTTP $status; not sent again" >&2; exit 1 ;;
esac
echo "block payload refused (HTTP $status: $(answer_text)); posting the plain text form once" >&2

status=$(send "$text_payload")
sent=$?
if [ "$sent" != 0 ]; then
  echo "text payload: no HTTP answer (curl exit $sent); not sent again, it may have been posted" >&2
  exit 3
fi
case "$status" in
  2??) echo "text payload posted (HTTP $status)" >&2; echo text; exit 0 ;;
esac
echo "text payload refused (HTTP $status: $(answer_text))" >&2
exit 1
