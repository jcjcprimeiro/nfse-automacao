"""Escolhe por onde a nota sai: API nacional ou provedor, conforme o município."""
import os
import random
from abc import ABC, abstractmethod
from datetime import datetime, time, timedelta

import httpx

from .config import Config
from .dps import BRT, conferir, id_dps, montar_dps, para_bytes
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


def hora_da_nota(p: Pedido, governo: datetime | None, folga: int) -> datetime:
    """A Sefin recusa nota do futuro (E0008). Vale o relógio dela, com alguns minutos de folga, e não o do computador."""
    hora = (governo or datetime.now(BRT)).astimezone(BRT) - timedelta(minutes=folga)
    return max(hora, datetime.combine(p.competencia, time(), BRT))  # logo depois da meia-noite, não volta para ontem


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
        try:
            cliente = ClienteSefin(self.cfg.url_sefin, chave_pem, cert_pem)
            # Se uma tentativa anterior deste pedido passou sem a resposta chegar, busca a nota em vez de emitir outra.
            if chave := cliente.chave_da_dps(id_dps(p)):
                return {**cliente.consultar(chave), "chave": chave}
            hora, folga, algoritmo = cliente.hora, 2, "sha256"
            while True:
                dps = montar_dps(p, self.cfg.tp_amb, hora_da_nota(p, hora, folga))
                try:
                    return cliente.emitir(para_bytes(self._assinar(dps, chave_pem, cert_pem, algoritmo)))
                except ErroSefin as e:  # recusada não é nota: mandar de novo, com o mesmo número, não duplica
                    if "E0014" in e.codigos and (chave := cliente.chave_da_dps(id_dps(p))):  # já tinha saído
                        return {**cliente.consultar(chave), "chave": chave}
                    if "E0714" in e.codigos and algoritmo == "sha256":
                        algoritmo = "sha1"  # a assinatura do manual antigo
                    elif "E0008" in e.codigos and folga == 2:
                        hora, folga = e.hora or hora, 15  # o processamento pode estar atrás do relógio do site
                    else:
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
