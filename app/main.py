"""API do fluxo: cliente pede (web ou WhatsApp), escritório aprova, sistema emite.

Rodar: uvicorn app.main:app --reload   (abre a documentação em /docs)
"""
import logging
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from comum import cnpj_valido, cpf_valido

from . import acesso, arquivos, cadastro, cancelamento, config, configuracao, danfse, dps, emissores, fila, tabelas
from .certificados import CofreCertificados
from .modelos import Cancelamento, ComercioExterior, Endereco, Pedido, Prestador, Retencoes, Servico, Status
from .whatsapp import webhook

log = logging.getLogger("nfse")
CANCELANDO: set[int] = set()  # notas com o cancelamento a caminho do governo agora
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
    iss_nao_retido: bool = False  # resposta dada na conferência, quando o pedido chegou sem ela


class EmissaoManual(BaseModel):
    funcionario: str
    chave: str = ""  # chave de acesso, 50 letras e números; vazia se o município não usa o padrão nacional
    pdf_b64: str = ""  # PDF baixado do portal, para o robô mandar junto


class NotaDoPainel(BaseModel):
    """Nota criada ou corrigida pela equipe, para uma empresa já cadastrada em Clientes."""
    telefone: str
    cnpj: str
    aliquota_simples: str = ""  # só quando falta no cadastro; fica salva lá
    tomador_documento: str = ""
    tomador_sem_nif: Literal["", "1", "2"] = ""
    tomador_nome: str
    tomador_email: str = ""
    tomador_telefone: str = ""
    tomador_im: str = ""
    tomador_endereco: Endereco | None = None
    servico: str
    nbs: str | None = None  # None: usa a do cadastro. Vazia: a equipe escolheu não informar
    municipio_prestacao: str = ""  # vazio = cidade da empresa que emite
    pais_prestacao: str = ""
    exterior: ComercioExterior | None = None
    descricao: str
    info_complementar: str = ""
    documento_tecnico: str = ""
    documento_referencia: str = ""
    pedido_compra: str = ""
    valor: Decimal
    desconto_incondicionado: Decimal | None = None
    desconto_condicionado: Decimal | None = None
    retencoes: Retencoes = Retencoes()
    competencia: date
    avisar: bool = True  # manda a nota para o WhatsApp do cliente depois de emitida


class Arquivo(BaseModel):
    pdf_b64: str = ""  # vazio = manda o PDF que já está guardado


class Devolucao(BaseModel):
    motivo: str


class PedidoCancelamento(BaseModel):
    funcionario: str
    codigo: Literal["1", "2", "9"]  # erro na emissão, serviço não prestado, outros
    justificativa: str
    confirmacao: str = ""
    no_portal: bool = False  # já foi cancelada no Emissor Nacional: só marca aqui
    avisar: bool = True


@app.post("/pedidos", response_model=Pedido)
def criar(p: Pedido):
    return fila.novo(p)


def _recusar(se: bool, motivo: str) -> None:
    if se:
        raise HTTPException(422, motivo)


def _montar(n: NotaDoPainel) -> Pedido:
    empresa = next((e for e in cadastro.empresas_do_telefone(n.telefone)
                    if re.sub(r"\D", "", e.cnpj) == re.sub(r"\D", "", n.cnpj)), None)
    if not empresa:
        raise HTTPException(404, "Essa empresa não está mais em Clientes.")
    e = n.tomador_endereco
    if fora := bool(e and e.pais):
        doc = dps.texto(n.tomador_documento, 40)
        _recusar(not doc and not n.tomador_sem_nif, "Preencha o número fiscal de quem recebe (NIF) ou diga por que não há.")
    else:
        doc = cnpj_valido(n.tomador_documento) or cpf_valido(n.tomador_documento)
        _recusar(not doc, "O CNPJ ou CPF de quem recebe a nota está inválido.")
        _recusar(doc == re.sub(r"\D", "", empresa.cnpj), "Quem recebe não pode ser a própria empresa que emite a nota.")
    _recusar(len(n.tomador_nome.strip()) < 2, "Preencha o nome de quem recebe.")
    _recusar(not n.descricao.strip(), "Escreva a descrição do serviço.")
    _recusar(n.valor <= 0, "Informe um valor maior que zero.")
    fone = re.sub(r"\D", "", n.tomador_telefone)
    _recusar(bool(fone) and not 6 <= len(fone) <= 20, "O telefone de quem recebe está incompleto.")
    descontos = (n.desconto_incondicionado or 0) + (n.desconto_condicionado or 0)
    _recusar(descontos < 0 or descontos >= n.valor, "Os descontos precisam ser menores que o valor do serviço.")
    onde = "" if n.pais_prestacao else n.municipio_prestacao or empresa.municipio_ibge
    _recusar(not (tabelas.pais(n.pais_prestacao) if n.pais_prestacao else tabelas.cidade(onde)),
             "Escolha na lista onde o serviço foi prestado.")
    _recusar(fora and not (tabelas.pais(e.pais) and all(v.strip() for v in (e.cep, e.cidade, e.estado, e.logradouro, e.numero, e.bairro))),
             "O endereço de quem recebe está incompleto. No exterior o governo exige todos os campos, menos o complemento.")
    _recusar(bool(e) and not fora and (not re.fullmatch(r"\d{8}", e.cep) or not tabelas.cidade(e.municipio_ibge)
                          or not (e.logradouro.strip() and e.numero.strip() and e.bairro.strip())),
             "O endereço de quem recebe está incompleto. Preencha CEP, rua, número, bairro e cidade, ou deixe tudo em branco.")
    try:
        servico, = cadastro.conferir_servicos([{"codigo": n.servico, "nbs": n.nbs}])
    except ValueError as erro:
        raise HTTPException(422, str(erro))
    x = n.exterior if fora or n.pais_prestacao else None
    if x:
        _recusar(x.moeda not in dict(tabelas.MOEDAS), "Escolha a moeda na lista.")
        resultado = "" if not x.exportacao or n.pais_prestacao else x.pais_resultado
        _recusar(bool(resultado) and not tabelas.pais(resultado), "Escolha na lista o país onde ficou o resultado do serviço.")
        x = x.model_copy(update={"pais_resultado": resultado, "duimp": x.duimp.strip().upper(), "due": x.due.strip().upper()})
    aliquota = empresa.aliquota_simples or configuracao.percentual(n.aliquota_simples, "Alíquota do Simples")
    _recusar(empresa.regime == "simples_nacional" and not aliquota,
             "Preencha a alíquota efetiva do Simples desta empresa.")
    antigo = next((s for s in empresa.servicos if s.codigo == servico.codigo), None)
    if antigo:
        servico = antigo.model_copy(update={"nbs": antigo.nbs if n.nbs is None else servico.nbs})
    oficial = cadastro.SERVICOS.get(servico.codigo)
    p = Pedido(
        prestador=empresa.model_copy(update={"aliquota_simples": aliquota}), tomador_documento=doc,
        tomador_sem_nif=n.tomador_sem_nif if fora and not doc else "", tomador_nome=n.tomador_nome.strip(),
        tomador_email=n.tomador_email.strip() or None, tomador_telefone=fone or None,
        tomador_im=None if fora else n.tomador_im.strip() or None,
        tomador_endereco=e and e.model_copy(update={"municipio_ibge": ""} if fora else {"cidade": tabelas.cidade(e.municipio_ibge), "estado": ""}),
        origem="painel", telefone_whatsapp=n.telefone if n.avisar else None,
        servico=Servico(codigo_trib_nacional=servico.codigo, nome=servico.nome, nbs=servico.nbs,
                        descricao=n.descricao.strip(), aliquota_iss=oficial.aliquota_iss if oficial else Decimal(0)),
        municipio_prestacao=onde or None, cidade_prestacao=tabelas.cidade(onde), pais_prestacao=n.pais_prestacao, exterior=x, valor=n.valor,
        desconto_incondicionado=n.desconto_incondicionado or None, desconto_condicionado=n.desconto_condicionado or None,
        retencoes=n.retencoes, info_complementar=n.info_complementar.strip(), documento_tecnico=n.documento_tecnico.strip(),
        documento_referencia=n.documento_referencia.strip(), pedido_compra=n.pedido_compra.strip(), competencia=n.competencia)
    falta = dps.conferir_campos(p)
    _recusar(bool(falta), falta or "")
    p.prestador = cadastro.completar_cliente(n.telefone, empresa.cnpj, servico, aliquota)
    return p


@app.post("/notas", response_model=Pedido)
def criar_nota(n: NotaDoPainel):
    """O pedido entra pendente, igual ao que chega pelo WhatsApp: só sai depois de aprovado."""
    return fila.novo(_montar(n))


@app.post("/pedidos/{id}/editar", response_model=Pedido)
def editar(id: int, n: NotaDoPainel):
    """Corrige um pedido que ainda não virou nota. O número da DPS continua o mesmo, para não duplicar."""
    p = _pegar(id)
    novo = _montar(n)
    with fila.TRAVA:
        _exigir_aguardando(p, ou_erro=True)
        if p.sem_resposta:
            raise HTTPException(409, "Essa nota pode já ter saído. Clique antes em Tentar de novo, para o sistema conferir.")
        avisado = p.telefone_whatsapp
        for campo in set(Pedido.model_fields) - {"id", "origem", "criado_em", "numero_dps", "serie_dps", "ambiente"}:
            setattr(p, campo, getattr(novo, campo))  # o status volta a pendente
        if avisado and set(cadastro.variantes_telefone(avisado)) & set(cadastro.variantes_telefone(p.telefone_whatsapp or "")):
            p.telefone_whatsapp = avisado  # do jeito que o WhatsApp mandou, com ou sem o nono dígito
        fila.salvar(p)
    return p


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
        if p.retencoes.iss is None and (a.iss_nao_retido or not cadastro.escritorio()):
            p.retencoes.iss = False
        atual = p.model_copy(update={"prestador": _cadastro_atual(p)})
        if cadastro.escritorio() and (falta := dps.conferir(atual)):
            raise HTTPException(409, falta)
        ambiente = "simulado" if cfg.simulado else cfg.ambiente
        if not p.numero_dps or p.ambiente != ambiente:  # a nova tentativa repete o número: não duplica a nota
            p.numero_dps, p.serie_dps, p.ambiente = fila.proximo_numero_dps(), configuracao.serie(), ambiente
        p.aprovado_por, p.status, p.motivo, p.sem_resposta = a.funcionario, Status.emitindo, None, False
        p.teste = cfg.simulado or cfg.ambiente != "producao"
        p.prestador = atual.prestador
        fila.salvar(p)
    try:
        r = emissores.escolher(p, cfg).emitir(p)
        if not r["chave"]:
            raise RuntimeError("A NFS-e Nacional respondeu sem a chave da nota. Clique em Tentar de novo.")
        p.chave_acesso, p.xml_nfse, p.status = r["chave"], r["xml"], Status.emitida
    except Exception as e:  # registra e devolve para o escritório tratar
        p.status, p.motivo, p.sem_resposta = Status.erro, str(e), isinstance(e, emissores.SemResposta)
    fila.salvar(p)  # antes do PDF: a nota já existe no governo e não pode se perder
    _montar_pdf(p)
    return _avisar(p)


def _montar_pdf(p: Pedido) -> None:
    """PDF oficial a partir do XML que o governo devolveu. Se falhar, a nota vale do mesmo jeito e o painel avisa."""
    cancelada = p.status == Status.cancelada
    if not (cancelada or p.status == Status.emitida) or p.tem_pdf or not p.xml_nfse or p.ambiente == "simulado":
        return
    try:
        arquivos.guardar_pdf(p.id, danfse.gerar(p.xml_nfse, cancelada))
        p.tem_pdf = True
        fila.salvar(p)
    except Exception:
        log.exception("O PDF do pedido %s não foi montado", p.id)


CHAVE = re.compile(r"\d{9}[0-9A-Z]{14}\d{22}[0-9A-Z]{4}\d")  # TSChaveNFSe do leiaute 1.02: tem letras no meio e no fim


@app.post("/pedidos/{id}/registrar", response_model=Pedido)
def registrar(id: int, e: EmissaoManual):
    """A equipe já emitiu a nota no portal: guarda a chave e avisa o cliente."""
    p = _pegar(id)
    chave = re.sub(r"\s", "", e.chave).upper()
    if chave and not CHAVE.fullmatch(chave):
        raise HTTPException(422, "A chave de acesso tem 50 letras e números. Confira ou deixe em branco.")
    with fila.TRAVA:
        _exigir_aguardando(p, ou_erro=True)
        if e.pdf_b64:
            _guardar_pdf(p, e.pdf_b64)
        p.aprovado_por, p.chave_acesso, p.status = e.funcionario, chave or None, Status.emitida
        p.teste, p.motivo, p.xml_nfse, p.ambiente = False, None, None, None
        fila.salvar(p)
    return _avisar(p)


@app.post("/pedidos/{id}/cancelar", response_model=Pedido)
def cancelar(id: int, c: PedidoCancelamento):
    """Cancela a nota no governo. Só vira cancelada aqui depois que ele confirma."""
    p = _pegar(id)
    justificativa = dps.texto(c.justificativa, 255)
    _recusar(len(justificativa) < 15, "Explique o motivo com pelo menos 15 letras. É uma exigência do governo.")
    _recusar(c.confirmacao.strip().upper() != "CANCELAR", "Para confirmar, escreva CANCELAR.")
    with fila.TRAVA:  # dois cliques seguidos não mandam dois pedidos
        if p.status != Status.emitida:
            raise HTTPException(409, "Só dá para cancelar uma nota emitida.")
        if id in CANCELANDO:
            raise HTTPException(409, "O cancelamento desta nota já está a caminho do governo. Espere um instante.")
        if not p.chave_acesso and not c.no_portal:
            raise HTTPException(409, "Esta nota está sem a chave de acesso. Cancele no portal e marque que já foi cancelada lá.")
        CANCELANDO.add(id)
    try:
        evento = None
        if not c.no_portal:
            p.motivo = cancelamento.DUVIDA  # se o programa parar no meio, é isto que a equipe vai ler
            fila.salvar(p)
            evento = cancelamento.cancelar(p, c.codigo, justificativa)
        p.cancelamento = Cancelamento(codigo=c.codigo, justificativa=justificativa, por=c.funcionario, no_portal=c.no_portal,
                                      xml=evento)
        p.status, p.motivo, p.aviso_falhou = Status.cancelada, None, False
        p.tem_pdf = p.tem_pdf and not p.xml_nfse  # o PDF de antes não diz que foi cancelada: monta outro
        fila.salvar(p)
    except Exception as e:
        log.exception("O pedido %s não foi cancelado", id)
        p.motivo = cancelamento.explicar(e)
        fila.salvar(p)
        raise HTTPException(502, p.motivo)
    finally:
        CANCELANDO.discard(id)
    _montar_pdf(p)
    return _avisar(p) if c.avisar else p


def _guardar_pdf(p: Pedido, b64: str) -> None:
    try:
        arquivos.guardar_pdf(p.id, configuracao.abrir_b64(b64))
    except ValueError as e:
        raise HTTPException(422, str(e))
    p.tem_pdf = True


@app.post("/pedidos/{id}/pdf", response_model=Pedido)
def enviar_pdf(id: int, a: Arquivo):
    """Manda ao cliente, pelo WhatsApp, o PDF de uma nota já emitida: o guardado ou um que a equipe escolheu."""
    p = _pegar(id)
    if p.status != Status.emitida or p.teste:
        raise HTTPException(409, "Só dá para enviar o PDF de uma nota emitida de verdade.")
    if a.pdf_b64:
        _guardar_pdf(p, a.pdf_b64)
        fila.salvar(p)
    elif not p.tem_pdf:
        raise HTTPException(422, "Escolha o arquivo PDF da nota.")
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


for _p in list(fila.PEDIDOS.values()):  # notas que saíram antes de o programa montar o PDF
    _montar_pdf(_p)
