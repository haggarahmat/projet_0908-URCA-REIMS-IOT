#!/bin/bash

MQTT_HOST="10.99.0.100"
MQTT_PORT="1883"

echo "[Bridge CoAP->MQTT] Attente de 15s..."
sleep 15

echo "coap start" > /tmp/ot/in
sleep 1

echo "[Bridge CoAP->MQTT] Collecte active vers $MQTT_HOST:$MQTT_PORT"

while true; do
  for NODE_INFO in "ot-leader:/shared/eid_leader" "ot-router:/shared/eid_router" "ot-ed1:/shared/eid_ed1" "ot-ed2:/shared/eid_ed2"; do
    NODE_NAME="${NODE_INFO%%:*}"
    EID_FILE="${NODE_INFO##*:}"

    if [ -f "$EID_FILE" ]; then
      TARGET_EID=$(tr -d '[:space:]' < "$EID_FILE")
      if [ -n "$TARGET_EID" ]; then
        START_LINE=$(wc -l < /tmp/ot/out)
        echo "coap get $TARGET_EID sensors" > /tmp/ot/in
        sleep 1.5

        JSON_MSG=$(tail -n +$((START_LINE + 1)) /tmp/ot/out | python3 -c "
import sys, re, json

eid = '$TARGET_EID'
node = '$NODE_NAME'
text = sys.stdin.read().replace('\r', '')

m = re.search(r'coap response from ' + re.escape(eid) + r'.*?payload:\s*([0-9a-fA-F]+)', text)
if m:
    try:
        raw = bytes.fromhex(m.group(1)).decode('utf-8', errors='ignore').strip()
        parts = raw.split('-')
        if len(parts) == 3:
            print(json.dumps({
                'node': node,
                'eid': eid,
                'temperature': parts[0],
                'humidity': parts[1],
                'pressure': parts[2]
            }))
    except Exception:
        pass
")

        if [ -n "$JSON_MSG" ]; then
          mosquitto_pub -h "$MQTT_HOST" -p "$MQTT_PORT" -t "thread/sensors/$NODE_NAME" -m "$JSON_MSG"
          mosquitto_pub -h "$MQTT_HOST" -p "$MQTT_PORT" -t "thread/sensors/all" -m "$JSON_MSG"
          echo "[OK] $NODE_NAME -> $JSON_MSG"
        else
          echo "[WARN] Pas de réponse valide pour $NODE_NAME ($TARGET_EID)"
        fi
      fi
    fi
  done
  sleep 4
done
