"""Conversa com a Sefin Nacional, com as respostas imitadas."""
import re
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app import config
from app.sefin import ClienteSefin, ErroSefin


def cliente(responde):
    c = ClienteSefin.__new__(ClienteSefin)  # sem certificado: aqui só interessa o que vai e o que volta
    c.http = httpx.Client(base_url=config.URLS_SEFIN["producao"], transport=httpx.MockTransport(responde))
    return c


def test_enderecos_do_leiaute_novo():
    assert config.URLS_SEFIN == {"producao_restrita": "https://sefin.producaorestrita.nfse.gov.br/SefinNacional",
                                 "producao": "https://sefin.nfse.gov.br/v2"}


def test_procura_a_nota_so_com_os_42_numeros():
    vistos = []

    def responde(r):
        vistos.append(str(r.url))
        return httpx.Response(200, json={"chaveAcesso": "9" * 50})
    assert cliente(responde).chave_da_dps("DPS" + "1" * 42) == "9" * 50
    assert vistos == ["https://sefin.nfse.gov.br/v2/dps/" + "1" * 42]
    assert cliente(lambda r: httpx.Response(404)).chave_da_dps("DPS1") is None
    with pytest.raises(httpx.HTTPError):
        cliente(lambda r: httpx.Response(503, text="<html>fora do ar</html>")).chave_da_dps("DPS1")


@pytest.mark.parametrize("resposta", [httpx.Response(503, text="<html>"), httpx.Response(200, text="<html>"),
                                      httpx.Response(500, json={})])
def test_resposta_ilegivel_e_duvida_e_nao_recusa(resposta):
    with pytest.raises(httpx.HTTPError):  # quem chama guarda como "sem resposta" e confere antes de repetir
        cliente(lambda r: resposta).emitir(b"<DPS/>")


def test_recusa_vem_explicada():
    corpo = {"erros": [{"Codigo": "E0014", "Descricao": "Já existe"}]}
    with pytest.raises(ErroSefin, match="E0014 Já existe") as e:
        cliente(lambda r: httpx.Response(400, json=corpo)).emitir(b"<DPS/>")
    assert e.value.codigos == ["E0014"]


AGORA = datetime(2026, 12, 29, 10, 41, tzinfo=timezone.utc)  # 07:41 em Brasília


class Relogio(datetime):
    """O relógio do computador, 10 minutos adiantado."""
    @classmethod
    def now(cls, tz=None):
        return (AGORA + timedelta(minutes=10)).astimezone(tz)


@pytest.fixture
def emitir(pedido, monkeypatch):
    """Emite com um governo de mentira que responde os códigos de erro pedidos (None = aceita). Devolve o que recebeu."""
    from app import emissores, sefin

    from .test_assinatura import _cert_teste

    class Cofre:
        def carregar(self, cnpj):
            return _cert_teste()

    def rodar(*respostas, hora=AGORA, **corpo):
        vistos, fila = [], list(respostas)

        class Falsa:
            def __init__(self, *a):
                self.hora = hora

            def chave_da_dps(self, id_dps):
                return None

            def emitir(self, xml):
                vistos.append(xml.decode())
                if codigo := fila.pop(0):
                    raise ErroSefin(400, {"erros": [{"Codigo": codigo, "Descricao": "recusada"}], **corpo})
                return {"chave": "3" * 50, "xml": "<NFSe/>"}
        monkeypatch.setattr(sefin, "ClienteSefin", Falsa)
        monkeypatch.setattr(emissores, "conferir", lambda p: None)
        monkeypatch.setattr(emissores, "datetime", Relogio)
        emissor = emissores.EmissorNacional(config.Config("producao_restrita", False, None, None, ""), Cofre())
        if respostas[-1]:
            with pytest.raises(ErroSefin):
                emissor.emitir(pedido)
        else:
            assert emissor.emitir(pedido)["chave"] == "3" * 50
        assert not fila and len({re.search('Id="(DPS[0-9]+)"', x).group(1) for x in vistos}) == 1  # sempre o mesmo número
        return vistos
    return rodar


def horas(vistos):
    return [re.search("<dhEmi>(.*?)</dhEmi>", x).group(1) for x in vistos]


@pytest.mark.parametrize("respostas", [("E0714", None), ("E0714", "E0714"), ("E0653",)])
def test_assinatura_recusada_tenta_a_outra_forma(emitir, respostas):
    vistos = emitir(*respostas)
    assert ["rsa-sha256" in x for x in vistos] == [True, False][:len(respostas)]
    assert all("rsa-sha1" in x for x in vistos[1:]) and len({x.split("<Signature ")[0] for x in vistos}) == 1


def test_a_hora_da_nota_e_a_do_governo(emitir):
    assert horas(emitir(None)) == ["2026-12-29T07:39:00-03:00"]
    assert horas(emitir(None, hora=None)) == ["2026-12-29T07:49:00-03:00"]  # sem saber a dele, vale a do computador


def test_nota_do_futuro_volta_com_mais_folga(emitir):
    assert horas(emitir("E0008", None))[1] == "2026-12-29T07:26:00-03:00"
    processou = {"dataHoraProcessamento": "2026-12-29T07:30:00.1234567-03:00"}
    assert horas(emitir("E0008", "E0714", None, **processou))[1:] == ["2026-12-29T07:15:00-03:00"] * 2
    assert len(emitir("E0008", "E0008")) == 2  # e não fica tentando para sempre


def test_logo_depois_da_meia_noite_a_nota_nao_volta_para_ontem(emitir, pedido):
    pedido.competencia = date(2026, 12, 29)
    meia_noite = datetime(2026, 12, 29, 3, 1, tzinfo=timezone.utc)
    assert horas(emitir(None, hora=meia_noite)) == ["2026-12-29T00:00:00-03:00"]


def test_guarda_a_hora_do_governo():
    c = cliente(lambda r: httpx.Response(404, headers={"date": "Tue, 29 Dec 2026 10:41:00 GMT"}))
    c.chave_da_dps("DPS1")
    assert c.hora == AGORA
    c = cliente(lambda r: httpx.Response(404, headers={"date": "ontem"}))
    c.chave_da_dps("DPS1")
    assert c.hora is None
