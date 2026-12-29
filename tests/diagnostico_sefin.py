"""Só informa: este computador consegue falar com a Sefin Nacional e confiar no site dela?

Mostra quem emitiu o certificado do site e se a conexão passa com os certificados do Python (certifi)
e com os do Windows. Sem certificado de cliente, o servidor deve recusar a nota, e é isso que se espera ver.
"""
import ssl
from datetime import datetime, timezone

import httpx
from cryptography import x509

HOSTS = {"sefin.producaorestrita.nfse.gov.br": "/SefinNacional", "sefin.nfse.gov.br": "/v2"}  # v2 = leiaute 1.02
ROTA = "/nfse/" + "0" * 50


def certificado_do_site(host: str) -> str:
    pem = ssl.get_server_certificate((host, 443), timeout=20)
    c = x509.load_pem_x509_certificate(pem.encode())
    return f"{c.subject.rfc4514_string()} | emitido por {c.issuer.rfc4514_string()} | vale até {c.not_valid_after_utc:%d/%m/%Y}"


def tentar(rotulo: str, **opcoes) -> None:
    try:
        r = httpx.get(f"https://{host}{HOSTS[host]}{ROTA}", timeout=30, **opcoes)
        print(f"  {rotulo}: HTTP {r.status_code} {r.text[:160]!r}", flush=True)
        print(f"  relógio: site {r.headers.get('date')} | aqui {datetime.now(timezone.utc):%H:%M:%S}", flush=True)
    except Exception as e:  # noqa: BLE001  é só um diagnóstico
        print(f"  {rotulo}: {type(e).__name__}: {str(e)[:300]}", flush=True)


for host in HOSTS:
    print(f"== {host}", flush=True)
    try:
        print("  site:", certificado_do_site(host), flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"  site: {type(e).__name__}: {str(e)[:300]}", flush=True)
    tentar("certificados do Python (certifi)")
    try:
        import truststore
        tentar("certificados do Windows", verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    except ImportError:
        print("  certificados do Windows: truststore não instalado", flush=True)
