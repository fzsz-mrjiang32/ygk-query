"""deviceId 生成 + RSA PKCS#1 v1.5 加密（与页面原 JS 实现逐字节对齐）。"""
from __future__ import annotations

import base64
import hashlib
import json
import os

PUB_HEX = (
    "30819F300D06092A864886F70D010101050003818D0030818902818100"
    "CFD3A487560511C77D20F563D94E63FBAF95454C0AF4D882E1197B7808677F"
    "FDB5B7AE107A06D7CCA66A5CC07A57BF93CD0FD15B36D374FCC69DFE696B99"
    "F39D13C2A179F80E3339796594C5B25DC9B6508201558389020B3115BC3A2"
    "F9E4D1B0F8FC385AA1333958E6326DE884197C4B81A94C49F47CA5E129ACD9"
    "4896320210203010001"
)


def _read_tlv(buf: bytes, pos: int) -> tuple[int, int, int, int]:
    """返回 (tag, length, header_len, content_start)。"""
    tag = buf[pos]
    length = buf[pos + 1]
    header = 2
    if length & 0x80:
        n = length & 0x7F
        length = 0
        for i in range(n):
            length = (length << 8) | buf[pos + 2 + i]
        header = 2 + n
    return tag, length, header, pos + header


def _parse_pubkey(hex_str: str) -> tuple[int, int, int]:
    """解析 SubjectPublicKeyInfo，返回 (n, e, 模长字节数)。"""
    buf = bytes.fromhex(hex_str)
    _, _, _, top = _read_tlv(buf, 0)
    _, alg_len, _, alg_start = _read_tlv(buf, top)
    _, _, _, bit_start = _read_tlv(buf, alg_start + alg_len)
    _, _, _, rsa_start = _read_tlv(buf, bit_start + 1)
    _, n_len, _, n_start = _read_tlv(buf, rsa_start)
    modulus = buf[n_start:n_start + n_len].lstrip(b"\x00")
    _, e_len, _, e_start = _read_tlv(buf, n_start + n_len)
    e = int.from_bytes(buf[e_start:e_start + e_len], "big")
    return int.from_bytes(modulus, "big"), e, len(modulus)


N, E, K = _parse_pubkey(PUB_HEX)
KEY_BITS = N.bit_length()


def _rsa_block(msg: bytes) -> bytes:
    """PKCS#1 v1.5 单块加密：00 02 PS 00 M。"""
    if len(msg) > K - 11:
        raise ValueError("分块超长")
    ps_len = K - 3 - len(msg)
    pad = bytearray()
    while len(pad) < ps_len:
        pad.extend(b for b in os.urandom(ps_len) if b)
    block = b"\x00\x02" + bytes(pad[:ps_len]) + b"\x00" + msg
    return pow(int.from_bytes(block, "big"), E, N).to_bytes(K, "big")


def _u32(n: int) -> bytes:
    return n.to_bytes(4, "big")


def encrypt(plain: bytes) -> str:
    """单块 -> [count=1][ct]；多块 -> [count][128][ct]..."""
    if not plain:
        return ""
    if len(plain) <= 117:
        return base64.b64encode(_u32(1) + _rsa_block(plain)).decode()
    blocks, rem = divmod(len(plain), 117)
    parts = [_u32(blocks + 1 if rem else blocks)]
    for i in range(blocks):
        parts.append(_u32(128))
        parts.append(_rsa_block(plain[i * 117:(i + 1) * 117]))
    if rem:
        parts.append(_u32(128))
        parts.append(_rsa_block(plain[blocks * 117:]))
    return base64.b64encode(b"".join(parts)).decode()


def device_id(hardware: str) -> str:
    return hashlib.md5(hardware.encode("utf-8")).hexdigest()[8:24].upper()


def build_payload(branch: str, value: str, profile: dict) -> dict:
    """组装设备档案、加密字段与表单 body。"""
    value = (value or "").strip()
    if branch == "M":
        hw_value = value.replace(":", "").replace("-", "").upper()
    else:
        hw_value = value
    hardware = f"{branch}_{hw_value}"
    did = device_id(hardware)

    def _int(key: str) -> int:
        try:
            return int(str(profile.get(key, 0)).strip() or 0)
        except ValueError:
            return 0

    info = {
        "device_key": did,
        "wifi_mac": hw_value if branch == "M" else "",
        "manufacturer": str(profile.get("manufacturer", "")),
        "brand": str(profile.get("brand", "")),
        "model": str(profile.get("model", "")),
        "version": str(profile.get("version", "")),
        "serial": hw_value if branch == "S" else "",
        "imei": "",
        "imei2": "",
        "system": str(profile.get("system", "")),
        "android_id": hw_value if branch == "A" else "",
        "screen": str(profile.get("screen", "")),
        "battery": _int("battery"),
        "deviceName": str(profile.get("deviceName", "")),
        "totalSpace": _int("totalSpace"),
        "usableSpace": _int("usableSpace"),
    }
    raw_device = json.dumps(info, ensure_ascii=False, separators=(",", ":"))
    raw_extra = json.dumps({"location": "", "address": ""}, ensure_ascii=False, separators=(",", ":"))

    device_bytes = len(raw_device.encode("utf-8"))
    body = {
        "deviceKey": encrypt(did.encode()),
        "jsonDevice": encrypt(raw_device.encode("utf-8")),
        "extraInfo": encrypt(raw_extra.encode("utf-8")),
    }
    return {
        "hardware": hardware,
        "device_id": did,
        "raw_device": raw_device,
        "raw_extra": raw_extra,
        "body": body,
        "device_bytes": device_bytes,
        "chunks": 1 if device_bytes <= 117 else -(-device_bytes // 117),
    }
