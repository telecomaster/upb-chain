// Verificación independiente del perfil UPB de Open Badges con estado W3C.
import { createPublicKey, verify } from "node:crypto";
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";

function comprobar(condicion, mensaje) {
    if (!condicion) throw new Error(mensaje);
}

function leerJws(token, llave, kid, tipo) {
    const partes = token.trim().split(".");
    comprobar(partes.length === 3 && partes.every(p => /^[A-Za-z0-9_-]+$/.test(p)),
        "JWS compacto inválido");
    const [cabecera, carga, firma] = partes;
    const h = JSON.parse(Buffer.from(cabecera, "base64url"));
    comprobar(h.alg === "RS256" && h.typ === tipo && h.kid === kid && !h.crit,
        "Cabecera JWS fuera del perfil esperado");
    comprobar(verify("RSA-SHA256", Buffer.from(`${cabecera}.${carga}`), llave,
        Buffer.from(firma, "base64url")), "Firma RSA inválida");
    return JSON.parse(Buffer.from(carga, "base64url"));
}

function verificarVigencia(vc, ahora, requiereLimites = false) {
    const desde = vc.validFrom === undefined && !requiereLimites ? -Infinity : Date.parse(vc.validFrom);
    const hasta = vc.validUntil === undefined && !requiereLimites ? Infinity : Date.parse(vc.validUntil);
    comprobar(desde <= ahora && ahora < hasta, "Fuera del intervalo de vigencia");
}

function verificarArchivos(diploma, lista, jwk, perfil, kid) {
    const llave = createPublicKey({ key: jwk, format: "jwk" });
    comprobar(llave.asymmetricKeyType === "rsa" && llave.asymmetricKeyDetails.modulusLength >= 2048,
        "Se requiere la llave RSA pública institucional");
    const vc = leerJws(diploma, llave, kid, "JWT");
    const estado = leerJws(lista, llave, kid, "vc+jwt");
    comprobar(vc.issuer?.id === perfil && vc.iss === perfil && estado.issuer === perfil
        && estado.iss === perfil, "Emisor inesperado");
    comprobar(Array.isArray(vc.type) && vc.type.includes("VerifiableCredential")
        && vc.type.includes("OpenBadgeCredential") && Array.isArray(estado.type)
        && estado.type.includes("VerifiableCredential") && estado.type.includes("BitstringStatusListCredential"),
        "Tipos de credencial inesperados");
    const ahora = Date.now();
    verificarVigencia(vc, ahora);
    verificarVigencia(estado, ahora, true);
    const entrada = vc.credentialStatus;
    const sujeto = estado.credentialSubject;
    comprobar(entrada?.type === "BitstringStatusListEntry" && entrada.statusPurpose === "revocation"
        && entrada.statusListCredential === estado.id
        && entrada.id === `${estado.id}#${entrada.statusListIndex}`
        && typeof entrada.statusListIndex === "string" && /^(0|[1-9][0-9]*)$/.test(entrada.statusListIndex)
        && sujeto?.type === "BitstringStatusList" && sujeto.statusPurpose === "revocation"
        && sujeto.id === `${estado.id}#list`, "La lista no corresponde a la entrada de revocación");
    comprobar(typeof sujeto.encodedList === "string" && /^u[A-Za-z0-9_-]+$/.test(sujeto.encodedList),
        "Lista de estado mal codificada");
    const bits = gunzipSync(Buffer.from(sujeto.encodedList.slice(1), "base64url"), { maxOutputLength: 16384 });
    const indice = Number(entrada.statusListIndex);
    comprobar(bits.length === 16384 && Number.isSafeInteger(indice) && indice < bits.length * 8,
        "Índice o longitud de lista fuera del perfil UPB");
    return Boolean(bits[Math.floor(indice / 8)] & (0x80 >> (indice % 8)));
}

try {
    const [diploma, lista, archivoJwk, perfil, kid] = process.argv.slice(2);
    comprobar(diploma && lista && archivoJwk && perfil && kid,
        "Uso: node verificar_estado_openbadge.mjs diploma.jwt estado.jwt emisor.jwk PERFIL KID");
    const jwk = JSON.parse(readFileSync(archivoJwk, "utf8"));
    const jwsDiploma = readFileSync(diploma === "-" ? 0 : diploma, "utf8");
    const revocada = verificarArchivos(jwsDiploma, readFileSync(lista, "utf8"), jwk, perfil, kid);
    console.log(revocada ? "REVOCADA" : "VIGENTE SEGÚN LA LISTA PRESENTADA");
    process.exitCode = revocada ? 1 : 0;
} catch (error) {
    console.error(`ESTADO SIN VERIFICAR. ${error.message}`);
    process.exitCode = 2;
}
