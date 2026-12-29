"""Canais de envio de WhatsApp. O fluxo usa só a interface Canal; trocar de
fornecedor é trocar a classe.

- CloudAPI: API oficial da Meta. Única que abre o formulário nativo (WhatsApp Flows).
- N8N: o n8n recebe e envia as mensagens; o sistema só cuida do pedido e da nota.
- ZApi e Twilio: alternativas. Sem Flows, mandam o link do formulário web.
"""
import json
import os
import uuid
from abc import ABC, abstractmethod

import httpx


class Canal(ABC):
    suporta_flow = False

    @abstractmethod
    def enviar_texto(self, para: str, texto: str) -> None: ...

    @abstractmethod
    def enviar_documento(self, para: str, nome: str, conteudo: bytes, mime: str, legenda: str = "") -> None: ...

    def enviar_formulario(self, para: str, empresas: list[dict], servicos: list[dict]) -> None:
        url = os.getenv("URL_FORMULARIO_WEB", "")
        self.enviar_texto(para, f"Preencha o pedido de nota neste link: {url}")


class CloudAPI(Canal):
    suporta_flow = True

    def __init__(self, http: httpx.Client | None = None):
        versao = os.getenv("WHATSAPP_API_VERSAO", "v23.0")
        self.phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
        self.flow_id = os.getenv("WHATSAPP_FLOW_ID", "")
        self.http = http or httpx.Client(
            base_url=f"https://graph.facebook.com/{versao}",
            headers={"Authorization": f"Bearer {os.getenv('WHATSAPP_TOKEN', '')}"},
            timeout=30,
        )

    def _enviar(self, corpo: dict) -> dict:
        r = self.http.post(f"/{self.phone_id}/messages", json={"messaging_product": "whatsapp", **corpo})
        r.raise_for_status()
        return r.json()

    def enviar_texto(self, para, texto):
        self._enviar({"to": para, "type": "text", "text": {"body": texto}})

    def enviar_formulario(self, para, empresas, servicos):
        self._enviar({
            "to": para,
            "type": "interactive",
            "interactive": {
                "type": "flow",
                "body": {"text": "Toque no botão e preencha os dados da nota. Leva menos de um minuto."},
                "action": {
                    "name": "flow",
                    "parameters": {
                        "flow_message_version": "3",
                        "flow_id": self.flow_id,
                        "flow_token": uuid.uuid4().hex,
                        "flow_cta": "Preencher pedido",
                        "flow_action": "navigate",
                        "flow_action_payload": {"screen": "PEDIDO", "data": {"empresas": empresas, "servicos": servicos}},
                    },
                },
            },
        })

    def enviar_documento(self, para, nome, conteudo, mime, legenda=""):
        up = self.http.post(
            f"/{self.phone_id}/media",
            data={"messaging_product": "whatsapp", "type": mime},
            files={"file": (nome, conteudo, mime)},
        )
        up.raise_for_status()
        self._enviar({"to": para, "type": "document",
                      "document": {"id": up.json()["id"], "filename": nome, "caption": legenda}})


class ZApi(Canal):
    """Z-API (fornecedor brasileiro, conecta um número comum via QR Code).
    Não é a API oficial da Meta: há risco de bloqueio do número. Use só como plano B."""

    def __init__(self, http: httpx.Client | None = None):
        inst, tok = os.getenv("ZAPI_INSTANCIA", ""), os.getenv("ZAPI_TOKEN", "")
        # Contas novas (Z-API Omni) usam outro endereço e a Secret Key no lugar do Client-Token.
        if secreta := os.getenv("ZAPI_SECRET_KEY", ""):
            base = os.getenv("ZAPI_URL_ENVIO") or "https://zapi.omni.z-api.io"
            base, cab = f"{base}/channels", {"Authorization": f"Bearer {secreta}"}
        else:
            base, cab = "https://api.z-api.io/instances", {"Client-Token": os.getenv("ZAPI_CLIENT_TOKEN", "")}
        self.http = http or httpx.Client(base_url=f"{base}/{inst}/token/{tok}", headers=cab, timeout=30)

    def enviar_texto(self, para, texto):
        self.http.post("/send-text", json={"phone": para, "message": texto}).raise_for_status()

    def enviar_documento(self, para, nome, conteudo, mime, legenda=""):
        import base64
        ext = nome.rsplit(".", 1)[-1]
        b64 = f"data:{mime};base64,{base64.b64encode(conteudo).decode()}"
        self.http.post(f"/send-document/{ext}", json={"phone": para, "document": b64, "fileName": nome,
                                                      "caption": legenda}).raise_for_status()


class Twilio(Canal):
    """Twilio WhatsApp. Documentos precisam de URL pública: hospedar o arquivo antes."""

    def __init__(self, http: httpx.Client | None = None):
        self.sid = os.getenv("TWILIO_ACCOUNT_SID", "")
        self.numero = os.getenv("TWILIO_NUMERO", "")
        self.http = http or httpx.Client(base_url="https://api.twilio.com/2010-04-01",
                                         auth=(self.sid, os.getenv("TWILIO_AUTH_TOKEN", "")), timeout=30)

    def enviar_texto(self, para, texto):
        self.http.post(f"/Accounts/{self.sid}/Messages.json",
                       data={"From": f"whatsapp:{self.numero}", "To": f"whatsapp:+{para}", "Body": texto}).raise_for_status()

    def enviar_documento(self, para, nome, conteudo, mime, legenda=""):
        raise NotImplementedError("Twilio exige MediaUrl pública: publicar o arquivo e enviar o link")


class N8N(Canal):
    """Envia pelo n8n: o sistema chama um webhook do n8n e o n8n manda pelo WhatsApp.

    Corpo enviado (JSON), com o cabeçalho X-N8N-Token:
      {"tipo": "texto", "para": "55...", "texto": "..."}
      {"tipo": "documento", "para": "55...", "nome": "NFS-e-1.xml", "mime": "text/xml",
       "conteudo_base64": "...", "legenda": "..."}
    """

    def __init__(self, http: httpx.Client | None = None):
        self.url = os.getenv("N8N_URL_ENVIO", "")
        self.http = http or httpx.Client(headers={"X-N8N-Token": os.getenv("N8N_TOKEN", "")}, timeout=30)

    def _post(self, corpo: dict) -> None:
        self.http.post(self.url, json=corpo).raise_for_status()

    def enviar_texto(self, para, texto):
        self._post({"tipo": "texto", "para": para, "texto": texto})

    def enviar_documento(self, para, nome, conteudo, mime, legenda=""):
        import base64
        self._post({"tipo": "documento", "para": para, "nome": nome, "mime": mime,
                    "conteudo_base64": base64.b64encode(conteudo).decode(), "legenda": legenda})


class CanalMemoria(Canal):
    """Guarda as mensagens em vez de enviar. Para testes e modo simulado."""
    suporta_flow = True

    def __init__(self):
        self.enviadas: list[tuple] = []

    def enviar_texto(self, para, texto):
        self.enviadas.append(("texto", para, texto))

    def enviar_formulario(self, para, empresas, servicos):
        self.enviadas.append(("formulario", para, json.dumps({"empresas": empresas, "servicos": servicos})))

    def enviar_documento(self, para, nome, conteudo, mime, legenda=""):
        self.enviadas.append(("documento", para, nome))


def criar_canal() -> Canal:
    return {"cloud": CloudAPI, "zapi": ZApi, "twilio": Twilio, "n8n": N8N, "memoria": CanalMemoria}[
        os.getenv("WHATSAPP_CANAL", "memoria")]()
