from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Optional
import json

@dataclass
class SourceInfo:
    protocol: str     
    device_id: str         
    device_name: str      
    network_id: Optional[str] = None


@dataclass
class SensorMetrics:
    temperature_c: Optional[float] = None
    humidity_pct: Optional[float] = None
    pressure_hpa: Optional[float] = None
    battery_pct: Optional[float] = None


@dataclass
class LinkQuality:
    rssi_dbm: Optional[float] = None
    snr_db: Optional[float] = None
    lqi: Optional[int] = None


@dataclass
class UnifiedMeasurement:
    timestamp: str
    source: SourceInfo
    metrics: SensorMetrics
    link_quality: LinkQuality
    raw_topic: str
    schema_version: str = "1.0"
    valid: int=1

    @classmethod
    def now_iso(cls) -> str:
        return datetime.now(timezone.utc).isoformat()

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)