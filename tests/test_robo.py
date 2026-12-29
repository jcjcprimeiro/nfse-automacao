import logging
import sqlite3
from datetime import date

import httpx
import pytest
from dotenv import dotenv_values

import comum
import ensaio
import robo


def http(resposta):
    return httpx.Client(transport=httpx.MockTransport(lambda r: resposta))


def test_cnpj_valido():
    assert comum.cnpj_valido("11.222.333/0001-81") == "11222333000181"
    assert comum.cnpj_valido("11.222.333/0001-82") is None
    assert comum.cnpj_valido("00.000.000/0000-00") is None


def test_consulta_cnpj():
    d = {"razao_social": "PADARIA LTDA", "codigo_municipio_ibge": 3550308, "municipio": "SAO PAULO", "uf": "SP",
         "opcao_pelo_simples": True, "opcao_pelo_mei": None, "ddd_telefone_1": "1144445555", "email": "CONTATO@EXEMPLO.COM",
         "cep": "01001000", "descricao_tipo_de_logradouro": "PRACA", "logradouro": "DA  SE", "numero": "", "complemento": None,
         "bairro": "SE", "cnae_fiscal_descricao": "Padaria e confeitaria",
         "cnaes_secundarios": [{"codigo": 0, "descricao": "Não informada"}, {"codigo": 1, "descricao": "Lanchonetes"}]}
    r = comum.consultar_cnpj("1", http(httpx.Response(200, json=d)))
    assert (r["razao_social"], r["municipio_ibge"], r["simples"], r["mei"]) == ("PADARIA LTDA", "3550308", True, False)
    assert (r["telefone"], r["email"], r["atividades"]) == ("1144445555", "contato@exemplo.com",
                                                            ["Padaria e confeitaria", "Lanchonetes"])
    assert r["endereco"] == {"cep": "01001000", "municipio_ibge": "3550308", "cidade": "SAO PAULO/SP", "logradouro": "PRACA DA SE",
                             "numero": "S/N", "complemento": "", "bairro": "SE"}
    assert comum.consultar_cnpj("1", http(httpx.Response(404, json={}))) is None


def test_consulta_cep():
    via = {"logradouro": "Praça da Sé", "bairro": "Sé", "localidade": "São Paulo", "uf": "SP", "ibge": "3550308"}
    r = comum.consultar_cep("01001000", http(httpx.Response(200, json=via)))
    assert r == {"logradouro": "Praça da Sé", "bairro": "Sé", "municipio": "São Paulo", "uf": "SP", "municipio_ibge": "3550308"}
    reserva = {"street": "Rua A", "neighborhood": "Centro", "city": "Cotia", "state": "SP"}
    assert comum.consultar_cep("06700000", http(httpx.Response(200, json=reserva)))["municipio"] == "Cotia"
    assert comum.consultar_cep("00000000", http(httpx.Response(200, json={"erro": True}))) is None


def test_confere_chaves():
    cfg = {"ZAPI_INSTANCIA": "C", "ZAPI_SECRET_KEY": "S"}
    assert comum.conferir_chaves(cfg, http(httpx.Response(200, json=[]))) is None
    assert "sk_" in comum.conferir_chaves(cfg, http(httpx.Response(401, json={})))
    assert "ID do canal" in comum.conferir_chaves(cfg, http(httpx.Response(404, json={})))


def test_celular_fora_da_conexao():
    cfg = {"ZAPI_INSTANCIA": "C", "ZAPI_SECRET_KEY": "S"}
    assert robo.whatsapp_conectado(cfg, http(httpx.Response(200, json={"connected": False}))) is False
    assert robo.whatsapp_conectado(cfg, http(httpx.Response(502, json={}))) is None


@pytest.fixture
def pasta(tmp_path, monkeypatch):
    monkeypatch.setattr(robo, "CLIENTES", tmp_path / "clientes.json")
    monkeypatch.setattr(ensaio, "CLIENTES", tmp_path / "clientes.json")
    monkeypatch.setattr(robo, "ENV", tmp_path / ".env")
    monkeypatch.setattr(robo, "DADOS", tmp_path / "dados")
    return tmp_path


def test_prepara_sem_perguntar_nada(pasta):
    assert robo.preparar() == 0
    cfg = dotenv_values(pasta / ".env")
    assert cfg["PAINEL_MODO"] == "escritorio" and cfg["EMISSAO_MODO"] == "manual"
    assert cfg["PERMITIR_PRODUCAO"] == "nao" and "PAINEL_SENHA" not in cfg
    antes = (pasta / ".env").read_text(encoding="utf-8")
    assert robo.preparar() == 0 and (pasta / ".env").read_text(encoding="utf-8") == antes


def test_sem_whatsapp_o_robo_espera_o_painel(pasta):
    robo.preparar()
    r = robo.Robo({})
    r.tunel = TunelFalso()
    r.volta()
    assert "Configurações" in r.situacao()["texto"] and r.tunel.aberturas == 0


def test_uma_copia_por_dia(pasta):
    banco = pasta / "p.db"
    con = sqlite3.connect(banco)
    con.execute("CREATE TABLE t (x)")
    con.commit()
    con.close()
    copia = robo.copiar_pedidos(banco, date(2026, 12, 28))
    assert copia.name == "pedidos-2026-12-28.db" and copia.stat().st_size > 0
    assert robo.copiar_pedidos(banco, date(2026, 12, 28)) is None


def test_log_sem_chaves(monkeypatch):
    f = robo.SemChaves()
    monkeypatch.setenv("ZAPI_TOKEN", "segredo123")  # chave que chegou pelo painel, com o robô já ligado
    r = logging.LogRecord("x", logging.INFO, "", 0, "url /token/segredo123/send Ana", None, None)
    assert "segredo123" not in f.format(r) and "Ana" in f.format(r)


LIGADO = "ZAPI_INSTANCIA=C\nZAPI_TOKEN=T\nZAPI_SECRET_KEY=S\nZAPI_WEBHOOK_TOKEN=T\nPAINEL_SENHA=P\n"


class TunelFalso:
    def __init__(self):
        self.url, self.vivo, self.ligado, self.aberturas = "", False, False, 0

    def conferir(self):
        pass

    @property
    def pronto(self):
        return self.vivo and self.ligado

    def abrir(self):
        self.aberturas += 1
        self.url, self.vivo, self.ligado = f"https://t{self.aberturas}.trycloudflare.com", True, True

    def fechar(self):
        pass


def test_robo_recadastra_quando_o_tunel_cai(pasta, monkeypatch):
    (pasta / ".env").write_text(LIGADO, encoding="utf-8")
    relogio = [1000.0]
    monkeypatch.setattr(robo.time, "monotonic", lambda: relogio[0])
    respostas, cadastros, no_ar, internet = ["must resolve only", None, None], [], [True], [True]
    monkeypatch.setattr(ensaio, "cadastrar_webhook", lambda cfg, url: (cadastros.append(url), respostas.pop(0))[1])
    monkeypatch.setattr(robo, "responde", lambda url: no_ar[0])
    monkeypatch.setattr(robo, "whatsapp_conectado", lambda cfg: internet[0])
    r = robo.Robo({})
    r.tunel = TunelFalso()

    def passar(s):
        for _ in range(s // 5):
            relogio[0] += 5
            r.volta()
    passar(60)
    assert r.situacao()["ok"] and len(cadastros) == 2 and cadastros[1].startswith("https://t1.")
    passar(120)
    no_ar[0], internet[0] = False, None  # a internet caiu: o túnel volta sozinho, não troca de endereço
    passar(3600)
    assert r.tunel.aberturas == 1 and "internet" in r.situacao()["texto"]
    no_ar[0], internet[0] = True, True
    passar(120)
    assert r.situacao()["ok"] and len(cadastros) == 2
    no_ar[0] = False  # só o endereço parou de responder
    passar(300)
    assert r.tunel.aberturas == 1
    passar(420)
    assert r.tunel.aberturas == 2 and cadastros[-1].startswith("https://t2.")
    r.tunel.vivo = False  # o programa do túnel fechou
    respostas.append(None)
    passar(60)
    assert r.tunel.aberturas == 3 and r.situacao()["ok"]


def test_rede_que_bloqueia_o_endereco_nao_derruba_o_robo(pasta, monkeypatch):
    (pasta / ".env").write_text(LIGADO, encoding="utf-8")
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


@pytest.mark.parametrize("codigo, saiu", [(204, True), (404, True), (503, False)])
def test_apaga_webhook_ao_mudar_de_computador(pasta, codigo, saiu):
    (pasta / ".env").write_text("ZAPI_INSTANCIA=C\nZAPI_WEBHOOK_ID=w\n", encoding="utf-8")
    cfg = {"ZAPI_INSTANCIA": "C", "ZAPI_SECRET_KEY": "S", "ZAPI_WEBHOOK_ID": "w"}
    assert robo.apagar_webhook(cfg, http(httpx.Response(codigo))) is saiu
    assert ("ZAPI_WEBHOOK_ID" in (pasta / ".env").read_text(encoding="utf-8")) is not saiu


def test_tunel_de_antes_e_aproveitado(pasta, monkeypatch):
    """Depois de uma atualização, o robô novo encontra o túnel aberto e não troca de endereço."""
    (pasta / ".env").write_text(LIGADO, encoding="utf-8")
    ligado, cadastros = [True], []

    def cloudflared(url, **k):
        if not ligado[0]:
            raise httpx.ConnectError("fechado")
        return httpx.Response(200, json={"hostname": "de-antes.trycloudflare.com"} if "quicktunnel" in url else {})
    monkeypatch.setattr(robo.httpx, "get", cloudflared)
    monkeypatch.setattr(robo.subprocess, "Popen", lambda *a, **k: pytest.fail("abriu outro túnel"))
    monkeypatch.setattr(ensaio, "cadastrar_webhook", lambda cfg, url: cadastros.append(url))
    r = robo.Robo({})
    r.volta()
    assert r.situacao()["ok"] and cadastros[0].startswith("https://de-antes.trycloudflare.com/whatsapp")
    ligado[0] = False
    r.tunel.conferir()
    assert not r.tunel.vivo and not r.tunel.pronto


def test_tunel_novo_so_vale_depois_de_ligado(pasta, monkeypatch):
    monkeypatch.setattr(robo, "WINDOWS", True)

    class Processo:
        def poll(self):
            return None

        def terminate(self):
            pass
    monkeypatch.setattr(robo.subprocess, "Popen", lambda args, **k: Processo())
    respostas = [httpx.ConnectError("abrindo"), {"hostname": ""}, 503, {"hostname": "a.trycloudflare.com"}, 503,
                 {"hostname": "a.trycloudflare.com"}, 200]

    def get(url, **k):
        r = respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return httpx.Response(r) if isinstance(r, int) else httpx.Response(200, json=r)
    monkeypatch.setattr(robo.httpx, "get", get)
    t = robo.Tunel()
    t.abrir()
    prontos = []
    for _ in range(4):
        t.conferir()
        prontos.append(t.pronto)
    assert prontos == [False, False, False, True] and t.url == "https://a.trycloudflare.com"
    t.conferir()  # ligado e com o processo na mão, não precisa perguntar mais
    assert not respostas
