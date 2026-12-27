"""Cliente da API da Sefin Nacional (NFS-e padrão nacional).

Envio: XML assinado -> GZip -> Base64, em JSON, por HTTPS com autenticação mútua (mTLS)
usando o mesmo certificado A1. Confira o nome do campo e as rotas no manual oficial
"Manual Contribuintes - Emissor Público API" em gov.br/nfse.
"""
import base64
import gzip
import json
import tempfile
from pathlib import Path

import httpx


def empacotar(xml_assinado: bytes) -> dict:
    return {"dpsXmlGZipB64": base64.b64encode(gzip.compress(xml_assinado)).decode()}


def desempacotar_nfse(resposta: dict) -> str | None:
    b64 = resposta.get("nfseXmlGZipB64")
    return gzip.decompress(base64.b64decode(b64)).decode() if b64 else None


class ClienteSefin:
    def __init__(self, url_base: str, chave_pem: bytes, cert_pem: bytes, timeout: float = 30):
        # O httpx só aceita o certificado em arquivo e o lê ao criar o cliente: depois disso a chave sai do disco.
        # Arquivo fechado antes da leitura, porque o Windows não deixa abrir de novo um que ainda está aberto.
        with tempfile.TemporaryDirectory() as pasta:
            arq = Path(pasta) / "a1.pem"
            arq.write_bytes(cert_pem + chave_pem)
            self.http = httpx.Client(base_url=url_base, cert=str(arq), timeout=timeout)

    def emitir(self, xml_assinado: bytes) -> dict:
        r = self.http.post("/nfse", json=empacotar(xml_assinado))
        corpo = r.json() if r.content else {}
        if r.status_code >= 400:
            raise ErroSefin(r.status_code, corpo)
        return {"chave": corpo.get("chaveAcesso"), "xml": desempacotar_nfse(corpo), "bruto": corpo}

    def consultar(self, chave: str) -> dict:
        r = self.http.get(f"/nfse/{chave}")
        r.raise_for_status()
        return r.json()

    def dps_existe(self, id_dps: str) -> bool:
        """Use antes de reenviar, para não duplicar a nota."""
        return self.http.head(f"/dps/{id_dps}").status_code == 200


class ErroSefin(Exception):
    def __init__(self, status: int, corpo: dict):
        self.status, self.corpo = status, corpo
        super().__init__(f"Sefin recusou ({status}): {json.dumps(corpo, ensure_ascii=False)[:500]}")
