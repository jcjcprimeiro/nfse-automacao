import base64
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from cryptography.x509.oid import NameOID

from app.assinatura import DSIG, NFSE, assinar
from app.dps import montar_dps, para_bytes


def _cert_teste():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TESTE:12345678000190")])
    agora = datetime.now(timezone.utc)
    c = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(k.public_key())
         .serial_number(1).not_valid_before(agora).not_valid_after(agora + timedelta(days=1)).sign(k, hashes.SHA256()))
    return k.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()), c.public_bytes(Encoding.PEM)


def conferir(xml: str, assinado: str, algoritmo: str) -> None:
    """Refaz a conta só com texto. Conferir com a mesma biblioteca que assinou repetiria o erro dela (E0714)."""
    def conta(tag: str, ns: str) -> bytes:
        trecho = re.search(f"<{tag}[ >].*?</{tag}>", xml, re.S).group(0)
        trecho = trecho.replace(f"<{tag}", f'<{tag} xmlns="{ns}"', 1)
        return re.sub(r"<(\w+)([^<>]*)/>", r"<\1\2></\1>", trecho).encode()

    def campo(tag: str) -> bytes:
        return base64.b64decode(re.search(f"<{tag}>([^<]*)</{tag}>", xml).group(1))
    assert campo("DigestValue") == hashlib.new(algoritmo, conta(assinado, NFSE)).digest()
    certificado = x509.load_der_x509_certificate(campo("X509Certificate"))
    certificado.public_key().verify(campo("SignatureValue"), conta("SignedInfo", DSIG), padding.PKCS1v15(),
                                    {"sha256": hashes.SHA256, "sha1": hashes.SHA1}[algoritmo]())


@pytest.mark.parametrize("algoritmo", ["sha256", "sha1"])
def test_outro_programa_aceita_a_assinatura(pedido, algoritmo):
    pedido.servico.descricao = "Sessões de fisioterapia & RPG <avaliação>\nDias 5, 6 e 12\r\nSão 3"
    chave, cert = _cert_teste()
    xml = para_bytes(assinar(montar_dps(pedido, "2"), chave, cert, algoritmo)).decode()
    assert 'xmlns=""' not in xml and "&#13;" not in xml and "\r" not in xml

    conferir(xml, "infDPS", algoritmo)
    if pasta := os.getenv("ASSINADAS"):  # no Windows, o .NET confere estes arquivos (conferir_assinatura.ps1)
        Path(pasta, f"{algoritmo}.xml").write_bytes(xml.encode())


def test_assinatura_sem_prefixo(pedido):
    chave, cert = _cert_teste()
    assinado = assinar(montar_dps(pedido, "2"), chave, cert)
    sig = assinado.find("{http://www.w3.org/2000/09/xmldsig#}Signature")
    assert sig is not None and sig.prefix is None
