"""Cancela uma NFS-e já autorizada, com o evento e101101 (leiaute 1.02, Anexo II e Manual dos Contribuintes).

O pedido vai assinado com o A1 de quem emitiu, para o mesmo ambiente em que a nota saiu. Quem define o prazo e o valor
máximo é a prefeitura: fora disso, só por análise fiscal no Emissor Nacional.
"""
from datetime import datetime, timedelta

import httpx
from lxml import etree

from . import config
from .assinatura import assinar
from .certificados import CofreCertificados
from .dps import BRT, NS, VERSAO, para_bytes, so_digitos
from .modelos import Pedido
from .sefin import ClienteSefin, ErroSefin

MOTIVOS = {"1": "Erro na emissão", "2": "Serviço não prestado", "9": "Outros"}
JA_REGISTRADO = {"E0802", "E0840"}
PREFEITURA = {
    "E0820": "a prefeitura bloqueou o cancelamento das notas desta empresa",
    "E0822": "o prazo que a prefeitura dá para cancelar já passou",
    "E0823": "o valor passa do limite que a prefeitura deixa cancelar direto",
    "E0824": "a prefeitura não deixa cancelar direto uma nota sem tomador identificado",
    "E0827": "o imposto desta nota já foi recolhido",
    "E0844": "a prefeitura bloqueou o cancelamento das notas deste mês",
}
DUVIDA = ("O governo não confirmou o cancelamento. Clique em Cancelar nota de novo: se já tiver sido cancelada, o sistema "
          "percebe. Se não der certo, cancele no Emissor Nacional.")


def ambiente_da_nota(p: Pedido) -> str:
    """Onde a nota existe. A que a equipe emitiu no portal e registrou aqui é sempre valendo."""
    return p.ambiente or ("simulado" if p.teste else "producao")


def montar(p: Pedido, tp_amb: str, codigo: str, justificativa: str, agora: datetime) -> etree._Element:
    raiz = etree.Element(f"{{{NS}}}pedRegEvento", nsmap={None: NS}, versao=VERSAO)
    inf = etree.SubElement(raiz, f"{{{NS}}}infPedReg", Id=f"PRE{p.chave_acesso}101101")

    def novo(pai, nome: str, texto: str | None = None) -> etree._Element:
        el = etree.SubElement(pai, f"{{{NS}}}{nome}")
        el.text = texto
        return el

    novo(inf, "tpAmb", tp_amb)
    novo(inf, "verAplic", "nfse-automacao-0.2")
    novo(inf, "dhEvento", agora.astimezone(BRT).replace(microsecond=0).isoformat())
    novo(inf, "CNPJAutor", so_digitos(p.prestador.cnpj))
    novo(inf, "chNFSe", p.chave_acesso)
    evento = novo(inf, "e101101")
    novo(evento, "xDesc", "Cancelamento de NFS-e")
    novo(evento, "cMotivo", codigo)
    novo(evento, "xMotivo", justificativa)
    return raiz


def cancelar(p: Pedido, codigo: str, justificativa: str, cofre: CofreCertificados | None = None) -> str | None:
    """Só volta sem erro se o governo confirmou. Devolve o XML do evento."""
    ambiente = ambiente_da_nota(p)
    if ambiente == "simulado":
        return None
    chave_pem, cert_pem = (cofre or CofreCertificados.do_ambiente()).carregar(p.prestador.cnpj)
    cliente = ClienteSefin(config.URLS_SEFIN[ambiente], chave_pem, cert_pem)
    if evento := cliente.cancelamento(p.chave_acesso):  # a resposta de uma tentativa anterior se perdeu
        return evento
    hora, folga, algoritmo = cliente.hora or datetime.now(BRT), 2, "sha256"
    while True:
        pedido = montar(p, config.TP_AMB[ambiente], codigo, justificativa, hora - timedelta(minutes=folga))
        try:
            return cliente.cancelar(p.chave_acesso, para_bytes(assinar(pedido, chave_pem, cert_pem, algoritmo)))
        except httpx.HTTPError:  # caiu no meio: pode ter passado
            if evento := cliente.cancelamento(p.chave_acesso):
                return evento
            raise
        except ErroSefin as e:
            if JA_REGISTRADO & set(e.codigos) and (evento := cliente.cancelamento(p.chave_acesso)):
                return evento
            if "E0714" in e.codigos and algoritmo == "sha256":
                algoritmo = "sha1"  # a assinatura do manual antigo, como na emissão
            elif "E1843" in e.codigos and folga == 2:
                hora, folga = e.hora or hora, 15  # hora no futuro: o processamento pode estar atrás do relógio do site
            else:
                raise


def explicar(e: Exception) -> str:
    """O que mostrar à equipe quando não cancelou."""
    if isinstance(e, httpx.HTTPStatusError):
        return f"{DUVIDA} (O sistema do governo respondeu com erro {e.response.status_code}.)"
    if isinstance(e, httpx.HTTPError):
        return DUVIDA
    if isinstance(e, ErroSefin):
        if motivo := next((f"{PREFEITURA[c]} ({c})" for c in e.codigos if c in PREFEITURA), None):
            return (f"A nota continua valendo: {motivo}. Peça o cancelamento por análise fiscal no Emissor Nacional ou fale "
                    "com a prefeitura.")
        return f"A nota continua valendo. {e}"
    return f"A nota não foi cancelada. {e}"
