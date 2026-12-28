import json
import logging
import sqlite3
from datetime import date

import httpx
import pytest

import ensaio
import robo


def http(resposta):
    return httpx.Client(transport=httpx.MockTransport(lambda r: resposta))


def test_cnpj_valido():
    assert robo.cnpj_valido("11.222.333/0001-81") == "11222333000181"
    assert robo.cnpj_valido("11.222.333/0001-82") is None
    assert robo.cnpj_valido("00.000.000/0000-00") is None


def test_consulta_cnpj():
    d = {"razao_social": "PADARIA LTDA", "codigo_municipio_ibge": 3550308, "municipio": "SAO PAULO", "uf": "SP",
         "opcao_pelo_simples": True, "opcao_pelo_mei": None}
    assert robo.consultar_cnpj("1", http(httpx.Response(200, json=d))) == {
        "razao_social": "PADARIA LTDA", "municipio_ibge": "3550308", "cidade": "SAO PAULO/SP", "simples": True}
    assert robo.consultar_cnpj("1", http(httpx.Response(404, json={}))) is None


def test_confere_chaves():
    cfg = {"ZAPI_INSTANCIA": "C", "ZAPI_SECRET_KEY": "S"}
    assert robo.conferir_chaves(cfg, http(httpx.Response(200, json=[]))) is None
    assert "sk_" in robo.conferir_chaves(cfg, http(httpx.Response(401, json={})))
    assert "ID do canal" in robo.conferir_chaves(cfg, http(httpx.Response(404, json={})))


def test_celular_fora_da_conexao():
    cfg = {"ZAPI_INSTANCIA": "C", "ZAPI_SECRET_KEY": "S"}
    assert robo.whatsapp_conectado(cfg, http(httpx.Response(200, json={"connected": False}))) is False
    assert robo.whatsapp_conectado(cfg, http(httpx.Response(502, json={}))) is None


@pytest.fixture
def pasta(tmp_path, monkeypatch):
    monkeypatch.setattr(robo, "CLIENTES", tmp_path / "clientes.json")
    monkeypatch.setattr(ensaio, "CLIENTES", tmp_path / "clientes.json")
    monkeypatch.setattr(robo, "ENV", tmp_path / ".env")
    monkeypatch.setattr(robo, "SERVICOS", tmp_path / "servicos.json")
    monkeypatch.setattr(robo, "DADOS", tmp_path / "dados")
    return tmp_path


def responder(monkeypatch, *respostas):
    fila = iter(respostas)
    monkeypatch.setattr("builtins.input", lambda _="": next(fila))


def test_configura_do_zero(pasta, monkeypatch):
    monkeypatch.setattr(robo, "conferir_chaves", lambda cfg: None)
    monkeypatch.setattr(robo, "consultar_cnpj", lambda c: {
        "razao_social": "PADARIA LTDA", "municipio_ibge": "3550308", "cidade": "SAO PAULO/SP", "simples": True})
    responder(monkeypatch, "CANAL123", "TOKEN1234", "sk_12345678", "Ana, Bruno", "s", "11 97777-6666",
              "", "17.01.01", "Consultoria", "",
              "11.222.333/0001-81", "s", "11 97777-6666", "11 98888-7777", "n")
    assert robo.configurar() == 0
    env = (pasta / ".env").read_text(encoding="utf-8")
    assert "EMISSAO_MODO=manual" in env and "PERMITIR_PRODUCAO=nao" in env
    assert "PAINEL_EQUIPE=Ana, Bruno" in env and "AVISO_EQUIPE=5511977776666" in env
    senha = next(x for x in env.splitlines() if x.startswith("PAINEL_SENHA=")).split("=")[1]
    assert len(senha) == 19
    assert json.loads((pasta / "servicos.json").read_text(encoding="utf-8"))[0]["codigo"] == "170101"
    c, = json.loads((pasta / "clientes.json").read_text(encoding="utf-8"))
    assert c["telefone"] == "5511988887777" and c["regime"] == "simples_nacional"


def test_celular_nao_vale_para_duas_empresas(pasta, monkeypatch):
    ensaio.gravar_clientes([{"telefone": "5511988887777", "cnpj": "1", "razao_social": "Outra",
                             "municipio_ibge": "3550308", "regime": "simples_nacional"}])
    monkeypatch.setattr(robo, "consultar_cnpj", lambda c: None)
    responder(monkeypatch, "11222333000181", "Padaria Ltda", "3550308", "n", "p", "11988887777", "11966665555")
    robo.incluir_cliente()
    assert [c["telefone"] for c in robo.ler_clientes()] == ["5511988887777", "5511966665555"]
    assert robo.ler_clientes()[1]["regime"] == "presumido"


def test_uma_copia_por_dia(pasta):
    banco = pasta / "p.db"
    con = sqlite3.connect(banco)
    con.execute("CREATE TABLE t (x)")
    con.commit()
    con.close()
    copia = robo.copiar_pedidos(banco, date(2026, 12, 28))
    assert copia.name == "pedidos-2026-12-28.db" and copia.stat().st_size > 0
    assert robo.copiar_pedidos(banco, date(2026, 12, 28)) is None


def test_log_sem_chaves():
    f = robo.SemChaves({"ZAPI_TOKEN": "segredo123", "PAINEL_EQUIPE": "Ana"})
    r = logging.LogRecord("x", logging.INFO, "", 0, "url /token/segredo123/send Ana", None, None)
    assert "segredo123" not in f.format(r) and "Ana" in f.format(r)


class TunelFalso:
    def __init__(self):
        self.url, self.vivo, self.ligado, self.aberturas = "", False, False, 0

    @property
    def pronto(self):
        return self.vivo and self.ligado

    def abrir(self):
        self.aberturas += 1
        self.url, self.vivo, self.ligado = f"https://t{self.aberturas}.trycloudflare.com", True, True

    def fechar(self):
        pass


def test_robo_recadastra_quando_o_tunel_cai(pasta, monkeypatch):
    (pasta / ".env").write_text("ZAPI_INSTANCIA=C\nZAPI_SECRET_KEY=S\nZAPI_WEBHOOK_TOKEN=T\n", encoding="utf-8")
    relogio = [1000.0]
    monkeypatch.setattr(robo.time, "monotonic", lambda: relogio[0])
    respostas, cadastros, no_ar = ["must resolve only", None, None], [], [True]
    monkeypatch.setattr(ensaio, "cadastrar_webhook", lambda cfg, url: (cadastros.append(url), respostas.pop(0))[1])
    monkeypatch.setattr(robo, "responde", lambda url: no_ar[0])
    monkeypatch.setattr(robo, "whatsapp_conectado", lambda cfg: True)
    r = robo.Robo({})
    r.tunel = TunelFalso()

    def passar(s):
        for _ in range(s // 5):
            relogio[0] += 5
            r.volta()
    passar(60)
    assert r.situacao()["ok"] and len(cadastros) == 2 and cadastros[1].startswith("https://t1.")
    passar(120)
    no_ar[0] = False  # o endereço parou de responder
    passar(300)
    assert r.tunel.aberturas == 2 and cadastros[-1].startswith("https://t2.")
    r.tunel.vivo = False  # o programa do túnel fechou
    respostas.append(None)
    passar(60)
    assert r.tunel.aberturas == 3 and r.situacao()["ok"]


def test_rede_que_bloqueia_o_endereco_nao_derruba_o_robo(pasta, monkeypatch):
    (pasta / ".env").write_text("ZAPI_INSTANCIA=C\nZAPI_SECRET_KEY=S\nZAPI_WEBHOOK_TOKEN=T\n", encoding="utf-8")
    relogio = [1000.0]
    monkeypatch.setattr(robo.time, "monotonic", lambda: relogio[0])
    monkeypatch.setattr(ensaio, "cadastrar_webhook", lambda cfg, url: None)
    monkeypatch.setattr(robo, "responde", lambda url: False)
    monkeypatch.setattr(robo, "whatsapp_conectado", lambda cfg: None)
    r = robo.Robo({})
    r.tunel = TunelFalso()
    for _ in range(200):
        relogio[0] += 5
        r.volta()
    assert r.tunel.aberturas == 1 and r.situacao()["ok"]


def test_remove_cliente(pasta, monkeypatch):
    (pasta / ".env").write_text("AVISO_EQUIPE=\n", encoding="utf-8")
    ensaio.gravar_clientes([{"telefone": "1", "razao_social": "Fica"}, {"telefone": "2", "razao_social": "Sai"}])
    responder(monkeypatch, "r", "5", "2")
    assert robo.cliente() == 0
    assert [c["razao_social"] for c in robo.ler_clientes()] == ["Fica"]


@pytest.mark.parametrize("codigo, saiu", [(204, True), (404, True), (503, False)])
def test_apaga_webhook_ao_mudar_de_computador(pasta, codigo, saiu):
    (pasta / ".env").write_text("ZAPI_INSTANCIA=C\nZAPI_WEBHOOK_ID=w\n", encoding="utf-8")
    cfg = {"ZAPI_INSTANCIA": "C", "ZAPI_SECRET_KEY": "S", "ZAPI_WEBHOOK_ID": "w"}
    assert robo.apagar_webhook(cfg, http(httpx.Response(codigo))) is saiu
    assert ("ZAPI_WEBHOOK_ID" in (pasta / ".env").read_text(encoding="utf-8")) is not saiu
