"""Piloto na Excelência: pedidos gravados, senha no painel e emissão feita pela equipe."""
import json

import pytest
from fastapi.testclient import TestClient

from app import cadastro, fila
from app.main import app
from app.modelos import Status
from app.whatsapp import conversa, webhook
from app.whatsapp.canais import CanalMemoria

TEL = "5562999990000"
CHAVE = "1" * 50


@pytest.fixture
def cli(monkeypatch):
    monkeypatch.setenv("MODO_SIMULADO", "sim")
    monkeypatch.setenv("EMISSAO_MODO", "manual")
    webhook.usar_canal(CanalMemoria())
    conversa.SESSOES.clear()
    return TestClient(app)


@pytest.fixture
def banco(tmp_path):
    caminho = str(tmp_path / "dados" / "pedidos.db")
    fila.abrir(caminho)
    yield caminho
    fila.abrir(":memory:")


def criar(cli, pedido):
    corpo = pedido.model_dump(mode="json", exclude={"numero_dps"}) | {"origem": "whatsapp", "telefone_whatsapp": TEL}
    return cli.post("/pedidos", json=corpo).json()["id"]


def textos():
    return [m[2] for m in webhook.canal().enviadas]


def test_pedidos_e_numeracao_sobrevivem_a_reinicio(banco, pedido):
    p = fila.novo(pedido.model_copy())
    n = fila.proximo_numero_dps()
    p.status = Status.devolvida
    fila.salvar(p)
    fila.abrir(banco)
    assert fila.PEDIDOS[p.id].status == Status.devolvida and fila.PEDIDOS[p.id].valor == pedido.valor
    assert fila.proximo_numero_dps() == n + 1
    assert fila.novo(pedido.model_copy()).id == p.id + 1


def test_queda_durante_a_emissao_vira_erro(banco, pedido):
    p = fila.novo(pedido.model_copy())
    p.status = Status.emitindo
    fila.salvar(p)
    fila.abrir(banco)
    assert fila.PEDIDOS[p.id].status == Status.erro


def test_equipe_registra_a_nota_e_cliente_e_avisado(cli, pedido):
    pid = criar(cli, pedido)
    assert cli.post(f"/pedidos/{pid}/aprovar", json={"funcionario": "Ana"}).status_code == 409
    assert cli.post(f"/pedidos/{pid}/registrar", json={"funcionario": "Ana", "chave": "123"}).status_code == 422
    assert textos() == []
    r = cli.post(f"/pedidos/{pid}/registrar", json={"funcionario": "Ana", "chave": CHAVE}).json()
    assert r["status"] == "emitida" and r["aprovado_por"] == "Ana"
    assert CHAVE in textos()[0] and "TESTE" not in textos()[0]
    assert cli.post(f"/pedidos/{pid}/registrar", json={"funcionario": "Ana"}).status_code == 409
    assert cli.post(f"/pedidos/{pid}/devolver", json={"motivo": "x"}).status_code == 409


def test_simulacao_nunca_diz_que_a_nota_foi_emitida(cli, pedido, monkeypatch):
    monkeypatch.setenv("EMISSAO_MODO", "automatica")
    pid = criar(cli, pedido)
    r = cli.post(f"/pedidos/{pid}/aprovar", json={"funcionario": "Ana"}).json()
    assert r["teste"] is True
    assert textos()[0].startswith("TESTE, sem valor fiscal") and textos()[1:] == [f"TESTE-{pid}.xml"]
    assert r["chave_acesso"] not in textos()[0]


def test_falha_no_whatsapp_nao_perde_a_nota(cli, pedido):
    class Fora(CanalMemoria):
        def enviar_texto(self, para, texto):
            raise RuntimeError("fora do ar")
    pid = criar(cli, pedido)
    webhook.usar_canal(Fora())
    r = cli.post(f"/pedidos/{pid}/registrar", json={"funcionario": "Ana", "chave": CHAVE})
    assert r.status_code == 200 and r.json()["aviso_falhou"] and r.json()["status"] == "emitida"


@pytest.mark.parametrize("rota", ["/", "/pedidos", "/fila", "/status", "/certificados", "/docs", "/openapi.json",
                                  "/painel/painel.html"])
def test_senha_protege_tudo(cli, monkeypatch, rota):
    monkeypatch.setenv("PAINEL_SENHA", "senha-longa")
    r = cli.get(rota, follow_redirects=False)
    assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"]
    assert cli.get(rota, auth=("equipe", "errada"), follow_redirects=False).status_code == 401
    assert cli.get(rota, auth=("equipe", "senha-longa"), follow_redirects=False).status_code < 400


@pytest.mark.parametrize("cab", ["CF-Connecting-IP", "X-Forwarded-For"])
def test_sem_senha_o_tunel_e_recusado(cli, monkeypatch, cab):
    monkeypatch.delenv("PAINEL_SENHA", raising=False)
    assert cli.get("/pedidos").status_code == 200
    assert cli.get("/pedidos", headers={cab: "200.1.2.3"}).status_code == 403


def test_whatsapp_entra_sem_senha_do_painel(cli, monkeypatch):
    monkeypatch.setenv("PAINEL_SENHA", "senha-longa")
    monkeypatch.setenv("ZAPI_WEBHOOK_TOKEN", "z")
    assert cli.post("/whatsapp/zapi?token=z", json={}, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert cli.post("/whatsapp/zapi?token=errado", json={}).status_code == 401


def test_pedido_abandonado_expira_e_atendente_encerra(cli):
    emp = cadastro.EMPRESAS_POR_TELEFONE[TEL]
    conversa.responder(TEL, "emitir nota", emp)
    conversa.SESSOES[TEL].visto_em -= conversa.VALIDADE + 1
    conversa.limpar_vencidas()
    assert TEL not in conversa.SESSOES
    conversa.responder(TEL, "emitir nota", emp)
    assert "equipe" in conversa.responder(TEL, "quero um atendente", emp)[0]
    assert TEL not in conversa.SESSOES


def test_servicos_do_arquivo(tmp_path, monkeypatch):
    monkeypatch.setattr(cadastro, "SERVICOS", {})
    cadastro.carregar_servicos("servicos.exemplo.json")
    assert list(cadastro.SERVICOS) == ["170101", "010701"]
    vazio = tmp_path / "s.json"
    vazio.write_text("[]")
    with pytest.raises(ValueError):
        cadastro.carregar_servicos(str(vazio))


def test_resumo_mostra_valor_e_documento_no_formato_brasileiro():
    from decimal import Decimal

    from app.whatsapp import conversa
    assert conversa._reais(Decimal("1500")) == "R$ 1.500,00"
    assert conversa._reais(Decimal("1234567.8")) == "R$ 1.234.567,80"
    assert conversa._documento("08765432000155") == "08.765.432/0001-55"
    assert conversa._documento("12345678909") == "123.456.789-09"


def test_nome_do_tomador_sem_o_cpf_junto():
    from app.modelos import Prestador
    from app.whatsapp import conversa
    e = [Prestador(cnpj="1", razao_social="X", municipio_ibge="3550308")]
    conversa.SESSOES.clear()
    conversa.responder("t", "emitir nota", e)
    conversa.responder("t", "11222333000181", e)
    assert "razão social" in conversa.responder("t", "529.982.247-25", e)[0]
    conversa.responder("t", "José da Silva529.982.247-25", e)
    assert conversa.SESSOES.pop("t").dados["tomador_nome"] == "José da Silva"


def test_cliente_incluido_vale_sem_reiniciar(tmp_path, monkeypatch):
    import os

    from app import cadastro
    arq = tmp_path / "c.json"
    monkeypatch.setenv("CLIENTES_ARQUIVO", str(arq))
    monkeypatch.setattr(cadastro, "EMPRESAS_POR_TELEFONE", {})
    monkeypatch.setattr(cadastro, "_lido_em", 0)
    c = {"cnpj": "1", "razao_social": "X", "municipio_ibge": "3550308"}
    arq.write_text(json.dumps([{"telefone": "5511988887777", **c}]))
    assert cadastro.empresas_do_telefone("5511988887777")
    assert not cadastro.empresas_do_telefone("5511966665555")
    arq.write_text(json.dumps([{"telefone": "5511966665555", **c}]))
    os.utime(arq, (1, 1))
    assert cadastro.empresas_do_telefone("5511966665555")
