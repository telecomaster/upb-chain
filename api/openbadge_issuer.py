"""Perfil de emisor y llaves públicas con las que se verifican diplomas Open Badges."""
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from blockchain.contracts.vc_export import CONTEXTO_OB3, CONTEXTO_VC
from config import Settings

RUTA_PERFIL = "/emisores/upb"
RUTA_LLAVE = "/claves/{id_clave}.jwk"


def build_openbadge_issuer_router(settings: Settings) -> APIRouter:
    """Publica únicamente el perfil y las llaves habilitados explícitamente por el operador."""
    router = APIRouter(tags=["Open Badges"])
    base = settings.openbadge_issuer_base_url
    if not base:
        return router
    perfil = base + RUTA_PERFIL
    llaves = {
        id_clave: {
            "kty": "RSA", "n": jwk["n"], "e": jwk["e"], "alg": "RS256", "use": "sig",
            "kid": base + RUTA_LLAVE.format(id_clave=id_clave), "iss": perfil,
        }
        for id_clave, jwk in sorted(settings.openbadge_public_jwks.items())
    }

    @router.get(RUTA_PERFIL)
    def obtener_perfil():
        return JSONResponse({
            "@context": [CONTEXTO_VC, CONTEXTO_OB3, {
                "verificationMethod": {"@id": "https://w3id.org/security#verificationMethod",
                                       "@type": "@id"},
            }],
            "id": perfil,
            "type": ["Profile"],
            "name": settings.openbadge_issuer_name,
            "verificationMethod": [llave["kid"] for llave in llaves.values()],
        }, media_type="application/ld+json")

    @router.get(RUTA_LLAVE)
    def obtener_llave(id_clave: str):
        jwk = llaves.get(id_clave)
        if jwk is None:
            raise HTTPException(404, "Llave pública de Open Badges desconocida")
        return JSONResponse(jwk, media_type="application/jwk+json")

    @router.get("/.well-known/jwks.json")
    def obtener_jwks():
        return JSONResponse({"keys": list(llaves.values())}, media_type="application/jwk-set+json")

    return router
