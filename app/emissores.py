"""Escolhe por onde a nota sai: API nacional ou provedor, conforme o município."""
import os
import random
from abc import ABC, abstractmethod

from .config import Config
from .dps import id_dps, montar_dps, para_bytes
from .modelos import Pedido

# Municípios que emitem pelo padrão nacional. Preencher com a carteira real do escritório
# (consulta: gov.br/nfse > Municípios aderentes). Exemplos abaixo são só para teste.
# Para o teste, defina MUNICIPIOS_NACIONAL=3550308,... no .env com o código do prestador.
MUNICIPIOS_NACIONAL: set[str] = {
    m.strip() for m in os.getenv("MUNICIPIOS_NACIONAL", "5208707,5201108").split(",") if m.strip()
}


class Emissor(ABC):
    @abstractmethod
    def emitir(self, p: Pedido) -> dict: ...


class EmissorSimulado(Emissor):
    """Não chama nenhuma API. Usado em demonstração e testes."""

    def __init__(self, cfg: Config):
        self.cfg = cfg

    def emitir(self, p: Pedido) -> dict:
        xml = para_bytes(montar_dps(p, self.cfg.tp_amb)).decode()
        base = id_dps(p)[3:]
        chave = (base + "".join(random.choices("0123456789", k=50)))[:50]
        return {"chave": chave, "xml": xml, "simulado": True}


class EmissorNacional(Emissor):
    """Assina com o A1 da própria empresa (escolhido pelo CNPJ) e envia à Sefin Nacional."""

    def __init__(self, cfg: Config, cofre=None):
        from .assinatura import assinar_dps
        from .certificados import CofreCertificados

        self.cfg = cfg
        self.cofre = cofre or CofreCertificados.do_ambiente()
        self._assinar = assinar_dps

    def emitir(self, p: Pedido) -> dict:
        from .sefin import ClienteSefin

        chave_pem, cert_pem = self.cofre.carregar(p.prestador.cnpj)  # confere validade e CNPJ
        cliente = ClienteSefin(self.cfg.url_sefin, chave_pem, cert_pem)
        if cliente.dps_existe(id_dps(p)):
            raise RuntimeError("DPS já enviada; consulte antes de reenviar.")
        dps = self._assinar(montar_dps(p, self.cfg.tp_amb), chave_pem, cert_pem)
        return cliente.emitir(para_bytes(dps))


class EmissorProvedor(Emissor):
    """Ponto de encaixe para Focus NFe ou PlugNotas nos municípios fora do padrão nacional.

    Cada provedor tem API própria em JSON e ambiente de homologação. Implementar quando
    soubermos quais municípios da carteira precisam disso.
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg

    def emitir(self, p: Pedido) -> dict:
        raise NotImplementedError(f"Provedor '{self.cfg.provedor_alternativo}' ainda não integrado")


def escolher(p: Pedido, cfg: Config) -> Emissor:
    if cfg.simulado:
        return EmissorSimulado(cfg)
    if p.prestador.municipio_ibge in MUNICIPIOS_NACIONAL:
        return EmissorNacional(cfg)
    return EmissorProvedor(cfg)
