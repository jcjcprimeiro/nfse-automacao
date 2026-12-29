from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pydantic import BaseModel, Field


class Status(str, Enum):
    aguardando = "aguardando_aprovacao"
    emitindo = "emitindo"
    emitida = "emitida"
    devolvida = "devolvida"
    cancelada = "cancelada"
    erro = "erro"


class ServicoCliente(BaseModel):
    """Serviço que a empresa presta. O primeiro da lista já vem escolhido na nota."""
    codigo: str  # cTribNac, 6 dígitos
    nome: str
    nbs: str = ""  # Nomenclatura Brasileira de Serviços, 9 dígitos


class Endereco(BaseModel):
    cep: str
    municipio_ibge: str
    cidade: str = ""  # só para mostrar na tela
    logradouro: str
    numero: str
    complemento: str = ""
    bairro: str


class Prestador(BaseModel):
    cnpj: str
    razao_social: str
    municipio_ibge: str  # código IBGE de 7 dígitos
    regime: str = "simples_nacional"  # mei | simples_nacional | presumido | real
    aliquota_simples: Decimal | None = None  # alíquota efetiva do Simples, em %: a NFS-e Nacional exige de ME/EPP
    inscricao_municipal: str | None = None
    cidade: str = ""  # só para mostrar na tela
    servicos: list[ServicoCliente] = []
    enviar_xml: bool = False  # além do PDF, manda o XML no WhatsApp: só interessa a quem usa sistema


class Servico(BaseModel):
    codigo_trib_nacional: str  # cTribNac, 6 dígitos (ex.: 170101). Vazio = a equipe ainda vai escolher
    descricao: str  # o texto que sai na nota
    aliquota_iss: Decimal = Decimal(0)  # em %
    nome: str = ""
    nbs: str = ""


class Retencoes(BaseModel):
    """Valores em R$ que quem recebe a nota retém. A alíquota do ISS só vai na nota quando ele é retido."""
    iss: bool = False
    aliquota_iss: Decimal | None = None
    inss: Decimal | None = None
    irrf: Decimal | None = None
    contribuicoes: Decimal | None = None  # PIS, COFINS e CSLL somados


class Cancelamento(BaseModel):
    codigo: str  # 1 erro na emissão, 2 serviço não prestado, 9 outros
    justificativa: str
    por: str
    em: datetime = Field(default_factory=datetime.now)
    no_portal: bool = False  # a equipe cancelou no Emissor Nacional e só marcou aqui
    xml: str | None = None  # o evento que o governo devolveu


class Pedido(BaseModel):
    id: int | None = None
    prestador: Prestador
    tomador_documento: str
    tomador_nome: str
    tomador_email: str | None = None
    tomador_telefone: str | None = None
    tomador_im: str | None = None
    tomador_endereco: Endereco | None = None
    origem: str = "web"  # web | whatsapp | painel
    telefone_whatsapp: str | None = None  # para devolver a nota pela conversa
    servico: Servico
    municipio_prestacao: str | None = None  # IBGE de onde o serviço foi prestado; vazio = município de quem emite
    cidade_prestacao: str = ""
    valor: Decimal = Field(gt=0)
    desconto_incondicionado: Decimal | None = None
    desconto_condicionado: Decimal | None = None
    retencoes: Retencoes = Retencoes()
    info_complementar: str = ""
    documento_tecnico: str = ""  # ART, RRT, DRT
    documento_referencia: str = ""
    pedido_compra: str = ""
    competencia: date
    numero_dps: int | None = None
    serie_dps: str = "00001"
    status: Status = Status.aguardando
    criado_em: datetime = Field(default_factory=datetime.now)
    aprovado_por: str | None = None
    chave_acesso: str | None = None
    xml_nfse: str | None = None
    motivo: str | None = None
    sem_resposta: bool = False  # o envio caiu no meio e a nota pode ter saído: não dá para corrigir antes de tentar de novo
    teste: bool = False  # emitida em simulação ou produção restrita: sem valor fiscal
    ambiente: str | None = None  # onde foi emitida pelo sistema: simulado | producao_restrita | producao
    tem_pdf: bool = False
    cancelamento: Cancelamento | None = None
    aviso_falhou: bool = False  # a nota saiu, mas a mensagem ao cliente não foi entregue
