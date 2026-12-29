"""Assina a DPS ou o pedido de cancelamento com o certificado A1 (PFX) do prestador, em XMLDSig sem prefixo.

Não usa signxml: ele canonicaliza o SignedInfo dentro do documento, e nesse caso a libxml2 põe xmlns="" onde não
existe. A conta da assinatura sai errada, só outro programa percebe, e a Sefin recusa a nota (E0714).
"""
import base64
import hashlib

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.serialization import (Encoding, NoEncryption, PrivateFormat, load_pem_private_key,
                                                          pkcs12)
from lxml import etree

NFSE, DSIG = "http://www.sped.fazenda.gov.br/nfse", "http://www.w3.org/2000/09/xmldsig#"
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
# nome: (hash da conta, SignatureMethod, DigestMethod). O manual antigo do governo pede SHA-1 e os novos não dizem.
ALGORITMOS = {
    "sha256": (hashes.SHA256, "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256", "http://www.w3.org/2001/04/xmlenc#sha256"),
    "sha1": (hashes.SHA1, DSIG + "rsa-sha1", DSIG + "sha1"),
}


def carregar_a1(caminho: str, senha: str | None):
    with open(caminho, "rb") as f:
        chave, cert, _ = pkcs12.load_key_and_certificates(f.read(), senha.encode() if senha else None)
    chave_pem = chave.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    cert_pem = cert.public_bytes(Encoding.PEM)
    return chave_pem, cert_pem


def canonico(el: etree._Element) -> bytes:
    """O elemento sozinho, relido do zero: canonicalizar um pedaço do documento é o que a libxml2 faz errado."""
    texto = etree.tostring(el, encoding="UTF-8", with_tail=False)
    return etree.tostring(etree.fromstring(texto), method="c14n")


def _b64(dado: bytes) -> str:
    return base64.b64encode(dado).decode()


def assinar(doc: etree._Element, chave_pem: bytes, cert_pem: bytes, algoritmo: str = "sha256") -> etree._Element:
    """Assina o primeiro elemento do documento, que é o que leva o Id (infDPS ou infPedReg)."""
    resumo, metodo, metodo_resumo = ALGORITMOS[algoritmo]
    doc = etree.fromstring(etree.tostring(doc, encoding="UTF-8"))
    inf = doc[0]

    def novo(pai, nome: str, texto: str | None = None, **atributos) -> etree._Element:
        el = etree.SubElement(pai, f"{{{DSIG}}}{nome}", **atributos)
        el.text = texto
        return el

    sig = etree.SubElement(doc, f"{{{DSIG}}}Signature", nsmap={None: DSIG})  # sem prefixo (evita E1228)
    info = novo(sig, "SignedInfo")
    novo(info, "CanonicalizationMethod", Algorithm=C14N)
    novo(info, "SignatureMethod", Algorithm=metodo)
    ref = novo(info, "Reference", URI="#" + inf.get("Id"))
    transf = novo(ref, "Transforms")
    novo(transf, "Transform", Algorithm=DSIG + "enveloped-signature")
    novo(transf, "Transform", Algorithm=C14N)
    novo(ref, "DigestMethod", Algorithm=metodo_resumo)
    novo(ref, "DigestValue", _b64(hashlib.new(algoritmo, canonico(inf)).digest()))
    chave = load_pem_private_key(chave_pem, None)
    novo(sig, "SignatureValue", _b64(chave.sign(canonico(info), padding.PKCS1v15(), resumo())))
    cert = x509.load_pem_x509_certificate(cert_pem).public_bytes(Encoding.DER)
    novo(novo(novo(sig, "KeyInfo"), "X509Data"), "X509Certificate", _b64(cert))
    return doc
