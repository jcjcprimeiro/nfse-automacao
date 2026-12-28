"""Conversa com a Sefin Nacional, com as respostas imitadas."""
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
