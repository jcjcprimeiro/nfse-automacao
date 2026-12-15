# Automação de emissão de NFS-e

Protótipo para o escritório Excelência Contábil: o cliente pede a nota, um funcionário aprova
com um clique e o sistema emite pela API da NFS-e Nacional (Sefin Nacional), assinando com o
certificado A1 da empresa. Não há login no Gov.br com senha.

**Estado:** protótipo. Por padrão roda em **modo simulado** e, com certificado, só no ambiente
de **produção restrita** (teste, sem valor fiscal). Produção exige `PERMITIR_PRODUCAO=sim`.

**Simulação navegável:** https://jcjcprimeiro.github.io/nfse-automacao/ (código em `docs/index.html`).

## Fluxo

1. **Pedido**: pelo WhatsApp (`/whatsapp/webhook`) ou formulário web (`POST /pedidos`).
2. **Aprovação** (`GET /fila`, `POST /pedidos/{id}/aprovar` ou `/devolver`).
3. **Emissão**: `app/dps.py` monta a DPS, `app/assinatura.py` assina (XMLDSig sem prefixo),
   `app/sefin.py` compacta (GZip + Base64) e envia por mTLS para `POST /nfse`.
4. **Entrega**: DANFSe em PDF gerado a partir do XML autorizado (a rota oficial de DANFSe foi
   suspensa; leiaute na NT 008). *A fazer.*

## WhatsApp: duas opções de atendimento

| | Opção A: formulário na conversa | Opção B: atendimento automático |
|---|---|---|
| Como o cliente pede | Toca num botão e preenche um formulário nativo | Escreve como já faz; o robô pergunta o que falta |
| Qualidade dos dados | Sempre completos e no formato certo | Validados pergunta a pergunta, com confirmação |
| Fornecedor | Só API oficial da Meta (WhatsApp Flows) | API oficial, Z-API ou Twilio |
| Esforço | Menor | Maior (tratar respostas inesperadas) |

Escolha em `WHATSAPP_MODO` (`formulario` ou `conversa`). As duas podem conviver: a conversa
pode oferecer o formulário como atalho. Nas duas, nada é emitido sem aprovação do escritório.
A simulação navegável das duas opções está em `docs/index.html`.

### Opção A: formulário

O cliente escreve "emitir nota" no WhatsApp do escritório e recebe um botão que abre um
formulário nativo (WhatsApp Flows, definido em `app/whatsapp/flow_pedido_nota.json`, Flow JSON 7.3).
As respostas chegam ao webhook como `nfm_reply` e viram um pedido na fila. Depois da aprovação,
a nota volta pela conversa (XML agora; PDF quando o DANFSe estiver pronto).

- O telefone identifica o cliente (`app/cadastro.py`). Número desconhecido vai para atendimento humano.
- O webhook confere a assinatura `X-Hub-Signature-256` da Meta.
- `app/whatsapp/canais.py` isola o fornecedor: `CloudAPI` (oficial da Meta, único com Flows),
  `ZApi` e `Twilio` como alternativas (mandam o link do formulário web). A Z-API não é oficial,
  então o número pode ser bloqueado. Use só como plano B.

### Opção B: conversa

`app/whatsapp/conversa.py` extrai CNPJ/CPF, valor e serviço da primeira mensagem (por exemplo
"emitir nota de R$ 1.500 para 08.765.432/0001-55, consultoria") e pergunta só o que faltar,
validando cada resposta. Termina com um resumo e os botões Confirmar ou Corrigir.

**Com IA (Claude):** com `ANTHROPIC_API_KEY` no `.env`, a primeira mensagem é lida pelo Claude
(`app/ia.py`), que entende pedidos escritos de qualquer jeito ("faz aquela nota de mil e quinhentos
pro Bom Preço"). Ele só extrai os campos, nunca inventa CNPJ ou valor e não emite nada: a
confirmação do cliente e a aprovação do escritório continuam obrigatórias. Sem chave, ou se a
API falhar, o robô usa as regras simples. Modelo em `CLAUDE_MODELO`.

Para ativar: criar o app na Meta, ligar o número do escritório à Cloud API, publicar o Flow
(colar o JSON no Flow Builder), apontar o webhook para `https://SEU-SERVIDOR/whatsapp/webhook`
e preencher as variáveis `WHATSAPP_*` do `.env`.

## Arquitetura recomendada (sem intermediários)

Três peças, todas contratadas direto com quem as fornece, sem plataforma de terceiros no meio:

| Peça | Fornecedor | Custo |
|---|---|---|
| WhatsApp | Cloud API oficial da Meta (sem BSP) | 1.000 mensagens de serviço grátis por número/mês; depois cerca de R$ 0,035 cada (desde 01/10/2026) |
| IA | API do Claude (Anthropic) | centavos por pedido (ver `CLAUDE_MODELO`) |
| Emissão | API da NFS-e Nacional (Sefin) com certificado A1 | grátis |

Mais um servidor pequeno para rodar este código (VPS ou nuvem). Municípios fora do padrão
nacional são a única exceção que pede um provedor (ver abaixo).

Regra da Meta desde 15/01/2026: robôs de IA de uso geral são proibidos no WhatsApp Business;
robôs para uma tarefa do negócio (como pedir nota) são permitidos. Por isso o robô só trata de
notas e passa para um atendente o que não for isso.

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
