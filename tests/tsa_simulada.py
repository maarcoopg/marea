"""TSA RFC 3161 simulada con openssl (sin red): raíz, certificado de sellado y respuestas."""

from __future__ import annotations

import subprocess
from pathlib import Path

from marea.jobs import tiempo

CONFIG = """
[tsa]
default_tsa = tsa1

[tsa1]
dir = {dir}
serial = $dir/serial
crypto_device = builtin
signer_cert = $dir/tsa.crt
certs = $dir/ca.pem
signer_key = $dir/tsa.key
signer_digest = sha256
default_policy = 1.2.3.4.1
digests = sha256
accuracy = secs:1
ordering = yes
tsa_name = yes
ess_cert_id_chain = no
ess_cert_id_alg = sha256
"""


def _ok(*args: str) -> None:
    proc = subprocess.run([tiempo.openssl(), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"openssl {args[0]}: {proc.stderr[-400:]}")


class TSASimulada:
    """Autoridad de sellado local. ``transporte`` firma con la hora actual del sistema."""

    def __init__(self, carpeta: Path) -> None:
        d = Path(carpeta)
        d.mkdir(parents=True, exist_ok=True)
        self.dir = d
        self.ca = d / "ca.pem"
        _ok(
            "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(d / "ca.key"),
            "-out", str(self.ca), "-subj", "/CN=CA de prueba", "-days", "30",
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        )  # fmt: skip
        _ok(
            "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(d / "tsa.key"),
            "-out", str(d / "tsa.csr"), "-subj", "/CN=TSA de prueba",
        )  # fmt: skip
        (d / "ext.cnf").write_text(
            "basicConstraints=CA:FALSE\nextendedKeyUsage=critical,timeStamping\n"
            "keyUsage=critical,digitalSignature\n",
            encoding="utf-8",
        )
        _ok(
            "x509", "-req", "-in", str(d / "tsa.csr"), "-CA", str(self.ca),
            "-CAkey", str(d / "ca.key"), "-CAcreateserial", "-out", str(d / "tsa.crt"),
            "-days", "30", "-extfile", str(d / "ext.cnf"),
        )  # fmt: skip
        (d / "serial").write_text("01\n", encoding="utf-8")
        (d / "ts.cnf").write_text(CONFIG.format(dir=d.as_posix()), encoding="utf-8")
        self.peticiones = 0

    def transporte(self, peticion: bytes) -> bytes:
        self.peticiones += 1
        q, r = self.dir / "q.tsq", self.dir / "r.tsr"
        q.write_bytes(peticion)
        _ok(
            "ts", "-reply", "-config", str(self.dir / "ts.cnf"), "-queryfile", str(q),
            "-out", str(r),
        )  # fmt: skip
        return r.read_bytes()
