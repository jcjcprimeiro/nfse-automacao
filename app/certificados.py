"""Cofre de certificados A1: um por empresa (CNPJ).

Cada cliente do escritório tem o seu A1. Antes de emitir, o sistema escolhe o certificado
pelo CNPJ do prestador e confere três coisas: que ele existe, que não venceu e que o CNPJ
dentro do certificado é o mesmo da empresa. Assim uma nota nunca sai assinada com o
certificado de outro cliente.

Onde ficam (no servidor, NUNCA no repositório):
    CERT_A1_PASTA/12345678000190.pfx     o certificado
    CERT_A1_PASTA/12345678000190.senha   a senha, numa linha (arquivo com permissão 600)
No Windows a senha fica cifrada para o usuário que instalou (app/protecao.py). Num servidor,
troque os arquivos .senha por um gerenciador de segredos implementando `_senha`.

Compatibilidade: sem CERT_A1_PASTA, usa o certificado único de CERT_A1_CAMINHO/CERT_A1_SENHA.

Para ver a situação de todos os certificados:  python -m app.certificados
"""
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, pkcs12
from cryptography.x509.oid import NameOID

from comum import cnpj_valido, gravar_privado

from .protecao import cifrar, decifrar

OID_CNPJ = x509.ObjectIdentifier("2.16.76.1.3.3")  # ICP-Brasil: CNPJ da pessoa jurídica
DIAS_AVISO = 30


class ErroCertificado(Exception):
    pass


@dataclass
class InfoCertificado:
    cnpj_arquivo: str
    cnpj_certificado: str | None
    titular: str
    validade: datetime
    arquivo: str

    @property
    def dias_restantes(self) -> int:
        return (self.validade - datetime.now(timezone.utc)).days

    @property
    def situacao(self) -> str:
        if self.cnpj_certificado and self.cnpj_certificado != self.cnpj_arquivo:
            return "cnpj_diferente"
        if self.dias_restantes < 0:
            return "vencido"
        if self.dias_restantes <= DIAS_AVISO:
            return "vence_em_breve"
        return "ok"

    def resumo(self) -> dict:  # sem segredo nenhum: pode ir para o painel
        return {"cnpj": self.cnpj_arquivo, "titular": self.titular, "validade": self.validade.date().isoformat(),
                "dias_restantes": self.dias_restantes, "situacao": self.situacao}


def _dig(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def cnpj_do_certificado(cert: x509.Certificate) -> str | None:
    """Lê o CNPJ do e-CNPJ: primeiro o campo próprio da ICP-Brasil, depois o nome (RAZAO:CNPJ)."""
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        for nome in san.get_values_for_type(x509.OtherName):
            if nome.type_id == OID_CNPJ:
                d = _dig(nome.value.decode("latin-1", "ignore"))
                if len(d) >= 14:
                    return d[-14:]
    except x509.ExtensionNotFound:
        pass
    cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    if cn and ":" in cn[0].value:
        d = _dig(cn[0].value.rsplit(":", 1)[1])
        if len(d) == 14:
            return d
    return None


class CofreCertificados:
    def __init__(self, pasta: str | None = None, caminho_unico: str | None = None, senha_unica: str | None = None):
        self.pasta = Path(pasta) if pasta else None
        self.caminho_unico, self.senha_unica = caminho_unico, senha_unica

    @classmethod
    def do_ambiente(cls) -> "CofreCertificados":
        pasta = os.getenv("CERT_A1_PASTA") or (None if os.getenv("CERT_A1_CAMINHO") else "dados/certificados")
        return cls(pasta, os.getenv("CERT_A1_CAMINHO"), os.getenv("CERT_A1_SENHA"))

    def _arquivo(self, cnpj: str) -> Path:
        if self.pasta:
            return self.pasta / f"{_dig(cnpj)}.pfx"
        if self.caminho_unico:
            return Path(self.caminho_unico)
        raise ErroCertificado("Nenhum certificado configurado (CERT_A1_PASTA ou CERT_A1_CAMINHO).")

    def _senha(self, cnpj: str) -> str | None:
        if self.pasta:
            f = self.pasta / f"{_dig(cnpj)}.senha"
            return decifrar(f.read_text(encoding="utf-8").strip()) if f.is_file() else None
        return self.senha_unica

    def _abrir(self, cnpj: str):
        arq = self._arquivo(cnpj)
        if not arq.is_file():
            raise ErroCertificado(f"Certificado A1 da empresa {_dig(cnpj)} não encontrado.")
        senha = self._senha(cnpj)
        try:
            chave, cert, _ = pkcs12.load_key_and_certificates(arq.read_bytes(), senha.encode() if senha else None)
        except ValueError:
            raise ErroCertificado(f"Senha errada ou arquivo inválido no certificado da empresa {_dig(cnpj)}.")
        return arq, chave, cert

    @staticmethod
    def ler(conteudo: bytes, senha: str) -> dict:
        """Confere um arquivo A1 antes de guardar: a senha abre, tem chave, é de um CNPJ e não venceu."""
        try:
            chave, cert, _ = pkcs12.load_key_and_certificates(conteudo, senha.encode() if senha else None)
        except ValueError:
            raise ErroCertificado("Não abriu. Confira se a senha está certa e se o arquivo é o A1 (.pfx ou .p12).")
        cnpj = cnpj_valido(cnpj_do_certificado(cert) or "") if cert else None
        if not chave or not cnpj:
            raise ErroCertificado("Esse arquivo não é um certificado A1 de empresa (e-CNPJ) com a chave dentro.")
        if cert.not_valid_after_utc < datetime.now(timezone.utc):
            raise ErroCertificado(f"Esse certificado venceu em {cert.not_valid_after_utc:%d/%m/%Y}.")
        nome = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
        return {"cnpj": cnpj, "titular": nome.rsplit(":", 1)[0].strip(),
                "validade": cert.not_valid_after_utc.date().isoformat()}

    def guardar(self, conteudo: bytes, senha: str) -> dict:
        lido = self.ler(conteudo, senha)
        if not self.pasta:
            raise ErroCertificado("Defina CERT_A1_PASTA para guardar certificados.")
        self.pasta.mkdir(parents=True, exist_ok=True, mode=0o700)
        gravar_privado(self.pasta / f"{lido['cnpj']}.senha", cifrar(senha))
        pfx = self.pasta / f"{lido['cnpj']}.pfx"
        pfx.touch(mode=0o600, exist_ok=True)
        pfx.write_bytes(conteudo)
        return lido

    def remover(self, cnpj: str) -> None:
        for fim in ("pfx", "senha"):
            (self.pasta / f"{_dig(cnpj)}.{fim}").unlink(missing_ok=True)

    def info(self, cnpj: str) -> InfoCertificado:
        arq, _, cert = self._abrir(cnpj)
        cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        return InfoCertificado(_dig(cnpj), cnpj_do_certificado(cert), cn[0].value if cn else "",
                               cert.not_valid_after_utc, arq.name)

    def carregar(self, cnpj: str) -> tuple[bytes, bytes]:
        """Devolve (chave_pem, cert_pem) só se o certificado puder assinar por esta empresa."""
        arq, chave, cert = self._abrir(cnpj)
        info = self.info(cnpj)
        if info.situacao == "cnpj_diferente":
            raise ErroCertificado(f"O certificado {arq.name} é do CNPJ {info.cnpj_certificado}, "
                                  f"não da empresa {_dig(cnpj)}.")
        if info.situacao == "vencido":
            raise ErroCertificado(f"O certificado da empresa {_dig(cnpj)} venceu em {info.validade:%d/%m/%Y}.")
        return (chave.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()),
                cert.public_bytes(Encoding.PEM))

    def listar(self) -> list[dict]:
        if self.pasta and self.pasta.is_dir():
            cnpjs = sorted(p.stem for p in self.pasta.glob("*.pfx"))
        elif self.caminho_unico and Path(self.caminho_unico).is_file():
            cnpjs = [""]
        else:
            return []
        out = []
        for c in cnpjs:
            try:
                out.append(self.info(c).resumo())
            except ErroCertificado as e:
                out.append({"cnpj": c, "situacao": "erro", "erro": str(e)})
        return out

    def vencendo(self, dias: int = DIAS_AVISO) -> list[dict]:
        return [c for c in self.listar() if c.get("situacao") in ("vencido", "vence_em_breve", "erro")
                or c.get("dias_restantes", 999) <= dias]


if __name__ == "__main__":
    for c in CofreCertificados.do_ambiente().listar():
        print(c)
