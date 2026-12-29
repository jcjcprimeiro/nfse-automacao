"""Senha do painel e da API.

Com PAINEL_SENHA definida, tudo pede usuário e senha, menos as rotas que recebem o WhatsApp
(elas têm a própria verificação). Sem PAINEL_SENHA, só dá para acessar pelo próprio computador:
o que chega pelo túnel ou pela internet é recusado.
"""
import base64
import binascii
import hmac
import os
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

# De onde o painel pode chamar esta API, além dela mesma (main.py libera no CORS).
ORIGENS_PAINEL = [o.strip() for o in os.getenv(
    "PAINEL_ORIGENS", "https://jcjcprimeiro.github.io,http://localhost:8000,http://127.0.0.1:8000").split(",") if o.strip()]
LIVRES = {"/whatsapp/webhook", "/whatsapp/zapi"}
LOCAIS = {"127.0.0.1", "::1", "testclient"}  # testclient = testes automáticos
# Cabeçalhos que túneis e proxies acrescentam: a conexão vem de 127.0.0.1, mas a pessoa não.
REPASSE = ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded")


def _local(req: Request) -> bool:
    return bool(req.client) and req.client.host in LOCAIS and not any(h in req.headers for h in REPASSE)


def _senha_ok(cabecalho: str, usuario: str, senha: str) -> bool:
    tipo, _, valor = cabecalho.partition(" ")
    if tipo.lower() != "basic":
        return False
    try:
        dado = base64.b64decode(valor, validate=True)
    except (binascii.Error, ValueError):
        return False
    return hmac.compare_digest(dado, f"{usuario}:{senha}".encode())


def so_neste_computador(req: Request) -> None:
    """Chaves, senhas e certificados: nem com a senha do painel dá para mexer pela internet."""
    if not _local(req) or req.url.hostname not in LOCAIS | {"localhost", "testserver"}:
        raise HTTPException(403, "Isso só pode ser feito no computador onde o robô está instalado.")


def _outro_site(req: Request) -> bool:
    """O navegador guarda a senha do painel: sem isto, outra página aberta poderia mandar comandos no lugar da pessoa."""
    origem = req.headers.get("origin")
    if req.method in ("GET", "HEAD", "OPTIONS") or not origem:
        return False
    return urlsplit(origem).netloc != req.headers.get("host") and origem not in ORIGENS_PAINEL


async def exigir_senha(req: Request, seguir):
    if req.url.path in LIVRES:
        return await seguir(req)
    if _outro_site(req):
        return JSONResponse({"detail": "Pedido vindo de outro site."}, 403)
    senha = os.getenv("PAINEL_SENHA", "")
    if not senha:
        if _local(req):
            return await seguir(req)
        return JSONResponse({"detail": "Defina PAINEL_SENHA no .env para abrir o painel fora deste computador."}, 403)
    if _senha_ok(req.headers.get("authorization", ""), os.getenv("PAINEL_USUARIO") or "equipe", senha):
        return await seguir(req)
    return JSONResponse({"detail": "Usuário ou senha incorretos."}, 401,
                        headers={"WWW-Authenticate": 'Basic realm="Painel", charset="UTF-8"'})
