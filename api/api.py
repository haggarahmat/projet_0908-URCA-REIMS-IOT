import os
import json
import grpc
import docker
import re
import time
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException
from chirpstack_api import api

app = FastAPI(title="API OpenThread, LoRaWAN et Zigbee")

# --- Configuration & Clients ---
docker_client = docker.from_env()
CHIRPSTACK_HOST = os.getenv("CHIRPSTACK_HOST", "chirpstack:8080")

def _load_or_create_chirpstack_token() -> str:
    env_token = os.getenv("CHIRPSTACK_API_TOKEN", "").strip()
    if env_token:
        return env_token

    cs_container_name = os.getenv("CHIRPSTACK_CONTAINER", "chirpstack")
    cs_config_dir = os.getenv("CHIRPSTACK_CONFIG_DIR", "/etc/chirpstack")
    cmd = f'chirpstack -c {cs_config_dir} create-api-key --name "control-api"'

    for _ in range(15):
        try:
            cs_container = docker_client.containers.get(cs_container_name)
            if cs_container.status == "running":
                exit_code, output = cs_container.exec_run(cmd)
                text = output.decode("utf-8", errors="ignore")
                match = re.search(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", text)
                if exit_code == 0 and match:
                    print("[control-api] Token ChirpStack généré avec succès.")
                    return match.group(0)
        except Exception:
            pass
        time.sleep(2)

    raise RuntimeError("Impossible de générer le token API ChirpStack après 30 secondes.")

CHIRPSTACK_TOKEN = _load_or_create_chirpstack_token()

APP_ID = os.getenv("CHIRPSTACK_APP_ID", "3cde2034-4161-43c1-90be-1e97dd323ecd")
LOG_FILE_PATH = os.getenv("LOG_FILE_PATH", "/data/logs/data.jsonl")

channel = grpc.insecure_channel(CHIRPSTACK_HOST)
device_stub = api.DeviceServiceStub(channel)
auth_metadata = [("authorization", f"Bearer {CHIRPSTACK_TOKEN}")]


# ==========================================
# UTILITAIRES INTERNES (Résolution & Logs)
# ==========================================
def _detect_protocol(node: str) -> str:
    n = node.strip().lower()
    if n.startswith("lora"):
        return "lorawan"
    if n.startswith("ot"):
        return "openthread"
    raise HTTPException(
        status_code=400,
        detail=f"Protocole inconnu pour '{node}'. Le nom doit commencer par 'lora' ou 'ot'."
    )


def _resolve_lorawan_dev_eui(node_name: str) -> str:
    """Recherche le dev_eui dans toutes les applications ChirpStack par nom ou index (ex: lora-1 -> 1er nœud / Noeud-01)."""
    tenant_stub = api.TenantServiceStub(channel)
    app_stub = api.ApplicationServiceStub(channel)
    target = node_name.strip().lower()

    # Extrait le numéro éventuel à la fin (ex: 'lora-1' -> '1', '01')
    num_suffix = target.split("-")[-1] if "-" in target else ""

    try:
        tenants = tenant_stub.List(api.ListTenantsRequest(limit=50), metadata=auth_metadata).result
        all_devices = []
        for t in tenants:
            apps = app_stub.List(api.ListApplicationsRequest(tenant_id=t.id, limit=50), metadata=auth_metadata).result
            for a in apps:
                devs = device_stub.List(api.ListDevicesRequest(application_id=a.id, limit=100), metadata=auth_metadata).result
                all_devices.extend(devs)

        # 1. Correspondance exacte sur le nom (insensible à la casse)
        for dev in all_devices:
            if dev.name.strip().lower() == target:
                return dev.dev_eui

        # 2. Correspondance sur le numéro de nœud (ex: lora-1 <-> Noeud-01 ou device-1)
        if num_suffix.isdigit():
            idx = int(num_suffix)
            for dev in all_devices:
                dev_lower = dev.name.strip().lower()
                if dev_lower.endswith(f"-{idx}") or dev_lower.endswith(f"-{idx:02d}"):
                    return dev.dev_eui

    except grpc.RpcError as e:
        raise HTTPException(status_code=502, detail=f"Erreur gRPC ChirpStack : {e.details()}")

    found_names = [d.name for d in all_devices]
    raise HTTPException(
        status_code=404,
        detail=f"Nœud LoRaWAN '{node_name}' introuvable dans ChirpStack. Nœuds disponibles : {found_names}"
    )


def _get_ot_container(node_name: str):
    """Récupère le conteneur Docker associé au nœud OpenThread (ex: ot-1)."""
    try:
        return docker_client.containers.get(node_name)
    except docker.errors.NotFound:
        raise HTTPException(status_code=404, detail=f"Conteneur OpenThread '{node_name}' introuvable.")
    except docker.errors.APIError as e:
        raise HTTPException(status_code=500, detail=f"Erreur API Docker : {str(e)}")


def _get_node_aliases(node_name: str) -> set[str]:
    """Retourne tous les identifiants possibles d'un nœud dans data.jsonl (alias, nom réel, dev_eui)."""
    target = node_name.strip().lower()
    aliases = {target}

    if _detect_protocol(node_name) == "lorawan":
        try:
            dev_eui = _resolve_lorawan_dev_eui(node_name)
            res = device_stub.Get(api.GetDeviceRequest(dev_eui=dev_eui), metadata=auth_metadata)
            aliases.add(dev_eui.lower())
            aliases.add(res.device.name.strip().lower())
        except HTTPException:
            pass

    return aliases


def _read_latest_log_entry(node_name: str) -> dict:
    """Parcourt data.jsonl depuis la fin pour trouver la dernière mesure valide du nœud."""
    if not os.path.exists(LOG_FILE_PATH):
        raise HTTPException(status_code=404, detail=f"Fichier de logs introuvable : {LOG_FILE_PATH}")

    aliases = _get_node_aliases(node_name)
    with open(LOG_FILE_PATH, "r", encoding="utf-8") as f:
        lines = f.readlines()

    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            if entry.get("valid") != 1:
                continue
            source = entry.get("source", {})
            dev_name = (source.get("device_name") or "").strip().lower()
            dev_id = (source.get("device_id") or "").strip().lower()
            if dev_name in aliases or dev_id in aliases:
                return entry
        except json.JSONDecodeError:
            continue

    raise HTTPException(
        status_code=404,
        detail=f"Aucune donnée enregistrée dans les logs pour '{node_name}' (alias testés : {sorted(aliases)})."
    )


def _compute_age_seconds(timestamp_str: str) -> float:
    """Calcule l'âge en secondes entre le timestamp ISO du log et l'heure UTC actuelle."""
    # Gère le suffixe 'Z' éventuel pour compatibilité Python < 3.11
    ts_clean = timestamp_str.replace("Z", "+00:00")
    log_time = datetime.fromisoformat(ts_clean)
    if log_time.tzinfo is None:
        log_time = log_time.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    return round((now - log_time).total_seconds(), 2)


# ==========================================
# FONCTIONS UNIFIÉES (Logique métier)
# ==========================================
@app.get("/nodes")
def list_all_nodes():
    """Liste tous les nœuds détectés dans ChirpStack (tous tenants/applications confondus) et Docker."""
    # 1. Nœuds LoRaWAN via ChirpStack
    lorawan_nodes = []
    tenant_stub = api.TenantServiceStub(channel)
    app_stub = api.ApplicationServiceStub(channel)

    tenants = tenant_stub.List(api.ListTenantsRequest(limit=50), metadata=auth_metadata).result
    for t in tenants:
        apps = app_stub.List(api.ListApplicationsRequest(tenant_id=t.id, limit=50), metadata=auth_metadata).result
        for a in apps:
            devs = device_stub.List(api.ListDevicesRequest(application_id=a.id, limit=100), metadata=auth_metadata).result
            for d in devs:
                lorawan_nodes.append({
                    "name": d.name,
                    "dev_eui": d.dev_eui,
                    "application_id": a.id,
                    "application_name": a.name,
                })

    # 2. Nœuds OpenThread via Docker
    ot_containers = [
        {"name": c.name, "status": c.status}
        for c in docker_client.containers.list(all=True)
        if c.name.startswith("ot") or "end-device" in c.name or "leader" in c.name or "router" in c.name
    ]

    return {"lorawan": lorawan_nodes, "openthread": ot_containers}


@app.post("/nodes/{node}/restart")
def restart_node(node: str):
    """Réactive ou redémarre un nœud LoRaWAN ou OpenThread."""
    protocol = _detect_protocol(node)

    if protocol == "lorawan":
        dev_eui = _resolve_lorawan_dev_eui(node)
        try:
            # 1. Récupère le device et repasse is_disabled à False si nécessaire
            dev_res = device_stub.Get(
                api.GetDeviceRequest(dev_eui=dev_eui),
                metadata=auth_metadata
            )
            if dev_res.device.is_disabled:
                dev_res.device.is_disabled = False
                device_stub.Update(
                    api.UpdateDeviceRequest(device=dev_res.device),
                    metadata=auth_metadata
                )

            # 2. Vide la file d'attente downlink existante
            device_stub.FlushQueue(
                api.FlushDeviceQueueRequest(dev_eui=dev_eui),
                metadata=auth_metadata
            )

            # 3. Redémarre le conteneur simulateur LoRaWAN pour relancer sa boucle et son Join OTAA
            sim_container = docker_client.containers.get("projet_908-lorawan-simulator-1")
            sim_container.restart(timeout=3)

            return {
                "protocol": "lorawan",
                "node": node,
                "id": dev_eui,
                "action": "restarted"
            }
        except grpc.RpcError as e:
            raise HTTPException(
                status_code=500,
                detail=f"Erreur gRPC ChirpStack lors du redémarrage de '{node}' : {e.details()}"
            )

    elif protocol == "openthread":
        container_name = _resolve_openthread_container(node)
        try:
            container = docker_client.containers.get(container_name)
            container.restart(timeout=5)
            return {
                "protocol": "openthread",
                "node": node,
                "id": container_name,
                "action": "restarted"
            }
        except docker.errors.NotFound:
            raise HTTPException(
                status_code=404,
                detail=f"Conteneur OpenThread '{container_name}' introuvable."
            )
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Erreur Docker lors du redémarrage de '{container_name}' : {str(e)}"
            )


@app.post("/nodes/{node}/stop")
def stop_node(node: str):
    """Stoppe le nœud (LoRaWAN via is_disabled=True, OpenThread via FIFO thread stop)."""
    protocol = _detect_protocol(node)

    if protocol == "lorawan":
        dev_eui = _resolve_lorawan_dev_eui(node)
        try:
            dev_res = device_stub.Get(api.GetDeviceRequest(dev_eui=dev_eui), metadata=auth_metadata)
            dev_res.device.is_disabled = True
            device_stub.Update(api.UpdateDeviceRequest(device=dev_res.device), metadata=auth_metadata)
            return {"protocol": "lorawan", "node": node, "id": dev_eui, "state": "disabled"}
        except grpc.RpcError as e:
            raise HTTPException(status_code=502, detail=f"Erreur ChirpStack lors de l'arrêt : {e.details()}")

    # OpenThread : coupe la pile Thread via le tube nommé /tmp/ot/in
    container = _get_ot_container(node)
    if container.status == "running":
        container.exec_run("bash -c 'echo \"thread stop\" > /tmp/ot/in'")
    return {"protocol": "openthread", "node": node, "id": container.name, "state": "disabled"}


@app.get("/nodes/{node}/log")
def get_node(node: str):
    """Renvoie le dernier log du nœud accompagné de son âge."""
    _detect_protocol(node)  # Valide le préfixe lora / ot
    latest_entry = _read_latest_log_entry(node)
    age_sec = _compute_age_seconds(latest_entry["timestamp"])

    return {
        "node": node,
        "age_seconds": age_sec,
        "last_log": latest_entry
    }


@app.get("/nodes/{node}/age")
def get_age(node: str):
    """Renvoie uniquement l'âge (en secondes) du dernier log du nœud."""
    _detect_protocol(node)
    latest_entry = _read_latest_log_entry(node)
    age_sec = _compute_age_seconds(latest_entry["timestamp"])

    return {
        "node": node,
        "timestamp": latest_entry["timestamp"],
        "age_seconds": age_sec
    }


@app.get("/nodes/{node}/status")
def get_status(node: str):
    """Renvoie le statut en direct du nœud (LoRaWAN via ChirpStack, OpenThread via Docker/FIFO)."""
    protocol = _detect_protocol(node)

    if protocol == "lorawan":
        dev_eui = _resolve_lorawan_dev_eui(node)
        try:
            req = api.GetDeviceRequest(dev_eui=dev_eui)
            res = device_stub.Get(req, metadata=auth_metadata)
            last_seen = res.last_seen_at.ToDatetime(tzinfo=timezone.utc).isoformat() if res.HasField("last_seen_at") else None
            return {
                "protocol": "lorawan",
                "id": dev_eui,
                "name": res.device.name,
                "state": "disabled" if res.device.is_disabled else "active",
                "last_seen": last_seen,
            }
        except grpc.RpcError as e:
            raise HTTPException(status_code=502, detail=f"Erreur ChirpStack : {e.details()}")

    # OpenThread
    container = _get_ot_container(node)
    if container.status != "running":
        return {"protocol": "openthread", "id": container.name, "name": node, "state": "stopped"}

    # Interroge la CLI OpenThread via /tmp/ot/in et lit la réponse dans /tmp/ot/out
    cmd = (
        "bash -c 'echo \"state\" > /tmp/ot/in && sleep 0.2 && "
        "tr -d \"\\r\" < /tmp/ot/out | grep -oE \"(leader|router|child|detached|disabled)\" | tail -n 1'"
    )
    exit_code, output = container.exec_run(cmd)
    ot_state = output.decode().strip() if exit_code == 0 and output.strip() else "unknown"

    return {
        "protocol": "openthread",
        "id": container.name,
        "name": node,
        "state": ot_state,
    }