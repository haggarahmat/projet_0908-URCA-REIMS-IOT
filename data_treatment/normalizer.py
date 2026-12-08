import base64
import struct
from typing import Optional, Any
from models import UnifiedMeasurement, SourceInfo, SensorMetrics, LinkQuality


def _find_metric(data: Any, *aliases: str) -> Optional[float]:
    """Cherche une clé (insensible à la casse) à la racine ou dans un sous-dictionnaire."""
    if not isinstance(data, dict):
        return None
    lower_map = {str(k).lower(): v for k, v in data.items()}
    for alias in aliases:
        if alias.lower() in lower_map and lower_map[alias.lower()] is not None:
            try:
                return float(lower_map[alias.lower()])
            except (ValueError, TypeError):
                pass
    for val in data.values():
        if isinstance(val, dict):
            found = _find_metric(val, *aliases)
            if found is not None:
                return found
    return None


def normalize_openthread(topic: str, payload: dict) -> UnifiedMeasurement:
    """Convertit un payload JSON issu de coap-mqtt-bridge vers UnifiedMeasurement."""
    node_name = payload.get("node") or payload.get("device") or topic.split("/")[-1]
    lqi_val = _find_metric(payload, "lqi")

    return UnifiedMeasurement(
        timestamp=payload.get("timestamp") or UnifiedMeasurement.now_iso(),
        source=SourceInfo(
            protocol="openthread",
            device_id=str(payload.get("node_id", node_name)),
            device_name=node_name,
            network_id="openthread-mesh",
        ),
        metrics=SensorMetrics(
            temperature_c=_find_metric(payload, "temperature"),
            humidity_pct=_find_metric(payload, "humidity"),
            pressure_hpa=_find_metric(payload, "pressure"),
            battery_pct=_find_metric(payload, "battery"),
        ),
        link_quality=LinkQuality(
            rssi_dbm=_find_metric(payload, "rssi", "rssi_dbm"),
            lqi=int(lqi_val) if lqi_val is not None else None,
        ),
        raw_topic=topic,
    )


def normalize_lorawan(topic: str, payload: dict) -> UnifiedMeasurement:
    """Convertit un événement uplink ChirpStack v4 vers UnifiedMeasurement."""
    device_info = payload.get("deviceInfo", {})
    dev_eui = device_info.get("devEui", "unknown")
    dev_name = device_info.get("deviceName", dev_eui)
    app_id = device_info.get("applicationId")

    decoded = payload.get("object") or {}
    if not decoded and payload.get("data"):
        decoded = _decode_raw_lorawan_bytes(payload["data"])

    rx_list = payload.get("rxInfo") or []
    best_rx = max(rx_list, key=lambda rx: rx.get("rssi", -999)) if rx_list else {}

    return UnifiedMeasurement(
        timestamp=payload.get("time") or UnifiedMeasurement.now_iso(),
        source=SourceInfo(
            protocol="lorawan",
            device_id=dev_eui,
            device_name=dev_name,
            network_id=app_id,
        ),
        metrics=SensorMetrics(
            temperature_c=_find_metric(decoded, "temperature_c", "temperature", "temp", "t"),
            humidity_pct=_find_metric(decoded, "humidity_pct", "humidity", "hum", "h"),
            pressure_hpa=_find_metric(decoded, "pressure_hpa", "pressure", "pres", "p"),
            battery_pct=_find_metric(decoded, "battery_pct", "battery", "bat"),
        ),
        link_quality=LinkQuality(
            rssi_dbm=_find_metric(best_rx, "rssi"),
            snr_db=_find_metric(best_rx, "snr"),
        ),
        raw_topic=topic,
    )


def _decode_raw_lorawan_bytes(b64_data: str) -> dict:
    """Décodage binaire de secours (>hBH : 5 octets) si 'object' est absent."""
    try:
        raw = base64.b64decode(b64_data)
        if len(raw) >= 5:
            temp_raw, hum_raw, pres_raw = struct.unpack(">hBH", raw[:5])
            return {
                "temperature_c": temp_raw / 100.0,
                "humidity_pct": float(hum_raw),
                "pressure_hpa": pres_raw / 10.0,
            }
    except Exception:
        pass
    return {}