import os
import time
import json
import base64
import socket
import struct
import random
import threading
import grpc
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives import cmac
from chirpstack_api import api, common

CHIRPSTACK_HOST = os.getenv("CHIRPSTACK_HOST", "chirpstack:8080")
GW_BRIDGE_HOST = os.getenv("GATEWAY_BRIDGE_HOST", "chirpstack-gateway-bridge")
GW_BRIDGE_PORT = 1700

GATEWAY_EUI = "AA555A0000000101"
DP_NAME = "Profil-Capteurs-ClasseA-EU868"
APP_NAME = "Reseau-Multi-Capteurs"

NODES = [
    {
        "name": "lora-01",
        "dev_eui": "0101010101010101",
        "dev_addr": "01000001",
        "nwk_s_key": "11111111111111111111111111111111",
        "app_s_key": "22222222222222222222222222222222",
        "freq": 868.1,
        "interval": 8,
        "base_temp": 21.5,
        "base_hum": 48,
        "base_press": 1013.2,
    },
    {
        "name": "lora-02",
        "dev_eui": "0202020202020202",
        "dev_addr": "01000002",
        "nwk_s_key": "33333333333333333333333333333333",
        "app_s_key": "44444444444444444444444444444444",
        "freq": 868.3,
        "interval": 11,
        "base_temp": 14.2,
        "base_hum": 65,
        "base_press": 1012.8,
    },
    {
        "name": "lora-03",
        "dev_eui": "0303030303030303",
        "dev_addr": "01000003",
        "nwk_s_key": "55555555555555555555555555555555",
        "app_s_key": "66666666666666666666666666666666",
        "freq": 868.5,
        "interval": 14,
        "base_temp": 17.8,
        "base_hum": 55,
        "base_press": 1013.5,
    },
]

# Codec JS décodant 5 octets : Température (2 octets), Humidité (1 octet), Pression (2 octets)
CODEC_JS = """
function decodeUplink(input) {
  var temp = ((input.bytes[0] << 8) | input.bytes[1]) / 100.0;
  var hum = input.bytes[2];
  var press = ((input.bytes[3] << 8) | input.bytes[4]) / 10.0;
  return {
    data: {
      temperature_c: temp,
      humidity_pct: hum,
      pressure_hpa: press
    }
  };
}
"""


# ==============================================================================
# 1. PROVISIONNEMENT IDEMPOTENT VIA API GRPC + JWT
# ==============================================================================
def provision_network():
    channel = grpc.insecure_channel(CHIRPSTACK_HOST)

    internal_client = api.InternalServiceStub(channel)
    login_resp = internal_client.Login(api.LoginRequest(email="admin", password="admin"))
    auth = [("authorization", f"Bearer {login_resp.jwt}")]
    print("[API] Authentification JWT réussie.", flush=True)

    tenant_client = api.TenantServiceStub(channel)
    tenant_id = tenant_client.List(api.ListTenantsRequest(limit=1), metadata=auth).result[0].id

    # Passerelle
    gw_client = api.GatewayServiceStub(channel)
    try:
        gw_client.Create(api.CreateGatewayRequest(
            gateway=api.Gateway(
                gateway_id=GATEWAY_EUI,
                name="Passerelle-LoRaWAN-Principale",
                tenant_id=tenant_id,
                stats_interval=30,
            )
        ), metadata=auth)
        print(f"[API] Passerelle créée : {GATEWAY_EUI}", flush=True)
    except grpc.RpcError:
        print(f"[API] Passerelle déjà existante : {GATEWAY_EUI}", flush=True)

    # Device Profile (mise à jour du codec si le profil existe déjà)
    dp_client = api.DeviceProfileServiceStub(channel)
    existing_dps = dp_client.List(
        api.ListDeviceProfilesRequest(tenant_id=tenant_id, search=DP_NAME, limit=10),
        metadata=auth,
    ).result
    matched_dp = next((dp for dp in existing_dps if dp.name == DP_NAME), None)

    dp_obj = api.DeviceProfile(
        name=DP_NAME,
        tenant_id=tenant_id,
        region=common.Region.EU868,
        mac_version=common.MacVersion.LORAWAN_1_0_3,
        reg_params_revision=common.RegParamsRevision.A,
        supports_otaa=False,
        abp_rx1_delay=1,
        abp_rx1_dr_offset=0,
        abp_rx2_dr=0,
        abp_rx2_freq=869525000,
        payload_codec_runtime=api.CodecRuntime.JS,
        payload_codec_script=CODEC_JS,
    )

    if matched_dp:
        dp_id = matched_dp.id
        dp_obj.id = dp_id
        dp_client.Update(api.UpdateDeviceProfileRequest(device_profile=dp_obj), metadata=auth)
        print(f"[API] Device Profile mis à jour avec le codec (T°/Hum/Pression) : {dp_id}", flush=True)
    else:
        dp_id = dp_client.Create(api.CreateDeviceProfileRequest(device_profile=dp_obj), metadata=auth).id
        print(f"[API] Device Profile créé : {dp_id}", flush=True)

    # Application
    app_client = api.ApplicationServiceStub(channel)
    existing_apps = app_client.List(
        api.ListApplicationsRequest(tenant_id=tenant_id, search=APP_NAME, limit=10),
        metadata=auth,
    ).result
    matched_app = next((app for app in existing_apps if app.name == APP_NAME), None)

    if matched_app:
        app_id = matched_app.id
    else:
        app_id = app_client.Create(api.CreateApplicationRequest(
            application=api.Application(name=APP_NAME, tenant_id=tenant_id)
        ), metadata=auth).id

    # Création et activation des 3 nœuds (réinitialise FCnt à 0 au redémarrage)
    dev_client = api.DeviceServiceStub(channel)
    for node in NODES:
        try:
            dev_client.Create(api.CreateDeviceRequest(
                device=api.Device(
                    dev_eui=node["dev_eui"],
                    name=node["name"],
                    application_id=app_id,
                    device_profile_id=dp_id,
                )
            ), metadata=auth)
            print(f"[API] Nœud '{node['name']}' créé.", flush=True)
        except grpc.RpcError:
            pass

        dev_client.Activate(api.ActivateDeviceRequest(
            device_activation=api.DeviceActivation(
                dev_eui=node["dev_eui"],
                dev_addr=node["dev_addr"],
                app_s_key=node["app_s_key"],
                nwk_s_enc_key=node["nwk_s_key"],
                s_nwk_s_int_key=node["nwk_s_key"],
                f_nwk_s_int_key=node["nwk_s_key"],
                f_cnt_up=0,
                n_f_cnt_down=0,
                a_f_cnt_down=0,
            )
        ), metadata=auth)
        print(f"[API] Nœud '{node['name']}' prêt et activé (FCnt=0).", flush=True)


# ==============================================================================
# 2. CRYPTOGRAPHIE LORAWAN (AES-128 CTR + MIC AES-CMAC)
# ==============================================================================
def aes_lorawan_payload(payload: bytes, key: bytes, dev_addr: bytes, direction: int, f_cnt: int) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    encryptor = cipher.encryptor()
    k = (len(payload) + 15) // 16
    s = bytearray()
    dev_addr_le = dev_addr[::-1]

    for i in range(1, k + 1):
        ai = struct.pack("<B4sB4sIBB", 0x01, b"\x00\x00\x00\x00", direction, dev_addr_le, f_cnt, 0x00, i)
        s.extend(encryptor.update(ai))

    return bytes(a ^ b for a, b in zip(payload, s[:len(payload)]))


def compute_mic(msg: bytes, nwk_s_key: bytes, dev_addr: bytes, direction: int, f_cnt: int) -> bytes:
    dev_addr_le = dev_addr[::-1]
    b0 = struct.pack("<B4sB4sIBB", 0x49, b"\x00\x00\x00\x00", direction, dev_addr_le, f_cnt, 0x00, len(msg))
    c = cmac.CMAC(algorithms.AES(nwk_s_key))
    c.update(b0 + msg)
    return c.finalize()[:4]


def build_phy_uplink(node: dict, f_cnt: int, f_port: int, clear_payload: bytes) -> bytes:
    dev_addr = bytes.fromhex(node["dev_addr"])
    app_s_key = bytes.fromhex(node["app_s_key"])
    nwk_s_key = bytes.fromhex(node["nwk_s_key"])

    mhdr = bytes([0x40])  # Unconfirmed Data Up
    f_ctrl = bytes([0x00])
    f_cnt_bytes = struct.pack("<H", f_cnt & 0xFFFF)

    enc_payload = aes_lorawan_payload(clear_payload, app_s_key, dev_addr, direction=0, f_cnt=f_cnt)
    mac_payload = dev_addr[::-1] + f_ctrl + f_cnt_bytes + bytes([f_port]) + enc_payload

    msg = mhdr + mac_payload
    mic = compute_mic(msg, nwk_s_key, dev_addr, direction=0, f_cnt=f_cnt)
    return msg + mic


# ==============================================================================
# 3. PASSERELLE UDP & ÉMISSION DES MÉTRIQUES DES 3 NŒUDS (CLASSE A)
# ==============================================================================
udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock_lock = threading.Lock()
gw_bytes = bytes.fromhex(GATEWAY_EUI)
nodes_by_devaddr_le = {bytes.fromhex(n["dev_addr"])[::-1]: n for n in NODES}


def gateway_keepalive_and_rx():
    """Maintient la passerelle en ligne et délivre les downlinks RX1 (interrogations)."""
    udp_sock.settimeout(1.0)
    while True:
        with sock_lock:
            pull_pkt = b"\x02" + random.randbytes(2) + b"\x02" + gw_bytes
            udp_sock.sendto(pull_pkt, (GW_BRIDGE_HOST, GW_BRIDGE_PORT))

        start = time.time()
        while time.time() - start < 5.0:
            try:
                data, _ = udp_sock.recvfrom(4096)
                if len(data) > 4 and data[3] == 0x03:  # PULL_RESP (Downlink ChirpStack)
                    txpk = json.loads(data[4:].decode("utf-8"))["txpk"]
                    dl_raw = base64.b64decode(txpk["data"])
                    dev_addr_le = dl_raw[1:5]
                    node = nodes_by_devaddr_le.get(dev_addr_le)
                    if node:
                        dl_fcnt = struct.unpack("<H", dl_raw[6:8])[0]
                        dl_enc = dl_raw[9:-4]
                        dl_clear = aes_lorawan_payload(
                            dl_enc,
                            bytes.fromhex(node["app_s_key"]),
                            bytes.fromhex(node["dev_addr"]),
                            direction=1,
                            f_cnt=dl_fcnt,
                        )
                        print(
                            f"[DOWNLINK RX1 -> {node['name']}] "
                            f"Interrogation reçue | Payload déchiffré={dl_clear.hex()}",
                            flush=True,
                        )
            except socket.timeout:
                continue


def simulate_node(node: dict, initial_delay: float):
    """Envoie périodiquement Température, Humidité et Pression en trames LoRaWAN réelles."""
    time.sleep(initial_delay)
    f_cnt = 0
    while True:
        temp = round(node["base_temp"] + random.uniform(-1.2, 1.2), 2)
        hum = max(20, min(95, node["base_hum"] + random.randint(-4, 4)))
        press = round(node["base_press"] + random.uniform(-2.5, 2.5), 1)

        # Encodage binaire sur 5 octets : int16 (temp*100), uint8 (hum), uint16 (press*10)
        clear_payload = struct.pack(">hBH", int(temp * 100), hum, int(press * 10))
        phy_payload = build_phy_uplink(node, f_cnt=f_cnt, f_port=1, clear_payload=clear_payload)

        rxpk = {
            "rxpk": [{
                "tmst": int(time.time() * 1e6) & 0xFFFFFFFF,
                "freq": node["freq"],
                "chan": 0,
                "rfch": 0,
                "stat": 1,
                "modu": "LORA",
                "datr": "SF7BW125",
                "codr": "4/5",
                "rssi": random.randint(-90, -45),
                "lsnr": round(random.uniform(6.0, 10.5), 1),
                "size": len(phy_payload),
                "data": base64.b64encode(phy_payload).decode("ascii"),
            }]
        }

        push_pkt = b"\x02" + random.randbytes(2) + b"\x00" + gw_bytes + json.dumps(rxpk).encode("utf-8")
        with sock_lock:
            udp_sock.sendto(push_pkt, (GW_BRIDGE_HOST, GW_BRIDGE_PORT))

        print(
            f"[UPLINK <- {node['name']}] FCnt={f_cnt} | "
            f"T={temp}°C, H={hum}%, P={press} hPa | "
            f"MIC={phy_payload[-4:].hex()}",
            flush=True,
        )

        f_cnt += 1
        time.sleep(node["interval"])


if __name__ == "__main__":
    time.sleep(10)
    provision_network()

    threading.Thread(target=gateway_keepalive_and_rx, daemon=True).start()
    for idx, node in enumerate(NODES):
        threading.Thread(target=simulate_node, args=(node, idx * 2.5), daemon=True).start()

    while True:
        time.sleep(60)