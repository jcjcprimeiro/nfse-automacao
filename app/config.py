"""Configuração. O padrão é sempre o ambiente de teste (produção restrita)."""
import os
from dataclasses import dataclass

# Confirme as URLs no portal oficial (gov.br/nfse) antes de cada mudança de leiaute.
URLS_SEFIN = {
    "producao_restrita": "https://sefin.producaorestrita.nfse.gov.br/SefinNacional",
    "producao": "https://sefin.nfse.gov.br/SefinNacional",
}
TP_AMB = {"producao": "1", "producao_restrita": "2"}


@dataclass(frozen=True)
class Config:
    ambiente: str
    simulado: bool
    cert_caminho: str | None
    cert_senha: str | None
    provedor_alternativo: str
    manual: bool = False  # a equipe emite no portal e registra aqui

    @property
    def url_sefin(self) -> str:
        return URLS_SEFIN[self.ambiente]

    @property
    def tp_amb(self) -> str:
        return TP_AMB[self.ambiente]


def carregar() -> Config:
    ambiente = os.getenv("NFSE_AMBIENTE", "producao_restrita")
    if ambiente not in URLS_SEFIN:
        raise ValueError(f"Ambiente desconhecido: {ambiente}")
    if ambiente == "producao" and os.getenv("PERMITIR_PRODUCAO", "nao") != "sim":
        raise RuntimeError("Produção bloqueada: defina PERMITIR_PRODUCAO=sim conscientemente.")
    return Config(
        ambiente=ambiente,
        simulado=os.getenv("MODO_SIMULADO", "sim") == "sim",
        cert_caminho=os.getenv("CERT_A1_CAMINHO"),
        cert_senha=os.getenv("CERT_A1_SENHA"),
        provedor_alternativo=os.getenv("PROVEDOR_ALTERNATIVO", "focus"),
        manual=os.getenv("EMISSAO_MODO", "automatica") == "manual",
    )
