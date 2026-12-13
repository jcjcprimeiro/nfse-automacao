import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from app.main import app
from app.whatsapp import webhook
from app.whatsapp.canais import CanalMemoria

TEL = "5562999990000"


def _evento(msg):
    return {"entry": [{"changes": [{"value": {"messages": [msg]}}]}]}


def _texto(t):
    return _evento({"from": TEL, "type": "text", "text": {"body": t}})


def _formulario(**r):
    base = {"empresa": "12345678000190", "tomador_documento": "45987321000108", "tomador_nome": "Clínica Vida",
            "servico": "170101", "valor": "1.250,00", "descricao": "Consultoria dezembro"}
    base.update(r)
    return _evento({"from": TEL, "type": "interactive",
                    "interactive": {"type": "nfm_reply", "nfm_reply": {"response_json": json.dumps(base)}}})


def setup_function():
    webhook.usar_canal(CanalMemoria())


def test_verificacao_do_webhook(monkeypatch):
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "abc")
    c = TestClient(app)
    r = c.get("/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "abc", "hub.challenge": "42"})
    assert r.text == "42"
    assert c.get("/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "x",
                                              "hub.challenge": "1"}).status_code == 403


def test_assinatura_invalida_recusada(monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "segredo")
    r = TestClient(app).post("/whatsapp/webhook", content=json.dumps(_texto("oi")),
                             headers={"X-Hub-Signature-256": "sha256=errado"})
    assert r.status_code == 401


def test_assinatura_valida(monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "segredo")
    corpo = json.dumps(_texto("emitir nota")).encode()
    sig = "sha256=" + hmac.new(b"segredo", corpo, hashlib.sha256).hexdigest()
    assert TestClient(app).post("/whatsapp/webhook", content=corpo,
                                headers={"X-Hub-Signature-256": sig}).status_code == 200


def test_emitir_nota_manda_formulario():
    TestClient(app).post("/whatsapp/webhook", json=_texto("Oi, preciso emitir nota"))
    assert webhook.canal().enviadas[-1][0] == "formulario"


def test_numero_desconhecido_vai_para_humano():
    TestClient(app).post("/whatsapp/webhook", json=_evento({"from": "5511000000000", "type": "text",
                                                            "text": {"body": "emitir nota"}}))
    assert "cadastro" in webhook.canal().enviadas[-1][2]


def test_fluxo_completo_whatsapp(monkeypatch):
    monkeypatch.setenv("MODO_SIMULADO", "sim")
    c = TestClient(app)
    c.post("/whatsapp/webhook", json=_formulario())
    pedido = [p for p in c.get("/fila").json() if p["origem"] == "whatsapp"][-1]
    assert pedido["valor"] == "1250.00" and pedido["telefone_whatsapp"] == TEL
    c.post(f"/pedidos/{pedido['id']}/aprovar", json={"funcionario": "Ana"})
    tipos = [m[0] for m in webhook.canal().enviadas]
    assert tipos[-1] == "documento" and "texto" in tipos


def test_valor_invalido_pede_de_novo():
    TestClient(app).post("/whatsapp/webhook", json=_formulario(valor="abc"))
    assert "incompleto" in webhook.canal().enviadas[-1][2]


def test_flow_json_valido():
    flow = json.load(open("app/whatsapp/flow_pedido_nota.json"))
    assert flow["version"] == "7.3"
    nomes = {c.get("name") for c in flow["screens"][0]["layout"]["children"][0]["children"]}
    assert {"empresa", "tomador_documento", "servico", "valor"} <= nomes
