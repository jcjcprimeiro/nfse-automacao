import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.whatsapp import conversa, webhook
from app.whatsapp.canais import CanalMemoria, ZApi

CLIENTE = "5562999990000"  # telefone cadastrado nos dados de exemplo


def aviso(texto, phone=CLIENTE, **extra):
    return {"type": "ReceivedCallback", "phone": phone, "fromMe": False, "isGroup": False,
            "text": {"message": texto}, **extra}


@pytest.fixture
def cli(monkeypatch):
    monkeypatch.setenv("WHATSAPP_CANAL", "zapi")
    monkeypatch.setenv("WHATSAPP_MODO", "conversa")
    monkeypatch.setenv("ZAPI_WEBHOOK_TOKEN", "segredo-zapi")
    monkeypatch.delenv("WHATSAPP_SILENCIOSO", raising=False)
    webhook.usar_canal(CanalMemoria())
    conversa.SESSOES.clear()
    return TestClient(app)


def enviar(cli, corpo):
    return cli.post("/whatsapp/zapi?token=segredo-zapi", json=corpo)


def test_converte_aviso_da_zapi():
    assert webhook.mensagem_zapi(aviso("emitir nota")) == {"from": CLIENTE, "type": "text", "text": {"body": "emitir nota"}}
    assert webhook.mensagem_zapi(aviso("oi", fromMe=True)) is None
    assert webhook.mensagem_zapi(aviso("oi", isGroup=True)) is None
    assert webhook.mensagem_zapi({"type": "MessageStatusCallback", "phone": CLIENTE}) is None
    assert webhook.mensagem_zapi({"type": "ReceivedCallback", "phone": CLIENTE, "image": {}}) is None


def test_token_obrigatorio(cli):
    assert cli.post("/whatsapp/zapi?token=errado", json=aviso("emitir nota")).status_code == 401
    assert cli.post("/whatsapp/zapi", json=aviso("emitir nota")).status_code == 401


def test_silencioso_ignora_quem_nao_e_cliente_e_conversa_comum(cli):
    enviar(cli, aviso("emitir nota", phone="5511900000000"))
    enviar(cli, aviso("bom dia, tudo bem?"))
    assert webhook.canal().enviadas == []


def test_cliente_pede_nota_e_segue_a_conversa(cli):
    enviar(cli, aviso("emitir nota"))
    assert webhook.canal().enviadas, "o robô deveria responder ao pedido"
    n = len(webhook.canal().enviadas)
    enviar(cli, aviso("cancelar"))  # já está num pedido: responde mesmo sem a palavra-chave
    assert len(webhook.canal().enviadas) > n


def test_sem_modo_silencioso_responde_desconhecido(cli, monkeypatch):
    monkeypatch.setenv("WHATSAPP_SILENCIOSO", "nao")
    enviar(cli, aviso("oi", phone="5511900000000"))
    assert "Não encontrei seu cadastro" in webhook.canal().enviadas[0][2]


def test_canal_zapi_envia_texto():
    pedidos = []
    t = httpx.MockTransport(lambda r: pedidos.append(r) or httpx.Response(200, json={}))
    ZApi(httpx.Client(transport=t, base_url="https://api.z-api.io/instances/X/token/Y")).enviar_texto(CLIENTE, "olá")
    assert pedidos[0].url.path.endswith("/send-text")


def test_canal_zapi_escolhe_endereco_da_conta(monkeypatch):
    monkeypatch.setenv("ZAPI_INSTANCIA", "C")
    monkeypatch.setenv("ZAPI_TOKEN", "T")
    monkeypatch.setenv("ZAPI_SECRET_KEY", "S")
    omni = ZApi().http
    assert str(omni.base_url).startswith("https://zapi.omni.z-api.io/channels/C/token/T")
    assert omni.headers["authorization"] == "Bearer S"
    monkeypatch.delenv("ZAPI_SECRET_KEY")
    assert str(ZApi().http.base_url).startswith("https://api.z-api.io/instances/C/token/T")
