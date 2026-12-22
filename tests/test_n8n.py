import base64
import json

import httpx
from fastapi.testclient import TestClient

from app import cadastro
from app.main import app
from app.whatsapp import conversa, webhook
from app.whatsapp.canais import N8N, CanalMemoria


def test_formatos_de_entrada():
    msg = {"from": "5562999990000", "type": "text", "text": {"body": "oi"}}
    assert webhook.extrair_mensagens({"entry": [{"changes": [{"value": {"messages": [msg]}}]}]}) == [msg]
    assert webhook.extrair_mensagens({"messaging_product": "whatsapp", "messages": [msg]}) == [msg]
    assert webhook.extrair_mensagens([{"messages": [msg]}]) == [msg]
    assert webhook.extrair_mensagens(msg) == [msg]
    assert webhook.extrair_mensagens({"statuses": [{"status": "read"}]}) == []


def test_token_do_n8n(monkeypatch):
    monkeypatch.setenv("N8N_TOKEN", "segredo-n8n")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "meta")
    monkeypatch.setenv("WHATSAPP_MODO", "conversa")
    webhook.usar_canal(CanalMemoria())
    conversa.SESSOES.clear()
    c = TestClient(app)
    corpo = {"messages": [{"from": "5562999990000", "type": "text", "text": {"body": "emitir nota"}}]}
    assert c.post("/whatsapp/webhook", json=corpo, headers={"X-N8N-Token": "errado"}).status_code == 401
    assert c.post("/whatsapp/webhook", json=corpo, headers={"X-N8N-Token": "segredo-n8n"}).status_code == 200
    assert webhook.canal().enviadas


def test_canal_n8n_envia_json(monkeypatch):
    recebidos = []
    monkeypatch.setenv("N8N_URL_ENVIO", "https://n8n.exemplo/webhook/nfse-envio")
    t = httpx.MockTransport(lambda r: recebidos.append(json.loads(r.content)) or httpx.Response(200))
    canal = N8N(httpx.Client(transport=t))
    canal.enviar_texto("55", "olá")
    canal.enviar_documento("55", "n.xml", b"<x/>", "text/xml")
    assert recebidos[0] == {"tipo": "texto", "para": "55", "texto": "olá"}
    assert base64.b64decode(recebidos[1]["conteudo_base64"]) == b"<x/>"


def test_nono_digito_e_arquivo(tmp_path):
    f = tmp_path / "c.json"
    f.write_text(json.dumps([{"telefone": "+55 (11) 98888-7777", "cnpj": "11222333000144",
                              "razao_social": "Teste Ltda", "municipio_ibge": "3550308"}]))
    antes = dict(cadastro.EMPRESAS_POR_TELEFONE)
    try:
        cadastro.carregar_arquivo(str(f))
        assert cadastro.empresas_do_telefone("5511988887777")[0].cnpj == "11222333000144"
        assert cadastro.empresas_do_telefone("551188887777")[0].cnpj == "11222333000144"
    finally:
        cadastro.EMPRESAS_POR_TELEFONE.clear()
        cadastro.EMPRESAS_POR_TELEFONE.update(antes)
