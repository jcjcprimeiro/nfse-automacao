"""Z-API de mentira para testar a instalação inteira: guarda o webhook cadastrado e as mensagens enviadas.

    python tests/zapi_falsa.py 8790
GET /_estado mostra o que chegou.
"""
import json
import socket
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

ESTADO: dict = {"webhook": None, "mensagens": [], "cadastros": 0, "recusas": 0}


class Z(BaseHTTPRequestHandler):
    def _responder(self, codigo: int, corpo) -> None:
        dado = json.dumps(corpo).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(dado)))
        self.end_headers()
        self.wfile.write(dado)

    def do_GET(self):
        if self.path == "/_estado":
            return self._responder(200, ESTADO)
        if self.path == "/api/cnpj/v1/11222333000181":  # faz também o papel da consulta de CNPJ
            return self._responder(200, {"razao_social": "CLINICA DE TESTE LTDA", "codigo_municipio_ibge": 3550308,
                                         "municipio": "SAO PAULO", "uf": "SP", "opcao_pelo_simples": True,
                                         "cnae_fiscal_descricao": "Atividades de fisioterapia", "cep": "01001000",
                                         "descricao_tipo_de_logradouro": "PRACA", "logradouro": "DA SE", "numero": "1",
                                         "bairro": "SE"})
        if self.headers.get("Authorization") != "Bearer sk_teste_123":
            return self._responder(401, {"error": "invalid"})
        if self.path.endswith("/zapi/status"):
            return self._responder(200, {"connected": True})
        self._responder(200, [])

    def _gravar(self):
        corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "/webhooks" in self.path:
            try:  # a Z-API de verdade recusa endereço que ela ainda não encontra
                socket.getaddrinfo(urlsplit(corpo["url"]).hostname, 443)
            except OSError:
                ESTADO["recusas"] += 1
                return self._responder(400, {"error": "url must resolve only to public addresses"})
            ESTADO["webhook"], ESTADO["cadastros"] = corpo["url"], ESTADO["cadastros"] + 1
            return self._responder(201 if self.command == "POST" else 200, {"id": "wh1"})
        ESTADO["mensagens"].append(corpo)
        self._responder(200, {"messageId": "1"})

    def do_DELETE(self):
        ESTADO["webhook"] = None
        self.send_response(204)
        self.end_headers()

    do_POST = do_PATCH = _gravar

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1])), Z).serve_forever()
