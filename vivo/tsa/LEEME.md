# Raíz de confianza de la TSA

`cacert.pem` es el certificado raíz de la autoridad de sellado de tiempo (FreeTSA,
https://freetsa.org/files/cacert.pem). La puntuación del vivo verifica con él cada sello de
tiempo RFC 3161 (`tiempo/<día>/<versión>.tsr` en la rama `sellos`). Sin este archivo ningún
sello acredita su hora y todos los días van a la regla C.

Al añadirlo o renovarlo: comprobar su huella SHA-256 con la publicada por la TSA y
confirmarlo en git por PR (nunca lo cambia el proceso automático).

## Certificado instalado (15/12/2026)

- Descargado de https://freetsa.org/files/cacert.pem (2833 bytes).
- Sujeto: `O=Free TSA, OU=Root CA, CN=www.freetsa.org`, válido de 2016-03-13 a 2041-03-07.
- SHA-256 del certificado (huella X.509): `A6:37:9E:7C:EC:C0:5F:AA:3C:BF:07:60:13:D7:45:E3:27:BB:BA:A3:8C:0B:9A:F2:24:69:D4:70:1D:18:AA:BC`.
- SHA-256 del archivo: `2151b61137ffa86bf664691ba67e7da0b19f98c758e3d228d5d8ebf27e044438`.
- Prueba de extremo a extremo: un sello real pedido a https://freetsa.org/tsr verificó «OK» con `openssl ts -verify -CAfile cacert.pem`.
