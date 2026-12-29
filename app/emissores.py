"""Escolhe por onde a nota sai: API nacional ou provedor, conforme o município."""
import os
import random
from abc import ABC, abstractmethod

import httpx

from .config import Config
from .dps import conferir, id_dps, montar_dps, para_bytes
from .modelos import Pedido

# Municípios que emitem pelo padrão nacional. Preencher com a carteira real do escritório
# (consulta: gov.br/nfse > Municípios aderentes). Exemplos abaixo são só para teste.
# Para o teste, defina MUNICIPIOS_NACIONAL=3550308,... no .env com o código do prestador.
MUNICIPIOS_NACIONAL: set[str] = {
    m.strip() for m in os.getenv("MUNICIPIOS_NACIONAL", "5208707,5201108").split(",") if m.strip()
}


class SemResposta(RuntimeError):
    """O envio caiu no meio: a nota pode ter saído. Só uma nova tentativa, com o mesmo número, tira a dúvida."""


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
        from .sefin import ClienteSefin, ErroSefin

        if falta := conferir(p):
            raise RuntimeError(falta)
        chave_pem, cert_pem = self.cofre.carregar(p.prestador.cnpj)  # confere validade e CNPJ
        dps = montar_dps(p, self.cfg.tp_amb)
        try:
            cliente = ClienteSefin(self.cfg.url_sefin, chave_pem, cert_pem)
            # Se uma tentativa anterior deste pedido passou sem a resposta chegar, busca a nota em vez de emitir outra.
            if chave := cliente.chave_da_dps(id_dps(p)):
                return {**cliente.consultar(chave), "chave": chave}
            for algoritmo in ("sha256", "sha1"):
                try:
                    return cliente.emitir(para_bytes(self._assinar(dps, chave_pem, cert_pem, algoritmo)))
                except ErroSefin as e:
                    if "E0014" in e.codigos and (chave := cliente.chave_da_dps(id_dps(p))):  # já tinha saído
                        return {**cliente.consultar(chave), "chave": chave}
                    if algoritmo == "sha1" or "E0714" not in e.codigos:  # recusou a assinatura: tenta a do manual antigo
                        raise
        except httpx.HTTPError as e:
            raise SemResposta(f"A NFS-e Nacional não respondeu ({type(e).__name__}). Clique em Tentar de novo: "
                              "se a nota tiver saído, o sistema encontra em vez de emitir outra.")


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
    if p.prestador.regime in ("simples_nacional", "mei"):  # em qualquer cidade (Resolução CGSN 191/2026)
        return EmissorNacional(cfg)
    if os.getenv("PAINEL_MODO") == "escritorio" or os.getenv("PAINEL_EQUIPE"):
        raise RuntimeError("Esta empresa está fora do Simples, e a emissão automática ainda não atende esse caso. "
                           "Emita no Emissor Nacional ou no site da prefeitura e clique em Emiti no portal.")
    if p.prestador.municipio_ibge in MUNICIPIOS_NACIONAL:
        return EmissorNacional(cfg)
    return EmissorProvedor(cfg)
