import os
import tempfile
from datetime import date
from decimal import Decimal

import pytest

os.environ["ENV_ARQUIVO"] = os.path.join(tempfile.mkdtemp(), ".env")  # o painel grava configuração: nunca na real

from app.modelos import Pedido, Prestador, Retencoes, Servico


@pytest.fixture
def pedido():
    return Pedido(
        prestador=Prestador(cnpj="12.345.678/0001-90", razao_social="Alfa Consultoria", municipio_ibge="5208707"),
        tomador_documento="45.987.321/0001-08",
        tomador_nome="Clínica Vida Plena Ltda",
        servico=Servico(codigo_trib_nacional="170101", descricao="Consultoria", aliquota_iss=Decimal("2")),
        valor=Decimal("4800"),
        competencia=date(2026, 12, 1),
        numero_dps=7,
        retencoes=Retencoes(iss=False),
    )
