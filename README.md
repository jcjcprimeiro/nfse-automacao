# Automação de emissão de NFS-e

Protótipo para o escritório Excelência Contábil: o cliente pede a nota, um funcionário aprova
com um clique e o sistema emite pela API da NFS-e Nacional (Sefin Nacional), assinando com o
certificado A1 da empresa. Não há login no Gov.br com senha.

**Estado:** protótipo. Por padrão roda em **modo simulado** e, com certificado, só no ambiente
de **produção restrita** (teste, sem valor fiscal). Produção exige `PERMITIR_PRODUCAO=sim`.

Protótipo visual: [`docs/prototipo.html`](docs/prototipo.html).

## Fluxo

1. **Pedido** (`POST /pedidos`): formulário web hoje; WhatsApp Business depois.
2. **Aprovação** (`GET /fila`, `POST /pedidos/{id}/aprovar` ou `/devolver`).
3. **Emissão**: `app/dps.py` monta a DPS, `app/assinatura.py` assina (XMLDSig sem prefixo),
   `app/sefin.py` compacta (GZip + Base64) e envia por mTLS para `POST /nfse`.
4. **Entrega**: DANFSe em PDF gerado a partir do XML autorizado (a rota oficial de DANFSe foi
   suspensa; leiaute na NT 008). *A fazer.*

## Roteamento por município

`app/emissores.py` decide por onde a nota sai: municípios no padrão nacional vão direto à Sefin;
os demais vão para um provedor (Focus NFe ou PlugNotas), que ainda é só um ponto de encaixe.
Preencher `MUNICIPIOS_NACIONAL` com a carteira real.

## Reforma Tributária (IBS/CBS)

A DPS já leva o grupo `IBSCBS`. Em 2026 o destaque é informativo (CBS 0,9% e IBS 0,1%).
A partir de 2027 a CBS é cobrada de fato: rever CST, `cClassTrib` e `cIndOp` por serviço e
acompanhar a troca de leiaute para a DPS 1.02 (NT 009), que está na homologação e teve a
entrada em produção adiada.

## Rodar

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload    # documentação interativa em http://localhost:8000/docs
pytest -q
```

## Antes de produção

- Validar o XML contra o XSD oficial e conferir rotas e campos no manual da API (gov.br/nfse).
- Guardar certificados A1 em cofre (nunca no repositório; `.gitignore` já bloqueia `.pfx`).
- Trocar o armazenamento em memória por banco de dados e registrar quem aprovou cada nota.
- Gerar o DANFSe e enviar por e-mail/WhatsApp.
- Integrar com o ERP do escritório.
