"""Tabelas oficiais usadas na nota: serviços (código de tributação nacional e NBS) e municípios do IBGE.

Os arquivos ficam em app/tabelas_oficiais e vêm da documentação técnica da NFS-e (gov.br/nfse) e do IBGE.
"""
import json
import re
import unicodedata
from functools import cache
from pathlib import Path

PASTA = Path(__file__).parent / "tabelas_oficiais"
COMUNS = {"de", "da", "do", "das", "dos", "e", "em", "a", "o", "os", "as", "ou", "para", "por", "com", "servico", "servicos",
          "atividade", "atividades", "outras", "outros", "geral", "exceto", "nao", "especificadas", "anteriormente",
          "congeneres", "inclusive", "qualquer", "natureza", "prestacao"}


# O CNPJ fala em CNAE e a nota em LC 116: estas atividades comuns não têm palavra igual nas duas listas.
PARECIDOS = [
    (r"medica|medico", ["040101", "040303"]), (r"odonto", ["041201"]), (r"enferma", ["040601"]), (r"nutric", ["041001"]),
    (r"programas de computador|software|web design", ["010401", "010201", "010701"]),
    (r"tecnologia da informacao", ["010701", "010601"]), (r"hospedagem na internet|tratamento de dados", ["010301", "010302"]),
    (r"advocati", ["171401"]), (r"contabil", ["171901"]), (r"consultoria em gestao", ["170101"]), (r"apoio administrativo|escritorio", ["170202"]),
    (r"publicidade|marketing", ["170601"]), (r"arquitet", ["070104"]), (r"engenharia", ["070101"]),
    (r"construcao de edif|obras de", ["070202", "070201"]), (r"eletrica|hidraulica", ["070202"]),
    (r"limpeza", ["071002"]), (r"condicionamento fisico|esportes|danca", ["060401"]), (r"estetic|beleza", ["060201", "060101"]),
    (r"ensino|treinamento|cursos", ["080201"]), (r"manutencao|reparacao", ["140101"]), (r"cartazes|impress", ["130501"]),
    (r"fotograf", ["130301"]), (r"filmagem|audiovisual|video", ["130201", "130301"]), (r"corret.*imove|imobiliari", ["100501"]),
    (r"corret.*segur", ["100102"]), (r"representantes comerciais", ["100901"]), (r"transporte rodoviario|entrega", ["160201"]),
    (r"eventos", ["171001", "121301"]), (r"veterin", ["050101"]), (r"psicolog", ["041601"]), (r"vigilancia|seguranca", ["110201"]),
    (r"selecao e agenciamento de mao", ["170401"]), (r"mao.de.obra", ["170501"]), (r"traducao", ["170205"]),
]


def simples(txt: str) -> str:
    return unicodedata.normalize("NFD", txt).encode("ascii", "ignore").decode().lower()


@cache
def servicos() -> list[dict]:
    """[{"codigo": "040802", "nome": "Fisioterapia", "nbs": [["123019200", "Serviços de fisioterapia"]]}]"""
    return json.loads((PASTA / "servicos.json").read_text(encoding="utf-8"))


@cache
def _por_codigo() -> dict[str, dict]:
    return {s["codigo"]: s for s in servicos()}


def servico(codigo: str) -> dict | None:
    return _por_codigo().get(codigo)


@cache
def municipios() -> list[tuple[str, str]]:
    """[("3513009", "Cotia/SP")]"""
    return [tuple(m) for m in json.loads((PASTA / "municipios.json").read_text(encoding="utf-8"))]


@cache
def _cidades() -> dict[str, str]:
    return dict(municipios())


def cidade(ibge: str) -> str:
    return _cidades().get(ibge, "")


def ibge(nome: str, uf: str) -> str:
    alvo = simples(f"{nome}/{uf}")
    return next((c for c, n in municipios() if simples(n) == alvo), "")


def palavras(txt: str) -> set[str]:
    return {p[:7] for p in re.findall(r"[a-z]{3,}", simples(txt)) if p not in COMUNS}


def sugerir(atividades: list[str], limite: int = 4) -> list[str]:
    """Códigos de serviço parecidos com a atividade do CNPJ (CNAE). É só sugestão: quem confirma é a equipe."""
    notas: dict[str, float] = {}
    for peso, texto in zip((1.0, *[0.6] * len(atividades)), atividades):
        alvo = palavras(texto)
        for s in servicos():
            tem = palavras(s["nome"])
            if comum := len(alvo & tem):
                notas[s["codigo"]] = max(notas.get(s["codigo"], 0), peso * comum / (len(tem) + 0.2 * len(alvo)) ** 0.5)
        for padrao, codigos in PARECIDOS:
            if re.search(padrao, simples(texto)):
                for i, c in enumerate(codigos):
                    notas[c] = max(notas.get(c, 0), peso * (1 - 0.1 * i))
    return [c for c, n in sorted(notas.items(), key=lambda x: -x[1])[:limite] if n >= 0.55]
