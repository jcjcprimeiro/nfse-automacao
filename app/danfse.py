"""PDF da nota (DANFSe v2.1), montado a partir do XML que o governo devolve.

O governo desligou o serviço que gerava o PDF em 03/08/2026: cada sistema monta o seu, no modelo oficial da
Nota Técnica SE/CGNFS-e nº 008, versão 1.03.01, de 15/12/2026 (gov.br/nfse > Biblioteca > Documentação técnica).
Só entra o que está no XML. Medidas em centímetros, contadas do alto da folha, como na nota técnica.
"""
import os
from datetime import datetime
from decimal import Decimal
from functools import cache
from io import BytesIO
from pathlib import Path

from lxml import etree
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.pdfgen.canvas import Canvas

from . import tabelas
from .dps import NS

CONSULTA = "https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave="
LOGO = tabelas.PASTA / "logo-nfse.png"
COLUNAS = (0.30, 5.41, 10.51, 15.62)
FIM = 29.35  # onde acaba o último bloco
LINHA, ENTRE = 0.645, 0.29  # altura de uma linha de campos e de uma linha de texto corrido

EMITENTE = {"1": "Prestador", "2": "Tomador", "3": "Intermediário"}
SITUACAO = {"100": "NFS-e Gerada", "102": "NFS-e de Decisão Judicial", "103": "NFS-e Avulsa", "107": "NFS-e MEI"}
FINALIDADE = {"0": "NFS-e regular"}
SIMPLES = {"1": "Não Optante", "2": "Optante - Microempreendedor Individual (MEI)",
           "3": "Optante - Microempresa ou Empresa de Pequeno Porte (ME/EPP)"}
APURACAO = {"1": "Regime de apuração dos tributos federais e municipal pelo SN",
            "2": "Regime de apuração dos tributos federais pelo SN e ISSQN por fora do SN conforme respectiva legislação municipal",
            "3": "Regime de apuração dos tributos federais e municipal por fora do SN conforme respectivas legislações"}
TRIBUTACAO = {"1": "Operação Tributável", "2": "Imunidade", "3": "Exportação de Serviço", "4": "Não Incidência"}
RETENCAO = {"1": "Não Retido", "2": "Retido pelo Tomador", "3": "Retido pelo Intermediário"}
ESPECIAL = {"0": "Nenhum", "1": "Ato Cooperado (Cooperativa)", "2": "Estimativa", "3": "Microempresa Municipal",
            "4": "Notário ou Registrador", "5": "Profissional Autônomo", "6": "Sociedade de Profissionais", "9": "Outros"}
IMUNIDADE = {"0": "Imunidade (tipo não informado na nota de origem)", "1": "Patrimônio, renda ou serviços, uns dos outros",
             "2": "Templos de qualquer culto", "3": "Patrimônio, renda ou serviços dos partidos políticos, sindicatos, educação",
             "4": "Livros, jornais, periódicos e o papel destinado a sua impressão", "5": "Fonogramas e videofonogramas musicais"}
SUSPENSAO = {"1": "Exigibilidade Suspensa por Decisão Judicial", "2": "Exigibilidade Suspensa por Processo Administrativo"}
BENEFICIO = {"1": "Isenção", "2": "Redução da BC em percentual", "3": "Redução da BC em R$", "4": "Alíquota Diferenciada"}
PIS_COFINS = {"0": "PIS/COFINS/CSLL Não Retidos", "1": "PIS/COFINS Retidos", "2": "PIS/COFINS Não Retidos",
              "3": "PIS/COFINS/CSLL Retidos", "4": "PIS/COFINS Retidos, CSLL Não Retido", "5": "PIS Retido, COFINS/CSLL Não Retido",
              "6": "COFINS Retido, PIS/CSLL Não Retido", "7": "PIS Não Retido, COFINS/CSLL Retidos",
              "8": "PIS/COFINS Não Retidos, CSLL Retido", "9": "COFINS Não Retido, PIS/CSLL Retidos"}


@cache
def fontes() -> tuple[str, str, str]:
    """(título, título em negrito, conteúdo). A nota técnica pede Arial e Microsoft Sans Serif, que já vêm no Windows
    e no Mac. Sem elas, vale a Helvetica do próprio PDF, que ocupa o mesmo espaço da Arial."""
    pastas = [Path(os.getenv("WINDIR", r"C:\Windows")) / "Fonts", Path("/System/Library/Fonts/Supplemental")]
    nomes = []
    for nome, arquivos, reserva in (("Arial", ("arial.ttf", "Arial.ttf"), "Helvetica"),
                                    ("Arial-Bold", ("arialbd.ttf", "Arial Bold.ttf"), "Helvetica-Bold"),
                                    ("MS-Sans", ("micross.ttf", "Microsoft Sans Serif.ttf"), "Helvetica")):
        arq = next((p / a for p in pastas for a in arquivos if (p / a).is_file()), None)
        try:
            pdfmetrics.registerFont(TTFont(nome, str(arq)) if arq else pdfmetrics.Font(nome, reserva, "WinAnsiEncoding"))
            nomes.append(nome)
        except (TTFError, OSError):
            nomes.append(reserva)
    return tuple(nomes)


def reais(v) -> str:
    if v in (None, ""):
        return "-"
    return "R$ " + f"{Decimal(v):,.2f}".translate(str.maketrans(",.", ".,"))


def pct(v) -> str:
    return "-" if v in (None, "") else f"{Decimal(v):.2f}%".replace(".", ",")


def soma(*valores) -> Decimal | None:
    tem = [Decimal(v) for v in valores if v]
    return sum(tem) if tem else None


def documento(v: str) -> str:
    if len(v) == 14:
        return f"{v[:2]}.{v[2:5]}.{v[5:8]}/{v[8:12]}-{v[12:]}"
    return f"{v[:3]}.{v[3:6]}.{v[6:9]}-{v[9:]}" if len(v) == 11 and v.isdigit() else v


def telefone(v: str) -> str:
    return f"({v[:2]}) {v[2:-4]}-{v[-4:]}" if v.isdigit() and len(v) in (10, 11) else v


def dia(v: str, hora: bool = False) -> str:
    return datetime.fromisoformat(v).strftime("%d/%m/%Y %H:%M:%S" if hora else "%d/%m/%Y") if v else "-"


def junta(*partes, por: str = " / ") -> str:
    return por.join(p for p in partes if p)


class Nota:
    """Leitura do XML: nota("DPS/infDPS/serv/cServ/cNBS") devolve o texto, ou "" quando o campo não veio."""

    def __init__(self, xml: str | bytes):
        raiz = etree.fromstring(xml.encode() if isinstance(xml, str) else xml,
                                etree.XMLParser(resolve_entities=False, no_network=True))
        if raiz.tag != f"{{{NS}}}NFSe":
            raise ValueError("Esse XML não é de uma NFS-e autorizada.")
        self.inf = raiz.find(f"{{{NS}}}infNFSe")
        self.chave = self.inf.get("Id", "").removeprefix("NFS")

    def no(self, caminho: str):
        return self.inf.find("/".join(f"{{{NS}}}{p}" for p in caminho.split("/")))

    def __call__(self, caminho: str) -> str:
        no = self.no(caminho)
        return (no.text or "").strip() if no is not None else ""

    def dps(self, caminho: str) -> str:
        return self(f"DPS/infDPS/{caminho}")

    def pessoa(self, quem: str) -> dict | None:
        """Prestador, tomador, destinatário ou intermediário. O prestador vem sem nome na DPS: valem os dados do emitente."""
        base = f"DPS/infDPS/{quem}"
        if self.no(base) is None:
            return None
        v = {k: self(f"{base}/{k}") for k in ("CNPJ", "CPF", "NIF", "IM", "xNome", "fone", "email")}
        nac, ext, rua = f"{base}/end/endNac", f"{base}/end/endExt", f"{base}/end"
        if quem == "prest" and self.dps("tpEmit") == "1":
            v = {k: x or self(f"emit/{k}") for k, x in v.items()}
            if self.no(rua) is None:
                nac = rua = "emit/enderNac"
        mun, cep = self(f"{nac}/cMun"), self(f"{nac}/CEP")
        cep = cep and cep.zfill(8)  # o governo devolve o do emitente sem o zero da frente
        cidade = tabelas.cidade(mun).replace("/", " / ") or junta(self(f"{ext}/xCidade"), self(f"{ext}/xEstProvReg"), self(f"{ext}/cPais"))
        fora = self.no(ext) is not None  # número fiscal e telefone de outro país não seguem o nosso formato
        return {"documento": documento(v["CNPJ"] or v["CPF"]) or v["NIF"], "im": v["IM"],
                "fone": f"+{v['fone']}" if fora and v["fone"] else telefone(v["fone"]),
                "nome": v["xNome"], "email": v["email"], "cidade": cidade,
                "ibge_cep": junta(mun, f"{cep[:2]}.{cep[2:5]}-{cep[5:]}" if cep else self(f"{ext}/cEndPost")),
                "endereco": junta(*(self(f"{rua}/{k}") for k in ("xLgr", "nro", "xCpl", "xBairro")), por=", ")}


class Folha:
    def __init__(self, canvas: Canvas):
        self.c, self.y = canvas, 0.0
        self.titulo, self.negrito, self.texto = fontes()

    def escreve(self, x: float, y: float, txt: str, fonte: str, tam: float, largura: float = 0, centro: bool = False) -> None:
        """y é a linha de base. Com largura, o que não couber vira reticências."""
        cabe = lambda t: pdfmetrics.stringWidth(t, fonte, tam) <= largura * cm
        if largura and not cabe(txt):
            while txt and not cabe(txt + "..."):
                txt = txt[:-1]
            txt = txt.rstrip() + "..."
        self.c.setFont(fonte, tam)
        (self.c.drawCentredString if centro else self.c.drawString)(x * cm, A4[1] - y * cm, txt)

    def fundo(self, x: float, y: float, largura: float, altura: float) -> None:
        self.c.setFillGray(0.95)
        self.c.rect(x * cm, A4[1] - (y + altura) * cm, largura * cm, altura * cm, stroke=0, fill=1)
        self.c.setFillGray(0)

    def marca_dagua(self, txt: str) -> None:
        """Na diagonal, em Arial e cinza de 35%, atrás do texto (item 2.5 da nota técnica, que pede pelo menos 50 pontos)."""
        self.c.saveState()
        self.c.setFillColorCMYK(0, 0, 0, 0.35)
        self.c.setFont(self.titulo, 80)
        self.c.translate(A4[0] / 2, A4[1] / 2)
        self.c.rotate(50)
        self.c.drawCentredString(0, -28, txt)
        self.c.restoreState()

    def divisoria(self) -> None:
        self.c.setLineWidth(0.5)
        self.c.line(COLUNAS[0] * cm, A4[1] - self.y * cm, 20.70 * cm, A4[1] - self.y * cm)

    def campos(self, *campos: tuple, titulo: str = "", altura: float = LINHA, rotulo: float = 6) -> None:
        """Uma linha de campos: (coluna, quantas colunas ocupa, título, conteúdo). Com título, começa um bloco novo."""
        if titulo:
            self.fundo(COLUNAS[0], self.y, 5.09, altura)
            self.divisoria()
            self.escreve(COLUNAS[0] + 0.19, self.y + 0.27, titulo, self.negrito, 7, 4.85)
        for coluna, ocupa, nome, valor in campos:
            x, largura = COLUNAS[coluna] + 0.19, ocupa * 5.107 - 0.25
            self.escreve(x, self.y + 0.24, nome, self.negrito, rotulo, largura)
            self.escreve(x, self.y + 0.53, " ".join(str(valor or "-").split()), self.texto, 7, largura)
        self.y += altura

    def aviso(self, txt: str) -> None:
        self.divisoria()
        self.escreve(10.5, self.y + 0.24, txt, self.texto, 7, centro=True)
        self.y += 0.34

    def quebra(self, txt: str) -> list[str]:
        return [linha for p in txt.splitlines() for linha in simpleSplit(p, self.texto, 7, 20.0 * cm) or [""]]

    def corrido(self, linhas: list[str]) -> None:
        for linha in linhas:
            self.escreve(COLUNAS[0] + 0.19, self.y + 0.22, linha, self.texto, 7, 20.05)
            self.y += ENTRE


def _corta(linhas: list[str], limite: int) -> list[str]:
    limite = max(limite, 1)
    return linhas if len(linhas) <= limite else [*linhas[:limite - 1], linhas[limite - 1] + " ..."]


def _cabecalho(f: Folha, n: Nota) -> None:
    f.fundo(0.30, 0.30, 20.40, 1.16)
    f.c.drawImage(str(LOGO), 0.49 * cm, A4[1] - 1.28 * cm, 4.0 * cm, 0.80 * cm, mask="auto")
    f.escreve(10.5, 0.66, "DANFSe v2.1", f.negrito, 9, centro=True)
    f.escreve(10.5, 1.01, "Documento Auxiliar da NFS-e", f.negrito, 9, centro=True)
    if n.dps("tpAmb") == "2":
        f.c.setFillColorRGB(1, 0, 0)
        f.escreve(10.5, 1.36, "NFS-e SEM VALIDADE JURÍDICA", f.negrito, 9, centro=True)
        f.c.setFillGray(0)
    if not n.dps("serv/cServ/cTribNac").startswith("99"):
        f.escreve(15.75, 0.66, "Município: " + junta(n("xLocEmi"), n("emit/enderNac/UF")), f.texto, 8, 4.85)
    f.escreve(15.75, 1.10, "Ambiente Gerador: " + {"1": "Prefeitura", "2": "Sistema Nacional da NFS-e"}.get(n("ambGer"), "-"), f.texto, 6, 4.85)
    f.escreve(15.75, 1.36, "Tipo de Ambiente: " + {"1": "Produção", "2": "Homologação"}.get(n.dps("tpAmb"), "-"), f.texto, 6, 4.85)


def _identificacao(f: Folha, n: Nota) -> None:
    f.y = 1.48
    f.divisoria()
    f.campos((0, 3, "CHAVE DE ACESSO DA NFS-e", n.chave), altura=0.77, rotulo=7)
    f.campos((0, 1, "NÚMERO DA NFS-e", n("nNFSe")), (1, 1, "COMPETÊNCIA DA NFS-e", dia(n.dps("dCompet"))),
             (2, 1, "DATA E HORA DA EMISSÃO DA NFS-e", dia(n("dhProc"), hora=True)), altura=0.69, rotulo=7)
    f.campos((0, 1, "NÚMERO DA DPS", n.dps("nDPS")), (1, 1, "SÉRIE DA DPS", n.dps("serie")),
             (2, 1, "DATA E HORA DA EMISSÃO DA DPS", dia(n.dps("dhEmi"), hora=True)), altura=0.69, rotulo=7)
    f.fundo(0.30, f.y, 5.09, 0.69)
    f.campos((0, 1, "EMITENTE DA NFS-e", EMITENTE.get(n.dps("tpEmit"))),
             (1, 1, "SITUAÇÃO DA NFS-e", SITUACAO.get(n("cStat"), n("cStat"))),
             (2, 1, "FINALIDADE", FINALIDADE.get(n.dps("finNFSe"), n.dps("finNFSe"))), altura=0.69, rotulo=7)
    lado = 1.60 * cm
    qr = QrCodeWidget(CONSULTA + n.chave, barLevel="L", barBorder=0, barWidth=lado, barHeight=lado)
    desenho = Drawing(lado, lado)
    desenho.add(qr)
    renderPDF.draw(desenho, f.c, 17.44 * cm, A4[1] - 1.63 * cm - lado)
    for i, linha in enumerate(("A autenticidade desta NFS-e pode ser verificada", "pela leitura deste código QR ou pela consulta da",
                               "chave de acesso no portal nacional da NFS-e")):
        f.escreve(15.80, 3.50 + i * 0.25, linha, f.texto, 6, 4.80)


def _pessoa(f: Folha, titulo: str, p: dict, im: bool = True) -> None:
    f.campos((1, 1, "CNPJ / CPF / NIF", p["documento"]), *([(2, 1, "Indicador Municipal (Inscrição)", p["im"])] if im else []),
             (3, 1, "Telefone", p["fone"]), titulo=titulo)
    f.campos((0, 2, "Nome / Nome Empresarial", p["nome"]), (2, 1, "Município / Sigla UF", p["cidade"]),
             (3, 1, "Código IBGE / CEP", p["ibge_cep"]))
    f.campos((0, 2, "Endereço", p["endereco"]), (2, 2, "E-mail", p["email"]))


def _pessoas(f: Folha, n: Nota) -> None:
    f.y = 4.34
    _pessoa(f, "PRESTADOR / FORNECEDOR", n.pessoa("prest"))
    f.campos((0, 1, "Simples Nacional na Data de Competência", SIMPLES.get(n.dps("prest/regTrib/opSimpNac"))),
             (1, 2, "Regime de Apuração Tributária pelo SN", APURACAO.get(n.dps("prest/regTrib/regApTribSN"))),
             (3, 1, "Reg. Apur. Tributária pelo SN para IBS/CBS", n.dps("prest/regTrib/regApIBSCBSSN")))
    toma, dest, interm = n.pessoa("toma"), n.pessoa("dest"), n.pessoa("interm")
    if toma:
        _pessoa(f, "TOMADOR / ADQUIRENTE", toma)
    else:
        f.aviso("TOMADOR/ADQUIRENTE DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")
    if dest:
        _pessoa(f, "DESTINATÁRIO DA OPERAÇÃO", dest, im=False)
    elif toma and n.dps("indDest") == "0":
        f.aviso("O DESTINATÁRIO É O PRÓPRIO TOMADOR/ADQUIRENTE DA OPERAÇÃO")
    else:
        f.aviso("DESTINATÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")
    if interm:
        _pessoa(f, "INTERMEDIÁRIO DA OPERAÇÃO", interm)
    else:
        f.aviso("INTERMEDIÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")


def _servico(f: Folha, n: Nota) -> None:
    s = "serv/cServ/"
    trib, nbs, pais = n.dps(s + "cTribNac"), n.dps(s + "cNBS"), n.dps("serv/locPrest/cPaisPrestacao")
    uf = tabelas.cidade(n.dps("serv/locPrest/cLocPrestacao")).rpartition("/")[2]
    f.campos((1, 1, "Código de Tributação Nacional / Municipal", junta(".".join((trib[:2], trib[2:4], trib[4:])), n.dps(s + "cTribMun"))),
             (2, 1, "Código da NBS", f"{nbs[0]}.{nbs[1:5]}.{nbs[5:7]}.{nbs[7:]}" if len(nbs) == 9 else nbs),
             (3, 1, "Local da Prestação / Sigla UF / País", junta(n("xLocPrestacao"), uf, pais or "BR")), titulo="SERVIÇO PRESTADO")
    f.corrido(_corta(f.quebra(" ".join((n("xTribMun") or n("xTribNac")).split())), 1))
    f.y += 0.09
    if atividade := n.dps(s + "cAtvSN"):
        f.campos((0, 4, "Código da Atividade do Simples Nacional", atividade))


def _issqn(f: Folha, n: Nota) -> None:
    v, t, r = "valores/", "valores/trib/tribMun/", "prest/regTrib/regEspTrib"
    if n.dps(t + "tribISSQN") == "4":
        return f.aviso("TRIBUTAÇÃO MUNICIPAL (ISSQN) - OPERAÇÃO NÃO SUJEITA AO ISSQN")
    uf = tabelas.cidade(n("cLocIncid")).rpartition("/")[2]
    f.campos((1, 1, "Tipo de Tributação do ISSQN", TRIBUTACAO.get(n.dps(t + "tribISSQN"))),
             (2, 2, "Município / Sigla UF / País de Incidência do ISSQN",
              junta(n("xLocIncid"), uf, n.dps(t + "cPaisResult") or ("BR" if uf else ""))), titulo="TRIBUTAÇÃO MUNICIPAL (ISSQN)")
    suspenso = n.dps(t + "exigSusp/tpSusp")
    if n.dps(r) or n.dps(t + "tpImunidade") or suspenso:
        f.campos((0, 1, "Regime Especial de Tributação do ISSQN", ESPECIAL.get(n.dps(r))),
                 (1, 1, "Tipo de Imunidade do ISSQN", IMUNIDADE.get(n.dps(t + "tpImunidade"))),
                 (2, 1, "Suspensão da Exigibilidade do ISSQN", SUSPENSAO.get(suspenso)),
                 (3, 1, "Número Processo Suspensão", n.dps(t + "exigSusp/nProcesso")))
    beneficio, calculo = n(v + "tpBM"), n(v + "vCalcBM") or n.dps(t + "BM/vRedBCBM")
    ajustes = soma(n.dps(v + "vAjusteBC/vAjusteBCISSQN"), n(v + "vCalcAjusteBCISSQN"))
    desconto = n.dps(v + "vDescCondIncond/vDescIncond")
    if beneficio or calculo or ajustes is not None or desconto:
        f.campos((0, 1, "Benefício Municipal", BENEFICIO.get(beneficio)), (1, 1, "Cálculo do BM", reais(calculo)),
                 (2, 1, "Total de Ajustes (Deduções/Reduções)", reais(ajustes)), (3, 1, "Desconto Incondicionado", reais(desconto)))
    f.campos((0, 1, "BC ISSQN", reais(n(v + "vBC"))), (1, 1, "Alíquota Aplicada", pct(n(v + "pAliqAplic"))),
             (2, 1, "Retenção do ISSQN", RETENCAO.get(n.dps(t + "tpRetISSQN"))), (3, 1, "ISSQN Apurado", reais(n(v + "vISSQN"))))


def _federal(f: Folha, n: Nota) -> None:
    t = "valores/trib/tribFed/"
    pis, cofins, csll, tipo = (n.dps(t + k) for k in ("piscofins/vPis", "piscofins/vCofins", "vRetCSLL", "piscofins/tpRetPisCofins"))
    if tipo == "1":  # PIS e COFINS retidos entram na coluna das retidas, e não na de débito próprio
        csll, pis, cofins = soma(csll, pis, cofins), "0", "0"
    f.campos((1, 1, "IRRF", reais(n.dps(t + "vRetIRRF"))), (2, 1, "Contribuição Previdenciária - Retida", reais(n.dps(t + "vRetCP"))),
             (3, 1, "Contribuições Sociais - Retidas", reais(csll)), titulo="TRIBUTAÇÃO FEDERAL (EXCETO CBS)")
    if n.dps("dCompet") < "2027":
        f.campos((0, 1, "PIS - Débito Apuração Própria", reais(pis)), (1, 1, "COFINS - Débito Apuração Própria", reais(cofins)),
                 (2, 2, "Descrição Contrib. Sociais - Retidas", PIS_COFINS.get(tipo)))


def _ibs_cbs(f: Folha, n: Nota) -> None:
    i, v, tot, trib = "IBSCBS/", "IBSCBS/valores/", "IBSCBS/totCIBS/", "IBSCBS/valores/trib/"
    ajustes = soma(n.dps("valores/vDescCondIncond/vDescIncond"), n(v + "vCalcAjusteBCIBSCBS"), n("valores/vISSQN"),
                   n.dps("valores/trib/tribFed/piscofins/vPis"), n.dps("valores/trib/tribFed/piscofins/vCofins"),
                   n.dps("valores/vAjusteBC/vAjusteBCIBSCBSComExt")) if n.no("IBSCBS") is not None else None
    reducoes = [n(v + k) for k in ("uf/pRedAliqUF", "mun/pRedAliqMun", "fed/pRedAliqCBS")]
    aliquotas = [n(v + k) for k in ("uf/pIBSUF", "mun/pIBSMun")]
    f.campos((1, 1, "CST / cClassTrib", junta(n.dps(trib + "CST"), n.dps(trib + "cClassTrib"))),
             (2, 2, "Indicador de Operação / Código IBGE Incidência / Município Incidência / Sigla UF",
              junta(n.dps(i + "cIndOp"), n(i + "cLocalidadeIncid"), n(i + "xLocalidadeIncid"),
                    tabelas.cidade(n(i + "cLocalidadeIncid")).rpartition("/")[2])), titulo="TRIBUTAÇÃO IBS / CBS")
    f.campos((0, 1, "Ajustes da Base de Cálculo", reais(ajustes if ajustes is None else abs(ajustes))),
             (1, 1, "Base de Cálculo Após Ajustes", reais(n(v + "vBC"))),
             (2, 1, "Red. Alíquota IBS / Red. Alíquota CBS", " / ".join(map(pct, reducoes)) if any(reducoes) else ""),
             (3, 1, "Alíquota - IBS UF / IBS Mun", " / ".join(map(pct, aliquotas)) if any(aliquotas) else ""))
    f.campos((0, 1, "Alíq. Efetiva Municipal - IBS", pct(n(v + "mun/pAliqEfetMun"))),
             (1, 1, "Valor Apurado Municipal - IBS", reais(n(tot + "gIBS/gIBSMunTot/vIBSMun"))),
             (2, 1, "Alíq. Efetiva Estadual - IBS", pct(n(v + "uf/pAliqEfetUF"))),
             (3, 1, "Valor Apurado Estadual - IBS", reais(n(tot + "gIBS/gIBSUFTot/vIBSUF"))))
    f.campos((0, 1, "Valor Total Apurado - IBS", reais(n(tot + "gIBS/vIBSTot"))), (1, 1, "Alíquota - CBS", pct(n(v + "fed/pCBS"))),
             (2, 1, "Alíquota Efetiva - CBS", pct(n(v + "fed/pAliqEfetCBS"))), (3, 1, "Valor Total Apurado - CBS", reais(n(tot + "gCBS/vCBS"))))


def _simples(f: Folha, n: Nota) -> None:
    if n.dps("prest/regTrib/opSimpNac") == "1":
        return
    t = "IBSCBS/totCIBS/gTribSN/"
    f.campos((1, 1, "Receita Bruta no Simples Nacional", reais(n("IBSCBS/valores/vReceitaBrutaSN"))), titulo="SIMPLES NACIONAL")
    if n.no(t[:-1]) is not None:
        f.campos((0, 1, "Alíq. Total do IBS no Simples Nacional", pct(n(t + "pIBSSN"))),
                 (1, 1, "Valor Apurado do IBS no Simples Nacional", reais(n(t + "vIBSSN"))),
                 (2, 1, "Alíq. da CBS no Simples Nacional", pct(n(t + "pCBSSN"))),
                 (3, 1, "Valor Apurado da CBS no Simples Nacional", reais(n(t + "vCBSSN"))))


def _totais(f: Folha, n: Nota) -> None:
    d, tot = "valores/vDescCondIncond/", "IBSCBS/totCIBS/"
    f.campos((1, 1, "VALOR DA OPERAÇÃO / SERVIÇO", reais(n.dps("valores/vServPrest/vServ"))),
             (2, 1, "Desconto Incondicionado", reais(n.dps(d + "vDescIncond"))), (3, 1, "Desconto Condicionado", reais(n.dps(d + "vDescCond"))),
             titulo="VALOR TOTAL DA NFS-e", altura=0.69)
    f.fundo(COLUNAS[3], f.y, 5.08, 0.69)
    f.campos((0, 1, "Total das Retenções (ISSQN / Federais)", reais(n("valores/vTotalRet"))),
             (1, 1, "VALOR LÍQUIDO DA NFS-e", reais(n("valores/vLiq"))),
             (2, 1, "Total do IBS/CBS", reais(soma(n(tot + "gIBS/vIBSTot"), n(tot + "gCBS/vCBS")))),
             (3, 1, "VALOR LÍQUIDO DA NFS-e + IBS/CBS", reais(n(tot + "vTotNF") or n("valores/vLiq"))), altura=0.69)


def _complementares(n: Nota) -> tuple[str, str]:
    """(o que o emitente escreveu, o resto). Se faltar espaço, só a primeira parte pode ser cortada."""
    i, o = "serv/infoCompl/", "serv/obra/"
    resto = [("NFS-e Subst.", n.dps("subst/chSubstda")), ("Doc. Ref.", n.dps(i + "docRef")), ("Inf. Obra - Cód. Obra", n.dps(o + "cObra")),
             ("Inf. Obra - CIB", n.dps(o + "cCIB")), ("Inf. Obra - CEP", n.dps(o + "end/CEP")), ("Insc. Imob.", n.dps(o + "inscImobFisc")),
             ("Cod. Evt.", n.dps("serv/atvEvento/idAtvEvt")), ("Doc. Tec.", n.dps(i + "idDocTec")), ("Núm. Ped.", n.dps(i + "xPed")),
             ("Item Ped.", n.dps(i + "gItemPed/xItemPed")), ("Inf. A. T. Mun.", n("xOutInf"))]
    livre = n.dps(i + "xInfComp")
    return f"Inf. Cont.: {livre}" if livre else "", " | ".join(f"{k}: {v}" for k, v in resto if v)


def _tributos(n: Nota) -> str:
    t = "valores/trib/totTrib/"
    if sn := n.dps(t + "pTotTribSN"):
        return f"Alíquota no Simples Nacional: {pct(sn)}"
    v = [reais(n.dps(f"{t}vTotTrib/vTotTrib{k}")) if n.no(f"DPS/infDPS/{t}vTotTrib") is not None else
         pct(n.dps(f"{t}pTotTrib/pTotTrib{k}")) for k in ("Fed", "Est", "Mun")]
    return "Totais Aproximados dos Tributos cfe. Lei nº 12.741/2012: Federais: {} ; Estaduais: {} ; Municipais: {}".format(*v)


def _tributacao(f: Folha, n: Nota) -> None:
    for bloco in (_issqn, _federal, _ibs_cbs, _simples, _totais):
        bloco(f, n)


def gerar(xml: str | bytes, cancelada: bool = False) -> bytes:
    """PDF de uma página, em A4. Levanta ValueError se o XML não for de uma nota autorizada."""
    n, saida = Nota(xml), BytesIO()
    f = Folha(Canvas(saida, pagesize=A4))
    f.c.setTitle(f"NFS-e {n('nNFSe')}")
    if cancelada:
        f.marca_dagua("CANCELADA")
    f.c.setLineWidth(1)
    f.c.rect(0.2 * cm, 0.2 * cm, A4[0] - 0.4 * cm, A4[1] - 0.4 * cm)
    _cabecalho(f, n)
    _identificacao(f, n)
    _pessoas(f, n)
    _servico(f, n)

    # Só estes dois textos mudam de altura: a descrição e as informações complementares dividem o que sobrar da folha.
    medida = Folha(Canvas(BytesIO(), pagesize=A4))
    _tributacao(medida, n)
    livres = int((FIM - f.y - medida.y - 1.0) / ENTRE)  # 1,0 = os títulos dos dois textos e a linha dos tributos
    descricao, (contribuinte, resto) = f.quebra(n.dps("serv/cServ/xDescServ")), _complementares(n)
    todas = f.quebra(junta(contribuinte, resto, por=" | "))
    descricao = _corta(descricao, livres - min(len(todas), max(len(f.quebra(resto)) + 2, livres // 3)))
    sobra = livres - len(descricao)
    while contribuinte and len(todas) > sobra:
        contribuinte = contribuinte[:-40]
        todas = f.quebra(junta(contribuinte and contribuinte + "...", resto, por=" | "))

    f.escreve(0.49, f.y + 0.22, "Descrição do Serviço", f.negrito, 6)
    f.y += 0.27
    f.corrido(descricao)
    f.y += 0.10
    _tributacao(f, n)
    f.divisoria()
    f.escreve(0.49, f.y + 0.27, "INFORMAÇÕES COMPLEMENTARES", f.negrito, 7)
    f.y += 0.36
    f.corrido(_corta(todas, sobra) if todas else [])
    f.corrido([_tributos(n)])
    f.c.showPage()
    f.c.save()
    return saida.getvalue()
