from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pydantic import BaseModel, Field


class Status(str, Enum):
    aguardando = "aguardando_aprovacao"
    emitindo = "emitindo"
    emitida = "emitida"
    devolvida = "devolvida"
    erro = "erro"


class Prestador(BaseModel):
    cnpj: str
    razao_social: str
    municipio_ibge: str  # código IBGE de 7 dígitos
    regime: str = "simples_nacional"  # mei | simples_nacional | presumido | real
    aliquota_simples: Decimal | None = None  # alíquota efetiva do Simples, em %: a NFS-e Nacional exige de ME/EPP
    inscricao_municipal: str | None = None


class Servico(BaseModel):
    codigo_trib_nacional: str  # cTribNac, 6 dígitos (ex.: 170101)
    descricao: str
    aliquota_iss: Decimal  # em %


class Pedido(BaseModel):
    id: int | None = None
    prestador: Prestador
    tomador_documento: str
    tomador_nome: str
    tomador_email: str | None = None
    origem: str = "web"  # web | whatsapp | painel
    telefone_whatsapp: str | None = None  # para devolver a nota pela conversa
    servico: Servico
    valor: Decimal = Field(gt=0)
    competencia: date
    numero_dps: int | None = None
    serie_dps: str = "00001"
    status: Status = Status.aguardando
    criado_em: datetime = Field(default_factory=datetime.now)
    aprovado_por: str | None = None
    chave_acesso: str | None = None
    xml_nfse: str | None = None
    motivo: str | None = None
    teste: bool = False  # emitida em simulação ou produção restrita: sem valor fiscal
    ambiente: str | None = None  # onde foi emitida pelo sistema: simulado | producao_restrita | producao
    tem_pdf: bool = False
    aviso_falhou: bool = False  # a nota saiu, mas a mensagem ao cliente não foi entregue
