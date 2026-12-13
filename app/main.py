"""API do fluxo: cliente pede (web ou WhatsApp), escritório aprova, sistema emite.

Rodar: uvicorn app.main:app --reload   (abre a documentação em /docs)
"""
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from . import config, emissores, fila
from .modelos import Pedido, Status
from .whatsapp import webhook

app = FastAPI(title="Emissão de NFS-e - Excelência Contábil (teste)")
app.include_router(webhook.router)


class Aprovacao(BaseModel):
    funcionario: str


class Devolucao(BaseModel):
    motivo: str


@app.post("/pedidos", response_model=Pedido)
def criar(p: Pedido):
    return fila.novo(p)


@app.get("/fila", response_model=list[Pedido])
def ver_fila():
    return [p for p in fila.PEDIDOS.values() if p.status == Status.aguardando]


def _pegar(id: int) -> Pedido:
    if id not in fila.PEDIDOS:
        raise HTTPException(404, "Pedido não encontrado")
    return fila.PEDIDOS[id]


@app.post("/pedidos/{id}/aprovar", response_model=Pedido)
def aprovar(id: int, a: Aprovacao):
    p = _pegar(id)
    if p.status != Status.aguardando:
        raise HTTPException(409, f"Pedido está {p.status.value}")
    cfg = config.carregar()
    p.aprovado_por, p.status, p.numero_dps = a.funcionario, Status.emitindo, fila.proximo_numero_dps()
    try:
        r = emissores.escolher(p, cfg).emitir(p)
        p.chave_acesso, p.xml_nfse, p.status = r["chave"], r["xml"], Status.emitida
    except Exception as e:  # registra e devolve para o escritório tratar
        p.status, p.motivo = Status.erro, str(e)
    # TODO: gerar DANFSe (PDF) a partir do XML autorizado, leiaute da NT 008
    webhook.avisar_emissao(p)
    return p


@app.post("/pedidos/{id}/devolver", response_model=Pedido)
def devolver(id: int, d: Devolucao):
    p = _pegar(id)
    p.status, p.motivo = Status.devolvida, d.motivo
    webhook.avisar_emissao(p)
    return p
