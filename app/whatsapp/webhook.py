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
import os
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, HTTPException, Query, Request, Response

from .. import cadastro, fila
from ..modelos import Pedido
from . import conversa
from .canais import Canal, criar_canal

router = APIRouter(prefix="/whatsapp")
_canal: Canal | None = None
GATILHO = re.compile(r"\b(emitir|emiss[aã]o|nota|nf-?e?|nfs-?e)\b", re.I)


def canal() -> Canal:
    global _canal
    if _canal is None:
        _canal = criar_canal()
    return _canal


def usar_canal(c: Canal) -> None:  # para testes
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


def tratar_mensagem(msg: dict) -> None:
    tel = msg["from"]
    empresas = cadastro.empresas_do_telefone(tel)
    if not empresas:
        canal().enviar_texto(tel, "Não encontrei seu cadastro. Vou passar para alguém da equipe falar com você.")
        return  # TODO: encaminhar para atendimento humano
    modo = os.getenv("WHATSAPP_MODO", "formulario")  # formulario (opção A) | conversa (opção B)
    if msg.get("type") == "text" and (modo == "conversa" or not canal().suporta_flow):
        for resposta in conversa.responder(tel, msg["text"]["body"], empresas):
            canal().enviar_texto(tel, resposta)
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


def avisar_emissao(p: Pedido) -> None:
    if p.origem != "whatsapp" or not p.telefone_whatsapp:
        return
    tel = p.telefone_whatsapp
    if p.status.value == "emitida":
        canal().enviar_texto(tel, f"Sua nota do pedido nº {p.id} foi emitida. Chave: {p.chave_acesso}")
        if p.xml_nfse:
            canal().enviar_documento(tel, f"NFS-e-{p.id}.xml", p.xml_nfse.encode(), "text/xml")
        # TODO: enviar também o PDF do DANFSe quando a geração estiver pronta
    elif p.status.value in ("devolvida", "erro"):
        canal().enviar_texto(tel, f"Não foi possível emitir a nota do pedido nº {p.id}: {p.motivo}. "
                                  "A equipe vai entrar em contato.")
