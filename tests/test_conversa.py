from decimal import Decimal

from fastapi.testclient import TestClient

from app import fila
from app.main import app
from app.whatsapp import conversa, webhook
from app.whatsapp.canais import CanalMemoria

TEL = "5562999990000"


def _texto(t):
    return {"entry": [{"changes": [{"value": {"messages": [{"from": TEL, "type": "text", "text": {"body": t}}]}}]}]}


def setup_function():
    webhook.usar_canal(CanalMemoria())
    conversa.SESSOES.clear()


def test_extrai_dados_da_mensagem_livre():
    d = conversa.extrair("emitir nota de R$ 1.500,00 para 08.765.432/0001-55, consultoria de dezembro")
    assert d == {"tomador_documento": "08765432000155", "valor": Decimal("1500.00"), "servico": "170101"}


def test_conversa_pergunta_so_o_que_falta(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "conversa")
    c = TestClient(app)
    antes = len(fila.PEDIDOS)
    for t in ["emitir nota de R$ 1.500,00 para 08.765.432/0001-55, consultoria", "Consultoria de dezembro", "Confirmar"]:
        c.post("/whatsapp/webhook", json=_texto(t))
    textos = [m[2] for m in webhook.canal().enviadas]
    assert any("Encontrei no cadastro" in t for t in textos)
    assert not any("Qual é o valor" in t for t in textos)
    assert len(fila.PEDIDOS) == antes + 1 and "enviado ao escritório" in textos[-1]


def test_conversa_passo_a_passo_e_validacao(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "conversa")
    c = TestClient(app)
    for t in ["emitir nota", "123", "123.456.789-09", "Mariana Souza", "1", "abc", "950,00", "Consultoria", "Confirmar"]:
        c.post("/whatsapp/webhook", json=_texto(t))
    textos = [m[2] for m in webhook.canal().enviadas]
    assert any("não parece um CNPJ" in t for t in textos)
    assert any("Não entendi o valor" in t for t in textos)
    p = list(fila.PEDIDOS.values())[-1]
    assert p.tomador_nome == "Mariana Souza" and p.valor == Decimal("950.00")


def test_cancelar(monkeypatch):
    monkeypatch.setenv("WHATSAPP_MODO", "conversa")
    c = TestClient(app)
    c.post("/whatsapp/webhook", json=_texto("emitir nota"))
    c.post("/whatsapp/webhook", json=_texto("cancelar"))
    assert TEL not in conversa.SESSOES


def test_ia_le_mensagem_solta(monkeypatch):
    from app import ia
    monkeypatch.setenv("WHATSAPP_MODO", "conversa")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "teste")
    resposta = ('{"quer_emitir": true, "tomador_documento": "08.765.432/0001-55", "tomador_nome": null,'
                ' "valor": "1500", "servico": "170101", "descricao": "Consultoria de dezembro"}')
    monkeypatch.setattr(ia, "_chamar", lambda texto, servicos: resposta)
    c = TestClient(app)
    antes = len(fila.PEDIDOS)
    for t in ["faz aquela nota de mil e quinhentos pro Bom Preço, consultoria de dezembro", "Confirmar"]:
        c.post("/whatsapp/webhook", json=_texto(t))
    textos = [m[2] for m in webhook.canal().enviadas]
    assert any("Já anotei 4 informação" in t for t in textos)
    assert any("Confira o pedido" in t for t in textos)
    p = list(fila.PEDIDOS.values())[-1]
    assert len(fila.PEDIDOS) == antes + 1 and p.valor == Decimal("1500.00")


def test_ia_falha_cai_para_regras(monkeypatch):
    from app import ia
    monkeypatch.setenv("ANTHROPIC_API_KEY", "teste")

    def quebra(texto, servicos):
        raise ConnectionError("sem rede")
    monkeypatch.setattr(ia, "_chamar", quebra)
    assert ia.extrair("emitir nota", {}) is None
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert ia.extrair("emitir nota", {}) is None
