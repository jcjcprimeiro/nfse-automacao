"""Tudo que o escritório configura e cadastra pelo painel: senha, WhatsApp, equipe, clientes e
certificados. As chaves e senhas entram por aqui e nunca saem: as respostas dizem só se estão cadastradas."""
import base64
import binascii
import os
import re
import secrets
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from comum import cnpj_valido, conferir_chaves, consultar_cep, consultar_cnpj, gravar_env, telefone

from . import acesso, cadastro, fila, tabelas
from .certificados import CofreCertificados, ErroCertificado
from .modelos import Status
from .whatsapp import conversa, webhook

ENV = Path(os.getenv("ENV_ARQUIVO") or Path(__file__).resolve().parent.parent / ".env")
router = APIRouter()
local = [Depends(acesso.so_neste_computador)]


def equipe() -> list[str]:
    """Quem aprova as notas. Com PAINEL_EQUIPE ou PAINEL_MODO=escritorio, o painel mostra só o que o escritório usa."""
    nomes = [n.strip() for n in os.getenv("PAINEL_EQUIPE", "").split(",") if n.strip()]
    return nomes or (["Equipe"] if os.getenv("PAINEL_MODO") == "escritorio" else [])


def modo_emissao() -> str:
    """manual = a equipe emite no portal; teste = A1 no ambiente de testes; producao = A1 com valor fiscal."""
    if os.getenv("EMISSAO_MODO", "automatica") == "manual":
        return "manual"
    if os.getenv("MODO_SIMULADO", "sim") == "sim":
        return "simulado"
    return "producao" if os.getenv("NFSE_AMBIENTE") == "producao" else "teste"


def _mudar(**valores: str | None) -> None:
    gravar_env(ENV, **valores)
    for k, v in valores.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def serie() -> str:
    """Cada instalação usa a sua série de DPS: trocar de computador não repete número de nota já emitida."""
    if not os.getenv("SERIE_DPS"):
        _mudar(SERIE_DPS=str(secrets.randbelow(39000) + 10000))  # até 49999 é a faixa de sistema próprio
    return os.environ["SERIE_DPS"]


def testadas() -> int:
    """Notas que a NFS-e Nacional aceitou no ambiente de testes, com certificado de verdade."""
    return sum(p.ambiente == "producao_restrita" and p.status in (Status.emitida, Status.cancelada) for p in fila.PEDIDOS.values())


@router.get("/configuracao")
def ver():
    canal = os.getenv("ZAPI_INSTANCIA", "")
    tem_chaves = all(os.getenv(k) for k in ("ZAPI_INSTANCIA", "ZAPI_TOKEN", "ZAPI_SECRET_KEY"))
    return {
        "tem_senha": bool(os.getenv("PAINEL_SENHA")),
        "whatsapp": {"configurado": tem_chaves, "canal_final": canal[-4:] if tem_chaves else ""},
        "equipe": [n for n in os.getenv("PAINEL_EQUIPE", "").split(",") if n.strip()],
        "aviso": os.getenv("AVISO_EQUIPE", ""),
        "emissao": modo_emissao(),
        "notas_testadas": testadas(),
    }


class Senha(BaseModel):
    nova: str


@router.post("/configuracao/senha", dependencies=local)
def senha(d: Senha):
    if len(d.nova) < 8 or re.search(r"[\r\n]", d.nova):
        raise HTTPException(422, "A senha precisa ter pelo menos 8 caracteres.")
    _mudar(PAINEL_SENHA=d.nova)
    return ver()


class WhatsApp(BaseModel):
    canal: str
    token: str
    secreta: str


@router.post("/configuracao/whatsapp", dependencies=local)
def whatsapp(d: WhatsApp):
    if not os.getenv("PAINEL_SENHA"):
        raise HTTPException(409, "Crie a senha do painel antes de conectar o WhatsApp.")
    canal, token, secreta = d.canal.strip(), d.token.strip(), d.secreta.strip()
    if not all(re.fullmatch(r"[A-Za-z0-9._~+/=:-]{8,}", x) for x in (canal, token, secreta)):
        raise HTTPException(422, "Alguma chave ficou incompleta. Copie de novo as três na Z-API.")
    if erro := conferir_chaves({"ZAPI_INSTANCIA": canal, "ZAPI_SECRET_KEY": secreta,
                                "ZAPI_URL_API": os.getenv("ZAPI_URL_API")}):
        raise HTTPException(422, f"Não deu certo: {erro}.")
    if canal != os.getenv("ZAPI_INSTANCIA"):
        _mudar(ZAPI_WEBHOOK_ID=None)  # o endereço cadastrado era do canal antigo
    _mudar(WHATSAPP_CANAL="zapi", WHATSAPP_MODO="conversa", ZAPI_INSTANCIA=canal, ZAPI_TOKEN=token, ZAPI_SECRET_KEY=secreta,
           ZAPI_WEBHOOK_TOKEN=os.getenv("ZAPI_WEBHOOK_TOKEN") or secrets.token_urlsafe(24))
    webhook.usar_canal(None)
    return ver()


class Equipe(BaseModel):
    nomes: list[str]
    aviso: str = ""


@router.post("/configuracao/equipe", dependencies=local)
def salvar_equipe(d: Equipe):
    nomes = [n.replace(",", " ").strip() for n in d.nomes if n.strip()]
    if not nomes:
        raise HTTPException(422, "Escreva pelo menos um nome.")
    aviso = telefone(d.aviso) if d.aviso.strip() else ""
    if aviso is None:
        raise HTTPException(422, "Celular inválido. Digite com DDD, por exemplo 11 98888-7777.")
    if aviso and cadastro.empresas_do_telefone(aviso):
        raise HTTPException(422, "Esse celular é de um cliente cadastrado. Use outro para os avisos.")
    _mudar(PAINEL_EQUIPE=", ".join(nomes), AVISO_EQUIPE=aviso)
    return ver()


class Emissao(BaseModel):
    modo: str
    confirmacao: str = ""


@router.post("/configuracao/emissao", dependencies=local)
def emissao(d: Emissao):
    if d.modo == "manual":
        _mudar(EMISSAO_MODO="manual")
    elif d.modo == "teste":
        _mudar(EMISSAO_MODO="automatica", MODO_SIMULADO="nao", NFSE_AMBIENTE="producao_restrita", PERMITIR_PRODUCAO="nao")
    elif d.modo == "producao":
        if not testadas():
            raise HTTPException(409, "Antes, emita pelo menos uma nota no ambiente de testes com um certificado de verdade.")
        if d.confirmacao.strip().upper() != "VALENDO":
            raise HTTPException(422, "Para confirmar, escreva VALENDO.")
        _mudar(EMISSAO_MODO="automatica", MODO_SIMULADO="nao", NFSE_AMBIENTE="producao", PERMITIR_PRODUCAO="sim")
    else:
        raise HTTPException(422, "Modo desconhecido.")
    return ver()


# ---------- clientes ----------

class Cliente(BaseModel):
    telefone: str
    cnpj: str
    razao_social: str
    municipio_ibge: str
    regime: str = "simples_nacional"
    aliquota_simples: str = ""
    inscricao_municipal: str = ""
    servicos: list[dict] = []  # [{"codigo", "nome", "nbs"}]; o primeiro já vem escolhido na nota
    enviar_xml: bool = False
    antes: dict | None = None  # {"telefone", "cnpj"} do cadastro que está sendo editado


def percentual(txt: str, nome: str) -> Decimal | None:
    t = txt.replace("%", "").replace(",", ".").strip()
    if not t:
        return None
    if not re.fullmatch(r"\d{1,2}(\.\d{1,2})?", t) or not Decimal(t):
        raise HTTPException(422, f"{nome} inválida. Escreva, por exemplo, 6,00.")
    return Decimal(t)


class Quem(BaseModel):
    telefone: str
    cnpj: str


@router.get("/clientes")
def clientes():
    certs = {c["cnpj"]: c for c in CofreCertificados.do_ambiente().listar()}
    return [{**c, "certificado": certs.get(c["cnpj"])} for c in cadastro.listar_clientes()]


@router.get("/cnpj/{cnpj}")
def cnpj(cnpj: str):
    n = cnpj_valido(cnpj)
    if not n:
        raise HTTPException(422, "CNPJ inválido. Confira os 14 números.")
    achado = consultar_cnpj(n)
    if not achado:
        raise HTTPException(404, "Não achei esse CNPJ na consulta. Preencha os dados abaixo.")
    return {**achado, "servicos_sugeridos": tabelas.sugerir(achado["atividades"])}


@router.get("/cep/{cep}")
def cep(cep: str):
    n = re.sub(r"\D", "", cep)
    achado = consultar_cep(n) if len(n) == 8 else None
    if not achado:
        raise HTTPException(404, "Não achei esse CEP. Preencha o endereço.")
    ibge = achado["municipio_ibge"] or tabelas.ibge(achado["municipio"], achado["uf"])
    return {**achado, "municipio_ibge": ibge, "cidade": tabelas.cidade(ibge) or f"{achado['municipio']}/{achado['uf']}"}


@router.get("/tabelas")
def tabelas_oficiais():
    """Listas para as buscas do painel: serviços nacionais (com NBS), municípios, países e moedas."""
    return {"servicos": tabelas.servicos(), "municipios": tabelas.municipios(), "paises": tabelas.paises(), "moedas": tabelas.MOEDAS}


@router.post("/clientes")
def salvar_cliente(d: Cliente):
    if d.regime not in ("mei", "simples_nacional", "presumido", "real"):
        raise HTTPException(422, "Regime desconhecido.")
    aliq = percentual(d.aliquota_simples, "Alíquota do Simples") if d.regime == "simples_nacional" else None
    try:
        c = cadastro.salvar_cliente({**d.model_dump(exclude={"antes"}), "aliquota_simples": aliq,
                                     "inscricao_municipal": d.inscricao_municipal.strip() or None,
                                     "cidade": tabelas.cidade(d.municipio_ibge)}, d.antes)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if d.antes:
        _encerrar_conversa(d.antes.get("telefone", ""))
    return c


@router.post("/clientes/remover")
def remover_cliente(d: Quem):
    cadastro.remover_cliente(d.telefone, d.cnpj)
    _encerrar_conversa(d.telefone)
    return {"ok": True}


def _encerrar_conversa(tel: str) -> None:
    for t in cadastro.variantes_telefone(tel):
        conversa.SESSOES.pop(t, None)


# ---------- certificados ----------

def abrir_b64(texto: str) -> bytes:
    try:
        return base64.b64decode(texto.rsplit(",", 1)[-1], validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "O arquivo não chegou inteiro. Tente de novo.")


class Certificado(BaseModel):
    arquivo_b64: str
    senha: str
    cnpj: str = ""  # empresa a que ele deve pertencer; vazio = qualquer uma


@router.post("/certificados", dependencies=local)
def guardar_certificado(d: Certificado):
    cofre, conteudo = CofreCertificados.do_ambiente(), abrir_b64(d.arquivo_b64)
    try:
        lido = cofre.ler(conteudo, d.senha)
        if d.cnpj and re.sub(r"\D", "", d.cnpj) != lido["cnpj"]:
            raise ErroCertificado(f"Esse certificado é de {lido['titular']}, CNPJ {lido['cnpj']}, e não desta empresa.")
        cofre.guardar(conteudo, d.senha)
    except (ErroCertificado, OSError) as e:
        raise HTTPException(422, str(e))
    return lido


class SoCnpj(BaseModel):
    cnpj: str


@router.post("/certificados/remover", dependencies=local)
def remover_certificado(d: SoCnpj):
    CofreCertificados.do_ambiente().remover(d.cnpj)
    return {"ok": True}
