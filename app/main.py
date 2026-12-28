"""API do fluxo: cliente pede (web ou WhatsApp), escritório aprova, sistema emite.

Rodar: uvicorn app.main:app --reload   (abre a documentação em /docs)
"""
import logging
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from comum import cnpj_valido, cpf_valido

from . import acesso, arquivos, cadastro, config, configuracao, emissores, fila
from .certificados import CofreCertificados
from .modelos import Pedido, Prestador, Status
from .whatsapp import webhook

log = logging.getLogger("nfse")
ROBO: dict = {}  # robo.py grava aqui se o WhatsApp está chegando; o painel mostra para a equipe
app = FastAPI(title="Emissão de NFS-e - Excelência Contábil (teste)")
app.include_router(webhook.router)
app.include_router(configuracao.router)
app.middleware("http")(acesso.exigir_senha)  # antes do CORS: o CORS responde primeiro

# O painel (docs/painel.html) pode falar com esta API de duas formas:
# 1) aberto por aqui mesmo, em http://localhost:8000/painel/painel.html (mesma origem);
# 2) aberto no GitHub Pages, chamando http://localhost:8000 (precisa do CORS abaixo).
app.add_middleware(
    CORSMiddleware,
    allow_origins=acesso.ORIGENS_PAINEL,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)
_DOCS = Path(__file__).resolve().parent.parent / "docs"
if _DOCS.is_dir():
    app.mount("/painel", StaticFiles(directory=_DOCS, html=True), name="painel")


@app.get("/", include_in_schema=False)
def inicio():
    return RedirectResponse("/painel/painel.html" + ("#notas" if configuracao.equipe() else ""))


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
        "equipe": configuracao.equipe(),
        "emissao": configuracao.modo_emissao(),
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
    pdf_b64: str = ""  # PDF baixado do portal, para o robô mandar junto


class NotaDoPainel(BaseModel):
    """Nota criada pela equipe no painel, para uma empresa já cadastrada em Clientes."""
    telefone: str
    cnpj: str
    tomador_documento: str
    tomador_nome: str
    tomador_email: str = ""
    servico: str
    descricao: str
    valor: Decimal
    competencia: date
    avisar: bool = True  # manda a nota para o WhatsApp do cliente depois de emitida


class Arquivo(BaseModel):
    pdf_b64: str


class Devolucao(BaseModel):
    motivo: str


@app.post("/pedidos", response_model=Pedido)
def criar(p: Pedido):
    return fila.novo(p)


@app.post("/notas", response_model=Pedido)
def criar_nota(n: NotaDoPainel):
    """O pedido entra pendente, igual ao que chega pelo WhatsApp: só sai depois de aprovado."""
    empresa = next((e for e in cadastro.empresas_do_telefone(n.telefone)
                    if re.sub(r"\D", "", e.cnpj) == re.sub(r"\D", "", n.cnpj)), None)
    doc = cnpj_valido(n.tomador_documento) or cpf_valido(n.tomador_documento)
    servico = cadastro.SERVICOS.get(n.servico)
    if not empresa:
        raise HTTPException(404, "Essa empresa não está mais em Clientes.")
    if not doc:
        raise HTTPException(422, "O CNPJ ou CPF de quem recebe a nota está inválido.")
    if doc == re.sub(r"\D", "", empresa.cnpj):
        raise HTTPException(422, "Quem recebe não pode ser a própria empresa que emite a nota.")
    if not servico or not n.descricao.strip() or len(n.tomador_nome.strip()) < 2 or n.valor <= 0:
        raise HTTPException(422, "Preencha quem recebe, o serviço, a descrição e o valor.")
    return fila.novo(Pedido(
        prestador=empresa, tomador_documento=doc, tomador_nome=n.tomador_nome.strip(),
        tomador_email=n.tomador_email.strip() or None, origem="painel",
        telefone_whatsapp=n.telefone if n.avisar else None,
        servico=servico.model_copy(update={"descricao": n.descricao.strip()}), valor=n.valor, competencia=n.competencia))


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


def _exigir_aguardando(p: Pedido, ou_erro: bool = False) -> None:
    if p.status != Status.aguardando and not (ou_erro and p.status == Status.erro):
        raise HTTPException(409, f"Pedido está {p.status.value}")


def _cadastro_atual(p: Pedido) -> Prestador:
    """Se a equipe corrigiu o cadastro da empresa depois do pedido, a nota sai com o dado corrigido."""
    return next((Prestador(**{k: v for k, v in c.items() if k != "telefone"}) for c in cadastro.listar_clientes()
                 if re.sub(r"\D", "", c["cnpj"]) == re.sub(r"\D", "", p.prestador.cnpj)), p.prestador)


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
        _exigir_aguardando(p, ou_erro=True)
        ambiente = "simulado" if cfg.simulado else cfg.ambiente
        if not p.numero_dps or p.ambiente != ambiente:  # a nova tentativa repete o número: não duplica a nota
            p.numero_dps, p.serie_dps, p.ambiente = fila.proximo_numero_dps(), configuracao.serie(), ambiente
        p.aprovado_por, p.status, p.motivo = a.funcionario, Status.emitindo, None
        p.teste = cfg.simulado or cfg.ambiente != "producao"
        p.prestador = _cadastro_atual(p)
        fila.salvar(p)
    try:
        r = emissores.escolher(p, cfg).emitir(p)
        if not r["chave"]:
            raise RuntimeError("A NFS-e Nacional respondeu sem a chave da nota. Clique em Tentar de novo.")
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
    chave = re.sub(r"\s", "", e.chave)
    if chave and not re.fullmatch(r"\d{50}", chave):
        raise HTTPException(422, "A chave de acesso tem 50 números. Confira ou deixe em branco.")
    with fila.TRAVA:
        _exigir_aguardando(p, ou_erro=True)
        if e.pdf_b64:
            _guardar_pdf(p, e.pdf_b64)
        p.aprovado_por, p.chave_acesso, p.status = e.funcionario, chave or None, Status.emitida
        p.teste, p.motivo, p.xml_nfse, p.ambiente = False, None, None, None
        fila.salvar(p)
    return _avisar(p)


def _guardar_pdf(p: Pedido, b64: str) -> None:
    try:
        arquivos.guardar_pdf(p.id, configuracao.abrir_b64(b64))
    except ValueError as e:
        raise HTTPException(422, str(e))
    p.tem_pdf = True


@app.post("/pedidos/{id}/pdf", response_model=Pedido)
def enviar_pdf(id: int, a: Arquivo):
    """Junta o PDF a uma nota já emitida e manda para o cliente pelo WhatsApp."""
    p = _pegar(id)
    if p.status != Status.emitida or p.teste:
        raise HTTPException(409, "Só dá para enviar o PDF de uma nota emitida de verdade.")
    _guardar_pdf(p, a.pdf_b64)
    fila.salvar(p)
    if p.telefone_whatsapp:
        try:
            webhook.canal().enviar_documento(p.telefone_whatsapp, f"NFS-e-{p.id}.pdf", arquivos.ler_pdf(p.id),
                                             "application/pdf")
        except Exception:
            log.exception("PDF do pedido %s não foi entregue", p.id)
            raise HTTPException(502, "O PDF ficou guardado, mas não chegou ao WhatsApp do cliente. Tente de novo.")
    return p


@app.get("/pedidos/{id}/pdf")
def baixar_pdf(id: int):
    conteudo = arquivos.ler_pdf(_pegar(id).id)
    if not conteudo:
        raise HTTPException(404, "Essa nota não tem PDF guardado.")
    return Response(conteudo, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="NFS-e-{id}.pdf"'})


@app.post("/pedidos/{id}/devolver", response_model=Pedido)
def devolver(id: int, d: Devolucao):
    p = _pegar(id)
    with fila.TRAVA:
        _exigir_aguardando(p, ou_erro=True)
        p.status, p.motivo = Status.devolvida, d.motivo
        fila.salvar(p)
    return _avisar(p)
