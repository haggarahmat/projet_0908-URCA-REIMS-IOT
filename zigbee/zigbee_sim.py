import socket, struct, threading, time, random

def fcs(data: bytes) -> int:
    res = 0
    for b in data:
        res ^= b
    return res

def build_frame(cmd0: int, cmd1: int, payload: bytes = b"") -> bytes:
    header = bytes([len(payload), cmd0, cmd1]) + payload
    return b"\xfe" + header + bytes([fcs(header)])

def handle_client(conn: socket.socket):
    buf = b""
    joined = False
    while True:
        try:
            chunk = conn.recv(1024)
            if not chunk:
                break
            buf += chunk
            while len(buf) >= 5:
                if buf[0] != 0xFE:
                    buf = buf[1:]
                    continue
                length = buf[1]
                if len(buf) < 5 + length:
                    break
                cmd0, cmd1 = buf[2], buf[3]
                payload = buf[4:4+length]
                buf = buf[5+length:]

                # SYS_RESET_REQ (0x41, 0x00) -> SYS_RESET_IND (0x41, 0x80)
                if (cmd0, cmd1) == (0x41, 0x00):
                    conn.sendall(build_frame(0x41, 0x80, b"\x00\x02\x00\x02\x07\x01"))
                # SYS_PING (0x21, 0x01) -> SRSP (0x61, 0x01)
                elif (cmd0, cmd1) == (0x21, 0x01):
                    conn.sendall(build_frame(0x61, 0x01, b"\x79\x07"))
                # SYS_VERSION (0x21, 0x02) -> SRSP (0x61, 0x02)
                elif (cmd0, cmd1) == (0x21, 0x02):
                    conn.sendall(build_frame(0x61, 0x02, b"\x02\x00\x02\x07\x01\x00\x00\x00\x00"))
                # UTIL_GET_DEVICE_INFO (0x27, 0x00) -> SRSP (0x67, 0x00)
                elif (cmd0, cmd1) == (0x27, 0x00):
                    ieee = b"\x01\x02\x03\x04\x05\x06\x07\x08"
                    conn.sendall(build_frame(0x67, 0x00, b"\x00" + ieee + b"\x00\x00\x07\x09\x00"))
                # ZB_READ_CONFIGURATION (0x26, 0x04) -> SRSP (0x66, 0x04)
                elif (cmd0, cmd1) == (0x26, 0x04):
                    cfg_id = payload[0:1] if payload else b"\x00"
                    conn.sendall(build_frame(0x66, 0x04, b"\x00" + cfg_id + b"\x01\x00"))
                # ZDO_STARTUP_FROM_APP (0x25, 0x40) -> SRSP (0x65, 0x40) + ZDO_STATE_CHANGE_IND (0x45, 0xC0, 0x09)
                elif (cmd0, cmd1) == (0x25, 0x40):
                    conn.sendall(build_frame(0x65, 0x40, b"\x01"))
                    time.sleep(0.2)
                    conn.sendall(build_frame(0x45, 0xC0, b"\x09"))
                    joined = True
                # Réponse générique SRSP pour toute autre commande SREQ (0x20..0x3F)
                elif 0x20 <= cmd0 <= 0x3F:
                    conn.sendall(build_frame(cmd0 | 0x40, cmd1, b"\x00"))
        except Exception:
            break

server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("0.0.0.0", 8888))
server.listen(5)
print("Z-Stack virtual coordinator listening on 0.0.0.0:8888")
while True:
    c, _ = server.accept()
    threading.Thread(target=handle_client, args=(c,), daemon=True).start()