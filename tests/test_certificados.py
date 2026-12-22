from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, pkcs12
from cryptography.x509.oid import NameOID

from app.certificados import CofreCertificados, ErroCertificado, cnpj_do_certificado

CNPJ = "12345678000190"


def _pfx(pasta, cnpj_arquivo, cnpj_cert, dias=365, senha="1234"):
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"EMPRESA TESTE LTDA:{cnpj_cert}")])
    agora = datetime.now(timezone.utc)
    c = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(k.public_key())
         .serial_number(1).not_valid_before(agora - timedelta(days=400))
         .not_valid_after(agora + timedelta(days=dias)).sign(k, hashes.SHA256()))
    (pasta / f"{cnpj_arquivo}.pfx").write_bytes(
        pkcs12.serialize_key_and_certificates(b"a1", k, c, None, BestAvailableEncryption(senha.encode())))
    (pasta / f"{cnpj_arquivo}.senha").write_text(senha)
    return c


def test_le_cnpj_do_nome(tmp_path):
    assert cnpj_do_certificado(_pfx(tmp_path, CNPJ, CNPJ)) == CNPJ


def test_carrega_certificado_da_empresa(tmp_path):
    _pfx(tmp_path, CNPJ, CNPJ)
    chave, cert = CofreCertificados(str(tmp_path)).carregar("12.345.678/0001-90")
    assert b"PRIVATE KEY" in chave and b"CERTIFICATE" in cert


def test_recusa_certificado_de_outro_cnpj(tmp_path):
    _pfx(tmp_path, CNPJ, "99999999000199")
    with pytest.raises(ErroCertificado, match="não da empresa"):
        CofreCertificados(str(tmp_path)).carregar(CNPJ)


def test_recusa_certificado_vencido(tmp_path):
    _pfx(tmp_path, CNPJ, CNPJ, dias=-1)
    with pytest.raises(ErroCertificado, match="venceu"):
        CofreCertificados(str(tmp_path)).carregar(CNPJ)


def test_senha_errada_e_ausente(tmp_path):
    _pfx(tmp_path, CNPJ, CNPJ)
    (tmp_path / f"{CNPJ}.senha").write_text("errada")
    with pytest.raises(ErroCertificado, match="Senha errada"):
        CofreCertificados(str(tmp_path)).carregar(CNPJ)
    with pytest.raises(ErroCertificado, match="não encontrado"):
        CofreCertificados(str(tmp_path)).carregar("11111111000111")


def test_lista_e_avisa_vencimento(tmp_path):
    _pfx(tmp_path, CNPJ, CNPJ, dias=10)
    _pfx(tmp_path, "22222222000122", "22222222000122", dias=200)
    cofre = CofreCertificados(str(tmp_path))
    sit = {c["cnpj"]: c["situacao"] for c in cofre.listar()}
    assert sit == {CNPJ: "vence_em_breve", "22222222000122": "ok"}
    assert [c["cnpj"] for c in cofre.vencendo()] == [CNPJ]
    assert all("senha" not in str(c) for c in cofre.listar())
