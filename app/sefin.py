"""Cliente da API da Sefin Nacional (NFS-e padrão nacional).

Envio: XML assinado -> GZip -> Base64, em JSON, por HTTPS com autenticação mútua (mTLS)
usando o mesmo certificado A1. Confira o nome do campo e as rotas no manual oficial
"Manual Contribuintes - Emissor Público API" em gov.br/nfse.
"""
import base64
import gzip
import json
import logging
import tempfile
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx
from lxml import etree

from .dps import NS


log = logging.getLogger("nfse")


def empacotar(xml_assinado: bytes, campo: str = "dpsXmlGZipB64") -> dict:
    return {campo: base64.b64encode(gzip.compress(xml_assinado)).decode()}


def desempacotar_nfse(resposta: dict) -> str | None:
    b64 = resposta.get("nfseXmlGZipB64")
    return gzip.decompress(base64.b64decode(b64)).decode() if b64 else None


def achar_cancelamento(resposta, chave: str) -> str | None:
    """XML do evento de cancelamento desta nota, em qualquer campo: o manual não diz o nome dele na resposta."""
    if isinstance(resposta, (dict, list)):
        itens = resposta.values() if isinstance(resposta, dict) else resposta
        return next((xml for item in itens if (xml := achar_cancelamento(item, chave))), None)
    if not isinstance(resposta, str):
        return None
    try:
        xml = gzip.decompress(base64.b64decode(resposta)).decode() if resposta.startswith("H4sI") else resposta
        raiz = etree.fromstring(xml.encode(), etree.XMLParser(resolve_entities=False, no_network=True))
    except (ValueError, OSError, EOFError, etree.XMLSyntaxError):
        return None
    achou = raiz.tag == f"{{{NS}}}evento" and raiz.find(f".//{{{NS}}}e101101") is not None
    return xml if achou and raiz.findtext(f".//{{{NS}}}chNFSe") == chave else None


class ClienteSefin:
    hora: datetime | None = None  # a do relógio do governo, na última resposta

    def __init__(self, url_base: str, chave_pem: bytes, cert_pem: bytes, timeout: float = 30):
        # O httpx só aceita o certificado em arquivo e o lê ao criar o cliente: depois disso a chave sai do disco.
        # Arquivo fechado antes da leitura, porque o Windows não deixa abrir de novo um que ainda está aberto.
        with tempfile.TemporaryDirectory() as pasta:
            arq = Path(pasta) / "a1.pem"
            arq.write_bytes(cert_pem + chave_pem)
            self.http = httpx.Client(base_url=url_base, cert=str(arq), timeout=timeout)

    def emitir(self, xml_assinado: bytes) -> dict:
        r = self.http.post("/nfse", json=empacotar(xml_assinado))
        return self._ler(r)

    @staticmethod
    def _corpo(r: httpx.Response) -> dict:
        try:
            corpo = r.json() if r.content else {}
        except ValueError:  # página de erro no lugar da resposta: não dá para saber se passou
            r.raise_for_status()
            raise httpx.DecodingError("resposta ilegível")
        if r.status_code >= 500 and not (corpo.get("erros") or corpo.get("erro")):
            r.raise_for_status()
        if r.status_code >= 400:
            raise ErroSefin(r.status_code, corpo)
        return corpo

    def _ler(self, r: httpx.Response) -> dict:
        corpo = self._corpo(r)
        return {"chave": corpo.get("chaveAcesso"), "xml": desempacotar_nfse(corpo), "bruto": corpo}

    def consultar(self, chave: str) -> dict:
        return self._ler(self.http.get(f"/nfse/{chave}"))

    def chave_da_dps(self, id_dps: str) -> str | None:
        """Se esta DPS já virou nota, devolve a chave. Use antes de enviar, para não duplicar."""
        r = self.http.get(f"/dps/{id_dps.removeprefix('DPS')}")  # a consulta pede só os 42 números (E2400)
        self._anotar_hora(r)
        if r.status_code >= 500:
            r.raise_for_status()
        if r.status_code >= 400:  # não achou, ou não quis dizer: enviar é seguro, a Sefin recusa número repetido (E0014)
            return None
        return self._ler(r)["chave"]


    def _anotar_hora(self, r: httpx.Response) -> None:
        try:
            self.hora = parsedate_to_datetime(r.headers["date"])
        except (KeyError, ValueError):
            self.hora = None

    def cancelar(self, chave: str, xml_assinado: bytes) -> str:
        """Registra o cancelamento e devolve o XML do evento. Sem ele em mãos, não dá para dizer que cancelou."""
        r = self.http.post(f"/nfse/{chave}/eventos", json=empacotar(xml_assinado, "pedidoRegistroEventoXmlGZipB64"))
        log.info("Cancelamento: a Sefin respondeu %s %s", r.status_code, r.text[:300] if r.is_error else "")
        if not (evento := achar_cancelamento(self._corpo(r), chave)):
            log.warning("Cancelamento sem o evento na resposta: %s", r.text[:300])
            raise httpx.DecodingError("a resposta veio sem o evento")
        return evento

    def cancelamento(self, chave: str) -> str | None:
        """XML do cancelamento, se a nota já foi cancelada. Se o governo não souber dizer, None: pedir de novo não duplica."""
        r = self.http.get(f"/nfse/{chave}/eventos/101101/1")
        self._anotar_hora(r)
        try:
            return achar_cancelamento(r.json(), chave) if r.is_success else None
        except ValueError:
            return None


class ErroSefin(Exception):
    def __init__(self, status: int, corpo: dict):
        self.status, self.corpo = status, corpo
        erros = corpo.get("erros") or corpo.get("erro") or []
        erros = erros if isinstance(erros, list) else [erros]
        textos = [" ".join(str(e.get(k) or e.get(k.lower()) or "") for k in ("Codigo", "Descricao", "Complemento")).strip()
                  for e in erros if isinstance(e, dict)]
        try:  # quando a Sefin processou, no relógio dela
            hora = datetime.fromisoformat(str(corpo.get("dataHoraProcessamento")))
            self.hora = hora if hora.tzinfo else hora.replace(tzinfo=timezone(timedelta(hours=-3)))
        except ValueError:
            self.hora = None
        self.codigos = [str(e.get("Codigo") or e.get("codigo") or "") for e in erros if isinstance(e, dict)]
        texto = "; ".join(t for t in textos if t) or json.dumps(corpo, ensure_ascii=False)
        super().__init__(f"A NFS-e Nacional recusou ({status}): {texto[:500]}")
