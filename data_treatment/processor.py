import json
import os
import atexit
import paho.mqtt.client as mqtt
from models import UnifiedMeasurement
from normalizer import normalize_openthread, normalize_lorawan

BROKER_HOST = "mosquitto"
BROKER_PORT = 1883

TOPICS = [
    ("thread/sensors/#", 0),
    ("application/+/device/+/event/up", 0),
]

ALL_TOPICS="iot/all/metrics"

fic_all = open("logs/data.jsonl", "w", encoding="utf-8", buffering=1)

atexit.register(fic_all.close)

def process_measurement(m: UnifiedMeasurement):
    if m.metrics.temperature_c is not None and (m.metrics.temperature_c > 60.0 or m.metrics.temperature_c < -40.0):
        m.valid=0
    if m.metrics.humidity_pct is not None and (m.metrics.humidity_pct > 100.0 or m.metrics.humidity_pct < 0.0):
        m.valid=0
    if m.metrics.pressure_hpa is not None and (m.metrics.pressure_hpa > 1100.0 or m.metrics.pressure_hpa < 900.0):
        m.valid=0
    if m.metrics.battery_pct is not None and (m.metrics.battery_pct > 100.0 or m.metrics.battery_pct < 0.0):
        m.valid=0
    
    print(
        f"[{m.timestamp}] {m.source.protocol.upper():10s} | "
        f"{m.source.device_name:15s} | "
        f"T={m.metrics.temperature_c}°C | "
        f"H={m.metrics.humidity_pct}% | "
        f"P={m.metrics.pressure_hpa}hPa | valid={m.valid}"
    )

    payload_json=m.to_json()
    json_line = m.to_json() + "\n"
    fic_all.write(json_line)

    client.publish(ALL_TOPICS,payload_json,qos=0)
    client.publish(f"{ALL_TOPICS}/{m.source.protocol.lower()}/{m.source.device_name}",payload_json,qos=0)

def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        print("Connecté au broker Mosquitto")
        client.subscribe(TOPICS)
    else:
        print(f"Échec de connexion : {reason_code}")


def on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
    except json.JSONDecodeError:
        return
    
    if msg.topic.startswith(ALL_TOPICS):
        return

    measurement = None
    if msg.topic.startswith("thread/sensors/"):
        measurement = normalize_openthread(msg.topic, payload)
    elif msg.topic.startswith("application/") and msg.topic.endswith("/event/up"):
        measurement = normalize_lorawan(msg.topic, payload)

    if measurement:
        # Optionnel : republier le modèle unifié sur un topic commun pour Node-RED ou Grafana
        client.publish(
            f"iot/unified/{measurement.source.protocol}/{measurement.source.device_name}",
            measurement.to_json(),
        )
        process_measurement(measurement)

if __name__ == "__main__":
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(BROKER_HOST, BROKER_PORT, keepalive=60)
    client.loop_forever()