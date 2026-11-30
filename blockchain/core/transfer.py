"""Dominio firmado y reglas de destino de TOKEN_TRANSFER."""
import re

DEFAULT_CHAIN_ID = "upb"
DEFAULT_ACTIVATION_HEIGHT = 1


def transfer_error(raw: dict, network_id: str, require_domain: bool) -> str:
    if not require_domain or not isinstance(raw, dict) or raw.get("type") != "TOKEN_TRANSFER":
        return ""
    payload = raw.get("payload")
    if not isinstance(payload, dict):
        return "Payload inválido"
    if payload.get("network_id") != network_id:
        return "Red de transferencia ausente o distinta a la de este nodo"
    recipient = raw.get("recipient")
    if not isinstance(recipient, str) or not re.fullmatch(r"UPB[0-9A-F]{32}", recipient):
        return "Dirección de destino inválida: se espera UPB y 32 dígitos hexadecimales en mayúsculas"
    return ""
