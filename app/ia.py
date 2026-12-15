"""Leitura do pedido com o Claude (opcional).

O cliente escreve do jeito dele ("faz uma nota de 1500 pro mercado Bom Preço, a consultoria
de dezembro") e o Claude devolve só os campos que o robô precisa. Se não houver chave
configurada, ou se a chamada falhar, o robô continua com as regras simples (regex).

O Claude NÃO emite nada e NÃO decide nada: só lê a mensagem. O pedido continua passando
pela confirmação do cliente e pela aprovação do escritório.

Configuração (.env):
  ANTHROPIC_API_KEY   chave da API (console.anthropic.com). Sem ela, a IA fica desligada.
  CLAUDE_MODELO       padrão claude-opus-5-5; claude-haiku-5-5 custa bem menos.
"""
import json
import logging
import os
from decimal import Decimal

log = logging.getLogger(__name__)

SISTEMA = """Você lê pedidos de emissão de nota fiscal de serviço (NFS-e) enviados por WhatsApp
aos clientes de um escritório de contabilidade. Extraia apenas o que estiver escrito na mensagem.
Nunca invente CNPJ, CPF, valor ou nome: se não estiver claro, devolva null.
- tomador_documento: CNPJ ou CPF de quem recebe a nota, só dígitos.
- tomador_nome: nome ou razão social de quem recebe a nota, se citado.
- valor: valor em reais como número decimal com ponto (ex.: "1500.00"). "1,5 mil" = "1500.00".
- servico: o código da lista abaixo que corresponde ao serviço, ou null se não der para saber.
- descricao: texto curto para a descrição da nota, se o cliente indicou (ex.: "Consultoria de dezembro").
- quer_emitir: true se a pessoa está pedindo uma nota; false se for outro assunto."""

ESQUEMA = {
    "type": "object",
    "properties": {
        "quer_emitir": {"type": "boolean"},
        "tomador_documento": {"type": ["string", "null"]},
        "tomador_nome": {"type": ["string", "null"]},
        "valor": {"type": ["string", "null"]},
        "servico": {"type": ["string", "null"]},
        "descricao": {"type": ["string", "null"]},
    },
    "required": ["quer_emitir", "tomador_documento", "tomador_nome", "valor", "servico", "descricao"],
    "additionalProperties": False,
}

_cliente = None


def ativa() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY"))


def _client():
    global _cliente
    if _cliente is None:
        import anthropic  # só carrega se a IA estiver ligada
        _cliente = anthropic.Anthropic(timeout=20.0)
    return _cliente


def _chamar(texto: str, servicos: dict[str, str]) -> str:
    """Chama a API e devolve o JSON em texto. Isolado para os testes trocarem."""
    lista = "\n".join(f"{cod}: {desc}" for cod, desc in servicos.items())
    r = _client().beta.messages.create(
        model=os.getenv("CLAUDE_MODELO", "claude-opus-5-5"),
        max_tokens=1024,
        system=[{"type": "text", "text": SISTEMA + "\n\nServiços da empresa:\n" + lista,
                 "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": texto}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": ESQUEMA}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if r.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"resposta incompleta: {r.stop_reason}")
    return next(b.text for b in r.content if b.type == "text")


def extrair(texto: str, servicos: dict[str, str]) -> dict | None:
    """Devolve os campos entendidos, ou None se a IA estiver desligada ou falhar."""
    if not ativa():
        return None
    try:
        bruto = json.loads(_chamar(texto, servicos))
    except Exception as e:  # rede, chave inválida, limite, resposta estranha: cai para as regras
        log.warning("IA indisponível, usando regras: %s", e)
        return None
    d: dict = {"quer_emitir": bool(bruto.get("quer_emitir"))}
    doc = "".join(c for c in (bruto.get("tomador_documento") or "") if c.isdigit())
    if len(doc) in (11, 14):
        d["tomador_documento"] = doc
    if nome := (bruto.get("tomador_nome") or "").strip():
        d["tomador_nome"] = nome
    try:
        v = Decimal(str(bruto.get("valor") or "")).quantize(Decimal("0.01"))
        if v > 0:
            d["valor"] = v
    except ArithmeticError:
        pass
    if bruto.get("servico") in servicos:
        d["servico"] = bruto["servico"]
    if desc := (bruto.get("descricao") or "").strip():
        d["descricao"] = desc
    return d
