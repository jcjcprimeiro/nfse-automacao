"""Assina a DPS com o certificado A1 (PFX) do prestador, em XMLDSig sem prefixo."""
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, pkcs12
from lxml import etree
from signxml import XMLSigner, methods


def carregar_a1(caminho: str, senha: str | None):
    with open(caminho, "rb") as f:
        chave, cert, _ = pkcs12.load_key_and_certificates(f.read(), senha.encode() if senha else None)
    chave_pem = chave.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    cert_pem = cert.public_bytes(Encoding.PEM)
    return chave_pem, cert_pem


def assinar_dps(dps: etree._Element, chave_pem: bytes, cert_pem: bytes) -> etree._Element:
    inf = dps.find("{http://www.sped.fazenda.gov.br/nfse}infDPS")
    signer = XMLSigner(
        method=methods.enveloped,
        signature_algorithm="rsa-sha256",
        digest_algorithm="sha256",
        c14n_algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315",
    )
    signer.namespaces = {None: "http://www.w3.org/2000/09/xmldsig#"}  # sem prefixo (evita E1228)
    return signer.sign(dps, key=chave_pem, cert=cert_pem, reference_uri="#" + inf.get("Id"))
