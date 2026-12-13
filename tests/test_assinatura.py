from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from cryptography.x509.oid import NameOID

from app.assinatura import assinar_dps
from app.dps import montar_dps


def _cert_teste():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TESTE:12345678000190")])
    agora = datetime.now(timezone.utc)
    c = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(k.public_key())
         .serial_number(1).not_valid_before(agora).not_valid_after(agora + timedelta(days=1)).sign(k, hashes.SHA256()))
    return k.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()), c.public_bytes(Encoding.PEM)


def test_assinatura_sem_prefixo(pedido):
    chave, cert = _cert_teste()
    assinado = assinar_dps(montar_dps(pedido, "2"), chave, cert)
    sig = assinado.find("{http://www.w3.org/2000/09/xmldsig#}Signature")
    assert sig is not None and sig.prefix is None
