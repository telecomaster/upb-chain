# Certificación de emisor Open Badges 3.0

El perfil aplicable a la exportación firmada de UPB-Chain es **Issuer Only**. Las pruebas de
distribución por API de *Service Consumer (Write)* se añaden si se solicita ese alcance. La guía
de certificación exige una insignia válida para `conformance@imsglobal.org` y un vídeo que
muestre cómo la recupera el destinatario. La insignia debe pasar la validación JSON-LD en modo
seguro y la verificación de su prueba criptográfica.
[Guía normativa de certificación](https://standards.1edtech.org/open-badges/specifications/standards/v3p0/cert).

| Requisito | Evidencia y estado |
| --- | --- |
| Verificación preliminar de una credencial firmada | [Muestra sintética RS256](muestra.jwt), [informe válido](informe.json) y [rechazo tras alterar el contenido](informe_alterada.json). El informe corresponde a OB30Inspector. |
| Expansión JSON-LD preliminar | `jsonld` 9.0.0 expandió la credencial de la muestra con `safe: true` y ambos contextos oficiales. Produjo un nodo con los tipos `VerifiableCredential` y `OpenBadgeCredential`. El control con un término desconocido se rechazó con el evento `invalid property`. Se expandió la credencial extraída del JWT, excluyendo sus claims reservados `iss`, `sub`, `jti`, `nbf` y `exp`. |
| Credencial para el destinatario de pruebas | Pendiente. La muestra identifica al titular mediante una URN de billetera y el exportador actual no recibe un identificador de correo. |
| Recuperación del Open Badge por el destinatario | Pendiente de demostración. La billetera descarga el diploma nativo y el emisor genera y entrega por separado el JWT. |
| Ejecución formal y revisión | Pendientes. La [portada de la suite](https://certification.imsglobal.org/certification/verifiable-credentials/org.1edtech.ob.v3p0.testspec) y las [instrucciones de emisor](https://certification.imsglobal.org/certification/verifiable-credentials/org.1edtech.ob.v3p0.testspec/instructions) son públicas. La guía exige una organización miembro elegible y un representante designado. La pertenencia y la designación de la UPB están por confirmar. |

## Preparar las evidencias

1. Crear un logro de prueba y confirmar su emisión en una red de pruebas. Vincular al destinatario
   del ensayo con su credencial. En el JWT, el `credentialSubject.id` puede conservar la URN
   de billetera y su valor debe coincidir con `sub`. Para representar el correo de pruebas en
   la credencial, usar `credentialSubject.identifier` con un `IdentityObject` de
   `identityType: emailAddress`. Para un valor en claro, `hashed` es falso y
   `identityHash` contiene el correo. Este ensayo no necesita datos de estudiantes.
   [Especificación](https://standards.1edtech.org/open-badges/specifications/standards/v3p0)
   y [ejemplo de identificación por correo](https://standards.1edtech.org/open-badges/guides/standards/v3p0/impl).
2. Generar el `.jwt` desde el flujo de emisión que se presentará y comprobar la firma,
   la vigencia y la expansión JSON-LD en modo seguro. Si se usa `kid`, comprobar desde
   fuera de la red que resuelve a la JWK pública correspondiente al emisor. Conservar el
   artefacto y los resultados junto con el identificador de la versión ensayada.
3. Grabar la recuperación real. Mostrar la confirmación y exportación del diploma nativo,
   la firma del Open Badge por el emisor y el momento en que el destinatario obtiene y abre
   el `.jwt` por el canal de entrega de esa versión. Mantener accesibles el vídeo y la
   insignia durante la revisión.
   [Proceso oficial de certificación](https://www.1edtech.org/certification/open-badges).
4. El representante designado ejecuta las pruebas del perfil y presenta las evidencias
   en la suite. Registrar la aprobación y la entrada del producto en el directorio de 1EdTech
   cuando se emitan.
