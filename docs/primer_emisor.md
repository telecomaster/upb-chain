# Alta del primer emisor en la red académica existente

La red académica PBFT usa el génesis
`5aaf08e12cacfc76329174fe7ac6d8348e2665df3e6fef2037aae5fa5dfb262f`.
Su dirección de autoridad es `UPB780F80F6D68015E955B60BD6BEAB9F22`.
Comprobar el `genesis_hash` en `GET /health` de las cuatro réplicas antes de
preparar el alta. La autorización de `ISSUER_REGISTER` exige una firma válida
de la autoridad fijada en ese génesis. [Génesis](../blockchain/core/block.py)
· [Contrato](../blockchain/contracts/credential.py)

| Llave | Uso |
| --- | --- |
| Autoridad del génesis | Firma el alta del emisor. Su custodia corresponde a la universidad. |
| Billetera del emisor | Firma la emisión desde `/emisor` una vez inscrita su dirección pública. |
| Llave PBFT de réplica | Firma mensajes de consenso y contribuye a los certificados de commit. |
| Llave SSH del operador | Autentica el acceso a la Pi. |

## Comprobar una billetera candidata

Desde la raíz de una copia de confianza del código, el custodio ejecuta la CLI
sin conexión. La herramienta deriva la dirección desde la llave privada en
memoria y muestra el resultado y la dirección pública de la autoridad esperada.
Compartir solo el resultado.

```powershell
venv\Scripts\python.exe -m scripts.autorizar_emisor comprobar "RUTA_BILLETERA"
```

```bash
venv/bin/python -m scripts.autorizar_emisor comprobar "RUTA_BILLETERA"
```

Si el archivo resulta ilegible, revisar localmente la ruta, los permisos y el
formato de exportación de `Wallet`.

## Si coincide

1. En la Pi, abrir `http://127.0.0.1:8100/billetera` en un perfil de navegador
   dedicado al emisor. Desde una laptop se puede reenviar ese puerto por SSH
   (`ssh -N -L 127.0.0.1:18100:127.0.0.1:8100 USUARIO@PI`) y abrir
   `http://127.0.0.1:18100/billetera`. Usar el mismo perfil y origen al volver.
   Elegir una contraseña, pulsar **Crear billetera**, resguardar la llave en
   privado y entregar al custodio solo **Tu cuenta → Dirección**. El alta
   concede a esa dirección permisos de emisor en la red académica. Usar el
   código de institución autorizado `UPB`.
   Consultar `next_nonce` en `GET /accounts/UPB780F80F6D68015E955B60BD6BEAB9F22`
   de la API interna donde se enviará el alta. Coordinar con el custodio
   para que otra operación de la autoridad no consuma ese nonce.
2. El custodio firma sin conexión. Sustituir `DIRECCION_EMISOR` y `SIGUIENTE_NONCE`.

   ```powershell
   venv\Scripts\python.exe -m scripts.autorizar_emisor firmar "RUTA_BILLETERA" --emisor DIRECCION_EMISOR --institucion UPB --nonce SIGUIENTE_NONCE --salida alta.json
   ```

   ```bash
   venv/bin/python -m scripts.autorizar_emisor firmar "RUTA_BILLETERA" --emisor DIRECCION_EMISOR --institucion UPB --nonce SIGUIENTE_NONCE --salida alta.json
   ```

3. Enviar solo `alta.json` a `POST /transactions` en la API interna.
   La billetera permanece con el custodio. Guardar el `tx_id` devuelto.

   ```bash
   curl -fsS -H 'Content-Type: application/json' --data-binary '@alta.json' 'URL_API_INTERNA/transactions'
   ```

4. En las cuatro réplicas, esperar `confirmed` en
   `GET /transactions/{tx_id}/status` e `is_issuer: true` en
   `GET /issuers/{address}/budget`. Comparar altura y hash del bloque. Validar
   la inclusión Merkle y las tres firmas PBFT con
   `scripts/verificar_prueba.py <tx_id> --base-url <URL_API_INTERNA> --replicas <LISTA_PUBLICA_CONFIABLE>`
   en cada réplica.
5. Abrir `/emisor` en un origen local de confianza, como `http://localhost`
   mediante un túnel SSH a la API interna, o en el HTTPS confiable del emisor.
   Desbloquear la cuenta con la llave del emisor. Usar una dirección de titular
   ficticio distinta y el título `PRUEBA — SIN VALIDEZ ACADÉMICA`.
   Pulsar **Previsualizar emisión** y **Firmar y emitir**. Guardar el ID del
   diploma y el de la transacción. Repetir la comprobación Merkle y PBFT para la emisión.
   Verificar el mismo ID de credencial y estado en las cuatro réplicas.
   Descargar `GET /credentials/{id}/qr` de cada una y comprobar que los cuatro
   QR abren la misma URL canónica del verificador para ese ID. Escanear el QR y
   comprobar el veredicto público.

## Si no aparece una coincidencia

1. Pedir al custodio que revise el inventario y los respaldos autorizados de la
   instalación inicial. Repetir la prueba local con cada candidato. Registrar
   qué ubicaciones de custodia se revisaron y sus resultados, sin copiar las
   billeteras al registro.
2. Si se agotan las copias, dejar el alta pendiente y escalar el incidente a la
   universidad. El protocolo actual carece de una operación de rotación o
   recuperación de la autoridad. Una billetera nueva tiene otra dirección y la
   red existente rechazará su firma de alta. Una dirección de emisor ya
   registrada conserva sus permisos bajo las reglas de la red.
3. Conservar el génesis, las bases y los certificados existentes. Si la
   universidad decide abrir una red sucesora, establecer explícitamente su
   nueva autoridad, su génesis y la custodia, y acordar cómo se verificarán las
   credenciales históricas antes de cualquier cambio operativo.
