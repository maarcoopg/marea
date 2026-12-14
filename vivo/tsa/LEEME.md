# Raíz de confianza de la TSA

`cacert.pem` es el certificado raíz de la autoridad de sellado de tiempo (FreeTSA,
https://freetsa.org/files/cacert.pem). La puntuación del vivo verifica con él cada sello de
tiempo RFC 3161 (`tiempo/<día>/<versión>.tsr` en la rama `sellos`). Sin este archivo ningún
sello acredita su hora y todos los días van a la regla C.

Al añadirlo o renovarlo: comprobar su huella SHA-256 con la publicada por la TSA y
confirmarlo en git por PR (nunca lo cambia el proceso automático).
