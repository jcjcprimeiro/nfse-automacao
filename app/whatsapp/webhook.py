"""Webhook do WhatsApp (Cloud API da Meta).

Duas formas de atender (WHATSAPP_MODO):
- formulario (opção A): cliente escreve "emitir nota" -> recebe o botão do formulário (Flow).
- conversa (opção B): o robô pergunta os dados na conversa (app/whatsapp/conversa.py).

1. Cliente escreve "emitir nota" -> recebe o botão do formulário (Flow).
2. Cliente envia o formulário -> chega uma mensagem "nfm_reply" com as respostas
   -> vira um Pedido na fila de aprovação.
3. Depois da emissão, app.main chama avisar_emissao() e a nota volta pela conversa.
"""
import hashlib
import hmac
import json
import logging
import os
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, HTTPException, Query, Request, Response

from comum import fmt_telefone

from .. import arquivos, cadastro, fila
from ..modelos import Pedido
from . import conversa
from .canais import Canal, criar_canal

log = logging.getLogger("nfse")
router = APIRouter(prefix="/whatsapp")
_canal: Canal | None = None
GATILHO = re.compile(r"\b(emitir|emiss[aã]o|nota|nf-?e?|nfs-?e)\b", re.I)


def canal() -> Canal:
    global _canal
    if _canal is None:
        _canal = criar_canal()
    return _canal


def usar_canal(c: Canal | None) -> None:  # testes, ou None para ler de novo as chaves mudadas no painel
    global _canal
    _canal = c


@router.get("/webhook")
def verificar(mode: str = Query(alias="hub.mode"), token: str = Query(alias="hub.verify_token"),
              challenge: str = Query(alias="hub.challenge")):
    if mode == "subscribe" and token == os.getenv("WHATSAPP_VERIFY_TOKEN"):
        return Response(challenge, media_type="text/plain")
    raise HTTPException(403)


def _assinatura_ok(corpo: bytes, cabecalho: str | None, token_n8n: str | None = None) -> bool:
    n8n = os.getenv("N8N_TOKEN")
    if n8n and token_n8n:  # mensagem repassada pelo n8n, que já validou a Meta
        return hmac.compare_digest(n8n, token_n8n)
    segredo = os.getenv("WHATSAPP_APP_SECRET")
    if not segredo:  # só em desenvolvimento
        return os.getenv("MODO_SIMULADO", "sim") == "sim"
    esperado = "sha256=" + hmac.new(segredo.encode(), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, cabecalho or "")


@router.post("/webhook")
async def receber(req: Request):
    corpo = await req.body()
    if not _assinatura_ok(corpo, req.headers.get("X-Hub-Signature-256"), req.headers.get("X-N8N-Token")):
        raise HTTPException(401)
    for msg in extrair_mensagens(json.loads(corpo)):
        tratar_mensagem(msg)
    return {"ok": True}


@router.post("/zapi")
async def receber_zapi(req: Request, token: str = Query("")):
    """Webhook "Ao receber" da Z-API (número conectado por QR code).
    Na Z-API, cadastre a URL: https://SEU-TUNEL/whatsapp/zapi?token=ZAPI_WEBHOOK_TOKEN"""
    esperado = os.getenv("ZAPI_WEBHOOK_TOKEN", "")
    if not esperado or not hmac.compare_digest(esperado, token):
        raise HTTPException(401)
    msg = mensagem_zapi(await req.json())
    if msg:
        tratar_mensagem(msg)
    return {"ok": True}


def mensagem_zapi(d: dict) -> dict | None:
    """Converte o aviso da Z-API para o formato interno (o mesmo da Meta).
    Ignora mensagens enviadas pelo próprio número, grupos, canais, status e o que não for texto."""
    if d.get("type") != "ReceivedCallback" or d.get("fromMe") or d.get("isGroup") \
            or d.get("isNewsletter") or d.get("broadcast") or d.get("isStatusReply"):
        return None
    texto = (d.get("text") or {}).get("message")
    tel = "".join(c for c in str(d.get("phone", "")) if c.isdigit())
    if not texto or not tel:
        return None
    return {"from": tel, "type": "text", "text": {"body": texto}}


def extrair_mensagens(dados) -> list[dict]:
    """Aceita o evento completo da Meta, o objeto "value" (como o gatilho do n8n entrega)
    ou uma mensagem solta. Ignora avisos de entrega/leitura, que não têm "messages"."""
    if isinstance(dados, list):
        return [m for d in dados for m in extrair_mensagens(d)]
    if "entry" in dados:
        return [m for e in dados["entry"] for ch in e.get("changes", []) for m in ch.get("value", {}).get("messages", [])]
    if "messages" in dados:
        return list(dados["messages"])
    if "from" in dados and "type" in dados:
        return [dados]
    return []


def silencioso() -> bool:
    """No número de verdade do escritório (Z-API por QR code), o robô não pode responder
    a todo mundo: só fala com cliente cadastrado que pediu nota ou que já está num pedido."""
    padrao = "sim" if os.getenv("WHATSAPP_CANAL") == "zapi" else "nao"
    return os.getenv("WHATSAPP_SILENCIOSO", padrao) == "sim"


def tratar_mensagem(msg: dict) -> None:
    tel = msg["from"]
    empresas = cadastro.empresas_do_telefone(tel)
    texto = msg.get("text", {}).get("body", "") if msg.get("type") == "text" else ""
    conversa.limpar_vencidas()
    if silencioso():
        if not empresas:
            log.warning("Mensagem ignorada: o número com final %s não está em clientes.json", tel[-4:])
            return  # contato que não é cliente: a equipe atende normalmente pelo celular
        if msg.get("type") == "text" and tel not in conversa.SESSOES and not GATILHO.search(texto):
            return  # conversa comum de cliente: não é pedido de nota
    if not empresas:
        canal().enviar_texto(tel, "Não encontrei seu cadastro. Vou passar para alguém da equipe falar com você.")
        return  # TODO: encaminhar para atendimento humano
    modo = os.getenv("WHATSAPP_MODO", "formulario")  # formulario (opção A) | conversa (opção B)
    if msg.get("type") == "text" and (modo == "conversa" or not canal().suporta_flow):
        antes = max(fila.PEDIDOS, default=0)
        for resposta in conversa.responder(tel, msg["text"]["body"], empresas):
            canal().enviar_texto(tel, resposta)
        for p in [p for i, p in fila.PEDIDOS.items() if i > antes and p.telefone_whatsapp == tel]:
            avisar_equipe(p)
    elif msg.get("type") == "text":
        if GATILHO.search(msg["text"]["body"]):
            canal().enviar_formulario(
                tel,
                [{"id": e.cnpj, "title": e.razao_social[:30]} for e in empresas],
                [{"id": k, "title": f"{k} {s.descricao}"[:30]} for k, s in cadastro.SERVICOS.items()],
            )
        else:
            canal().enviar_texto(tel, "Para pedir uma nota fiscal, escreva: emitir nota.")
    elif msg.get("type") == "interactive" and msg["interactive"].get("type") == "nfm_reply":
        respostas = json.loads(msg["interactive"]["nfm_reply"]["response_json"])
        pedido_do_formulario(tel, respostas, empresas)


def _valor(txt: str) -> Decimal:
    try:
        return Decimal(txt.replace(".", "").replace(",", ".").strip())
    except InvalidOperation:
        raise ValueError(f"Valor inválido: {txt}")


def pedido_do_formulario(tel: str, r: dict, empresas) -> Pedido | None:
    prest = next((e for e in empresas if e.cnpj == r.get("empresa")), None)
    serv = cadastro.SERVICOS.get(r.get("servico", ""))
    try:
        valor = _valor(r.get("valor", ""))
    except ValueError:
        valor = None
    if not prest or not serv or not valor or valor <= 0:
        canal().enviar_texto(tel, "Algum dado do pedido veio incompleto. Escreva emitir nota para tentar de novo.")
        return None
    serv = serv.model_copy(update={"descricao": r.get("descricao") or serv.descricao})
    p = fila.novo(Pedido(
        prestador=prest, tomador_documento=r["tomador_documento"], tomador_nome=r["tomador_nome"],
        servico=serv, valor=valor, competencia=date.today(), origem="whatsapp", telefone_whatsapp=tel,
    ))
    canal().enviar_texto(tel, f"Recebemos seu pedido nº {p.id} de R$ {valor:.2f} para {p.tomador_nome}. "
                              "A equipe vai conferir e a nota chega aqui mesmo.")
    return p


def avisar_equipe(p: Pedido) -> None:
    """Pedido novo: manda um WhatsApp para quem emite (AVISO_EQUIPE), se houver."""
    tel = os.getenv("AVISO_EQUIPE", "")
    if not tel:
        return
    try:
        canal().enviar_texto(tel, f"Novo pedido de nota nº {p.id}, do WhatsApp {fmt_telefone(p.telefone_whatsapp or '')}: "
                                  f"{p.prestador.razao_social} para {p.tomador_nome}. Está no painel, em Notas fiscais.")
    except Exception:  # o pedido já está no painel: a falha do aviso não pode atrapalhar o cliente
        log.exception("Aviso à equipe sobre o pedido %s não foi entregue", p.id)


CONSULTA = "https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave="


def avisar_emissao(p: Pedido) -> None:
    tel = p.telefone_whatsapp
    if not tel or (p.origem != "whatsapp" and p.status.value not in ("emitida", "cancelada")):
        return
    if p.status.value == "emitida":
        pdf = arquivos.ler_pdf(p.id) if p.tem_pdf else None
        if p.teste:
            if p.origem != "whatsapp":
                return  # teste feito pela equipe: o cliente não pediu nada e não deve receber mensagem
            canal().enviar_texto(tel, f"TESTE, sem valor fiscal: o pedido nº {p.id} passou por todo o fluxo. "
                                      "Nenhuma nota de verdade foi emitida.")
            if pdf:
                canal().enviar_documento(tel, f"TESTE-{p.id}.pdf", pdf, "application/pdf")
            elif p.xml_nfse:
                canal().enviar_documento(tel, f"TESTE-{p.id}.xml", p.xml_nfse.encode(), "text/xml")
            return
        chave = f"\nChave: {p.chave_acesso}\nPara consultar e baixar: {CONSULTA}{p.chave_acesso}" if p.chave_acesso else ""
        falta = "" if pdf else "\nA equipe já envia o PDF por aqui."
        canal().enviar_texto(tel, f"Sua nota fiscal foi emitida (pedido nº {p.id}).\n{p.prestador.razao_social} para "
                                  f"{p.tomador_nome}.{chave}{falta}")
        if pdf:
            canal().enviar_documento(tel, f"NFS-e-{p.id}.pdf", pdf, "application/pdf")
        if p.xml_nfse and p.prestador.enviar_xml:
            canal().enviar_documento(tel, f"NFS-e-{p.id}.xml", p.xml_nfse.encode(), "text/xml")
    elif p.status.value == "cancelada":
        if p.teste and p.origem != "whatsapp":
            return
        canal().enviar_texto(tel, f"{'TESTE, sem valor fiscal: a' if p.teste else 'A'} nota fiscal do pedido nº {p.id} foi "
                                  f"cancelada e não vale mais.\n{p.prestador.razao_social} para {p.tomador_nome}, "
                                  f"{conversa._reais(p.valor)}.")
        if p.tem_pdf and p.xml_nfse and (pdf := arquivos.ler_pdf(p.id)):  # o que a equipe subiu não tem a marca CANCELADA
            canal().enviar_documento(tel, f"{'TESTE' if p.teste else 'NFS-e'}-{p.id}-CANCELADA.pdf", pdf, "application/pdf")
    elif p.status.value == "devolvida":
        canal().enviar_texto(tel, f"Não foi possível emitir a nota do pedido nº {p.id}: {p.motivo}. "
                                  "A equipe vai entrar em contato.")
