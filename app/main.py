"""API do fluxo: cliente pede (web ou WhatsApp), escritório aprova, sistema emite.

Rodar: uvicorn app.main:app --reload   (abre a documentação em /docs)
"""
import logging
import os
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import acesso, config, emissores, fila
from .certificados import CofreCertificados
from .modelos import Pedido, Status
from .whatsapp import webhook

log = logging.getLogger("nfse")
ROBO: dict = {}  # robo.py grava aqui se o WhatsApp está chegando; o painel mostra para a equipe
app = FastAPI(title="Emissão de NFS-e - Excelência Contábil (teste)")
app.include_router(webhook.router)
app.middleware("http")(acesso.exigir_senha)  # antes do CORS: o CORS responde primeiro

# O painel (docs/painel.html) pode falar com esta API de duas formas:
# 1) aberto por aqui mesmo, em http://localhost:8000/painel/painel.html (mesma origem);
# 2) aberto no GitHub Pages, chamando http://localhost:8000 (precisa do CORS abaixo).
ORIGENS_PAINEL = os.getenv(
    "PAINEL_ORIGENS", "https://jcjcprimeiro.github.io,http://localhost:8000,http://127.0.0.1:8000"
).split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in ORIGENS_PAINEL if o.strip()],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)
_DOCS = Path(__file__).resolve().parent.parent / "docs"
if _DOCS.is_dir():
    app.mount("/painel", StaticFiles(directory=_DOCS, html=True), name="painel")


@app.get("/", include_in_schema=False)
def inicio():
    return RedirectResponse("/painel/painel.html" + ("#notas" if equipe() else ""))


def equipe() -> list[str]:
    """Quem emite as notas no piloto. Com PAINEL_EQUIPE, o painel mostra só a parte de notas."""
    return [n.strip() for n in os.getenv("PAINEL_EQUIPE", "").split(",") if n.strip()]


@app.get("/status")
def status():
    """O painel mostra isto para a equipe saber se está em simulação ou emitindo de verdade."""
    cfg = config.carregar()
    return {
        "ambiente": cfg.ambiente,
        "simulado": cfg.simulado,
        "manual": cfg.manual,
        "certificado_configurado": bool(CofreCertificados.do_ambiente().listar()),
        "municipios_nacional": sorted(emissores.MUNICIPIOS_NACIONAL),
        "equipe": equipe(),
        "robo": ROBO.get("situacao"),
    }


@app.get("/certificados")
def certificados():
    """Situação dos A1 de cada empresa (validade, CNPJ). Nunca devolve chave nem senha."""
    cofre = CofreCertificados.do_ambiente()
    return {"certificados": cofre.listar(), "atencao": cofre.vencendo()}


class Aprovacao(BaseModel):
    funcionario: str


class EmissaoManual(BaseModel):
    funcionario: str
    chave: str = ""  # chave de acesso de 50 dígitos; vazia se o município não usa o padrão nacional


class Devolucao(BaseModel):
    motivo: str


@app.post("/pedidos", response_model=Pedido)
def criar(p: Pedido):
    return fila.novo(p)


@app.get("/pedidos", response_model=list[Pedido])
def listar():
    return sorted(fila.PEDIDOS.values(), key=lambda p: p.id or 0, reverse=True)


@app.get("/fila", response_model=list[Pedido])
def ver_fila():
    return [p for p in fila.PEDIDOS.values() if p.status == Status.aguardando]


def _pegar(id: int) -> Pedido:
    if id not in fila.PEDIDOS:
        raise HTTPException(404, "Pedido não encontrado")
    return fila.PEDIDOS[id]


def _exigir_aguardando(p: Pedido) -> None:
    if p.status != Status.aguardando:
        raise HTTPException(409, f"Pedido está {p.status.value}")


def _avisar(p: Pedido) -> Pedido:
    """Avisa o cliente. Se o WhatsApp falhar, a nota continua registrada e o painel mostra o problema."""
    try:
        webhook.avisar_emissao(p)
    except Exception:
        log.exception("Aviso do pedido %s não foi entregue", p.id)
        p.aviso_falhou = True
        fila.salvar(p)
    return p


@app.post("/pedidos/{id}/aprovar", response_model=Pedido)
def aprovar(id: int, a: Aprovacao):
    p = _pegar(id)
    cfg = config.carregar()
    if cfg.manual:
        raise HTTPException(409, "Emissão manual: emita a nota no portal e use Registrar nota.")
    with fila.TRAVA:  # dois cliques seguidos não podem emitir duas notas
        _exigir_aguardando(p)
        p.aprovado_por, p.status, p.numero_dps = a.funcionario, Status.emitindo, fila.proximo_numero_dps()
        p.teste = cfg.simulado or cfg.ambiente != "producao"
        fila.salvar(p)
    try:
        r = emissores.escolher(p, cfg).emitir(p)
        p.chave_acesso, p.xml_nfse, p.status = r["chave"], r["xml"], Status.emitida
    except Exception as e:  # registra e devolve para o escritório tratar
        p.status, p.motivo = Status.erro, str(e)
    fila.salvar(p)
    # TODO: gerar DANFSe (PDF) a partir do XML autorizado, leiaute da NT 008
    return _avisar(p)


@app.post("/pedidos/{id}/registrar", response_model=Pedido)
def registrar(id: int, e: EmissaoManual):
    """A equipe já emitiu a nota no portal: guarda a chave e avisa o cliente."""
    p = _pegar(id)
    if not config.carregar().manual:
        raise HTTPException(409, "O registro manual só vale com EMISSAO_MODO=manual.")
    chave = re.sub(r"\s", "", e.chave)
    if chave and not re.fullmatch(r"\d{50}", chave):
        raise HTTPException(422, "A chave de acesso tem 50 números. Confira ou deixe em branco.")
    with fila.TRAVA:
        _exigir_aguardando(p)
        p.aprovado_por, p.chave_acesso, p.status = e.funcionario, chave or None, Status.emitida
        fila.salvar(p)
    return _avisar(p)


@app.post("/pedidos/{id}/devolver", response_model=Pedido)
def devolver(id: int, d: Devolucao):
    p = _pegar(id)
    with fila.TRAVA:
        _exigir_aguardando(p)
        p.status, p.motivo = Status.devolvida, d.motivo
        fila.salvar(p)
    return _avisar(p)
