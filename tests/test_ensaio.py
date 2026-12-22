import json

import httpx

import ensaio

CFG = {"ZAPI_INSTANCIA": "INST", "ZAPI_TOKEN": "TOK", "ZAPI_CLIENT_TOKEN": "CLI"}


def test_telefone():
    assert ensaio.telefone("(11) 98888-7777") == "5511988887777"
    assert ensaio.telefone("+55 11 98888-7777") == "5511988887777"
    assert ensaio.telefone("98888-7777") is None


def test_env_e_simulado():
    env = ensaio.montar_env("a", "b", "c")
    assert "MODO_SIMULADO=sim" in env and "PERMITIR_PRODUCAO=nao" in env and "ZAPI_CLIENT_TOKEN=c\n" in env


def test_cadastra_webhook():
    vistos = []

    def z(r):
        vistos.append(r)
        return httpx.Response(200, json={"value": True})
    assert ensaio.cadastrar_webhook(CFG, "https://x/y", httpx.Client(transport=httpx.MockTransport(z))) is None
    assert vistos[0].method == "PUT" and vistos[0].headers["client-token"] == "CLI"
    assert vistos[0].url.path == "/instances/INST/token/TOK/update-webhook-received"
    assert json.loads(vistos[0].content) == {"value": "https://x/y"}


def test_webhook_recusado_explica():
    t = httpx.MockTransport(lambda r: httpx.Response(403, text="null not allowed"))
    assert "null not allowed" in ensaio.cadastrar_webhook(CFG, "https://x", httpx.Client(transport=t))
