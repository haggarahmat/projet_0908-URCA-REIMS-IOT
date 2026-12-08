#!/bin/bash
set -e

NODE_NAME=${NODE_NAME:-$(hostname)}
NODE_BIN=${NODE_BIN:-/usr/local/bin/ot-cli-ftd}
NODE_ID=${NODE_ID:-1}
NODE_ROLE=${NODE_ROLE:-leader}
EID_KEY=${EID_KEY:-leader}
BASE_TEMP=${BASE_TEMP:-21}
BASE_HUM=${BASE_HUM:-48}
BASE_PRES=${BASE_PRES:-1013}

mkdir -p /tmp/ot /shared
rm -f /tmp/ot/in /tmp/ot/out
mkfifo /tmp/ot/in

$NODE_BIN $NODE_ID < /tmp/ot/in > /tmp/ot/out 2>&1 &
exec 3> /tmp/ot/in

sleep 1

if [ "$NODE_ROLE" = "leader" ]; then
  echo "dataset init new" >&3
  sleep 0.5
fi

cat << CMDS >&3
dataset networkkey 00112233445566778899aabbccddeeff
dataset panid 0x1234
dataset channel 15
dataset commit active
ifconfig up
thread start
coap start
coap resource sensors
coap set ${BASE_TEMP}.0-${BASE_HUM}-${BASE_PRES}
CMDS

if [ "$NODE_ROLE" = "leader" ]; then
  sleep 6
else
  sleep 14
  if [ "$NODE_ROLE" = "router" ]; then
    echo "state router" >&3
    sleep 2
  fi
fi

echo "state" >&3
echo "ipaddr" >&3
sleep 1

CLEAN_OUT=$(tr -d '\r' < /tmp/ot/out)
REAL_STATE=$(echo "$CLEAN_OUT" | grep -oE '(leader|router|child|detached|disabled)' | tail -n 1)
STABLE_EID=$(echo "$CLEAN_OUT" | grep -oE 'fd[0-9a-f]{2}:[0-9a-f:]+' | grep -v 'ff:fe00' | tail -n 1)

echo "$STABLE_EID" > "/shared/eid_${EID_KEY}"

echo "=================================================="
echo "NOEUD : $NODE_NAME | ROLE ATTENDU : $NODE_ROLE"
echo "ETAT REEL : $REAL_STATE"
echo "ADRESSE STABLE (EID) : $STABLE_EID"
echo "=================================================="

(
  while true; do
    sleep 5
    T_DEC=$((RANDOM % 10))
    T_OFFSET=$(( (RANDOM % 3) - 1 ))
    CUR_TEMP=$((BASE_TEMP + T_OFFSET)).$T_DEC

    H_OFFSET=$(( (RANDOM % 5) - 2 ))
    CUR_HUM=$((BASE_HUM + H_OFFSET))

    P_OFFSET=$(( (RANDOM % 3) - 1 ))
    CUR_PRES=$((BASE_PRES + P_OFFSET))

    echo "coap set ${CUR_TEMP}-${CUR_HUM}-${CUR_PRES}" >&3
  done
) &

tail -f /tmp/ot/out
