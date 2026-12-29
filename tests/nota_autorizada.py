"""Uma NFS-e como a que a Sefin devolve, com dados inventados: a DPS que montamos dentro do envelope do governo."""
from datetime import datetime

from app.dps import BRT, NS, montar_dps, para_bytes
from app.tabelas import cidade, pais

CHAVE = "35130092212345678000190000000000004226127766554431"  # 50 números


def nfse(p, tp_amb: str = "2", iss: str = "<vBC>4800.00</vBC>", emit: str = "", ibs: str = "", mudar=lambda dps: None) -> str:
    dps = montar_dps(p, tp_amb, datetime(2026, 12, 29, 7, 39, 5, tzinfo=BRT))
    mudar(dps)
    dentro = para_bytes(dps).decode().split("?>", 1)[1].strip()
    nome, uf = cidade(p.prestador.municipio_ibge).split("/")
    incide = f"<cLocIncid>{p.prestador.municipio_ibge}</cLocIncid><xLocIncid>{nome}</xLocIncid>"
    if p.exterior and p.exterior.exportacao:  # exportação não tem cidade do ISS nem base de cálculo
        incide = iss = ""
    return (f'<?xml version="1.0" encoding="utf-8"?><NFSe xmlns="{NS}" versao="1.02"><infNFSe Id="NFS{CHAVE}">'
            f"<xLocEmi>{nome}</xLocEmi><xLocPrestacao>{pais(p.pais_prestacao) or nome}</xLocPrestacao><nNFSe>42</nNFSe>"
            f"{incide}"
            "<xTribNac>Fisioterapia.</xTribNac><verAplic>SefinNac</verAplic><ambGer>2</ambGer><tpEmis>1</tpEmis><cStat>100</cStat>"
            "<dhProc>2026-12-29T07:41:05-03:00</dhProc><nDFSe>1234</nDFSe>"
            f"<emit><CNPJ>12345678000190</CNPJ><xNome>{p.prestador.razao_social}</xNome><enderNac><xLgr>RUA DAS ACACIAS</xLgr>"
            f"<nro>100</nro><xBairro>CENTRO</xBairro><cMun>{p.prestador.municipio_ibge}</cMun><UF>{uf}</UF><CEP>06700000</CEP></enderNac>"
            f"<fone>1144445555</fone>{emit}</emit><valores>{iss}<vLiq>{p.valor:.2f}</vLiq></valores>{ibs}{dentro}</infNFSe></NFSe>")
