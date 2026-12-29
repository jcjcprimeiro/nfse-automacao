# Automação de emissão de NFS-e

Protótipo para o escritório Excelência Contábil: o cliente pede a nota, um funcionário aprova
com um clique e o sistema emite pela API da NFS-e Nacional (Sefin Nacional), assinando com o
certificado A1 da empresa. Não há login no Gov.br com senha.

**Estado:** protótipo. Por padrão roda em **modo simulado** e, com certificado, só no ambiente
de **produção restrita** (teste, sem valor fiscal). Produção exige `PERMITIR_PRODUCAO=sim`.

**Simulação navegável:** https://jcjcprimeiro.github.io/nfse-automacao/ (código em `docs/index.html`).

**Painel da equipe:** https://jcjcprimeiro.github.io/nfse-automacao/painel.html (código em `docs/painel.html`).
Leads, clientes, onboarding, fila de NFS-e, atendimento e tarefas dos departamentos fiscal,
pessoal, contábil e societário. Funciona em simulação no navegador ou conectado a esta API.

## Testar a emissão de verdade (produção restrita)

1. `pip install -r requirements.txt` e `cp .env.example .env`.
2. No `.env`: `MODO_SIMULADO=nao`, `NFSE_AMBIENTE=producao_restrita`, `CERT_A1_CAMINHO`,
   `CERT_A1_SENHA` e o código IBGE do município do prestador em `MUNICIPIOS_NACIONAL`.
3. `uvicorn app.main:app` e abra http://localhost:8000: o painel abre já conectado
   (`GET /status` mostra ambiente, modo e se o certificado foi encontrado).
4. Cadastre a empresa do certificado em Clientes, crie a nota, aprove e confira a chave de acesso.

## Fluxo

1. **Pedido**: pelo WhatsApp (`/whatsapp/webhook`) ou formulário web (`POST /pedidos`).
2. **Aprovação** (`GET /fila`, `POST /pedidos/{id}/aprovar` ou `/devolver`).
3. **Emissão**: `app/dps.py` monta a DPS, `app/assinatura.py` assina (XMLDSig sem prefixo),
   `app/sefin.py` compacta (GZip + Base64) e envia por mTLS para `POST /nfse`.
4. **Entrega**: `app/danfse.py` monta o DANFSe em PDF a partir do XML autorizado e o robô manda no WhatsApp.
   O governo suspendeu a API do PDF em 03/08/2026; o modelo é o DANFSe v2.1 da NT 008, versão 1.03.01, de 15/12/2026.

## Canais de pedido

Decisão do escritório (16/12/2026): oferecer **os dois canais**. O formulário web atende quem pede
por e-mail (a resposta automática leva o link) e o WhatsApp atende quem pede pela conversa.
Todos os pedidos caem na mesma fila de aprovação.

### WhatsApp: duas formas de atender

| | Opção A: formulário na conversa | Opção B: atendimento automático |
|---|---|---|
| Como o cliente pede | Toca num botão e preenche um formulário nativo | Escreve como já faz; o robô pergunta o que falta |
| Qualidade dos dados | Sempre completos e no formato certo | Validados pergunta a pergunta, com confirmação |
| Fornecedor | Só API oficial da Meta (WhatsApp Flows) | API oficial, Z-API ou Twilio |
| Esforço | Menor | Maior (tratar respostas inesperadas) |

O modo padrão do WhatsApp é definido em `WHATSAPP_MODO` (`formulario` ou `conversa`); a conversa
pode oferecer o formulário como atalho. Nas duas, nada é emitido sem aprovação do escritório.
Demonstrações automáticas: [WhatsApp](https://jcjcprimeiro.github.io/nfse-automacao/#demo-whatsapp) ·
[formulário por e-mail](https://jcjcprimeiro.github.io/nfse-automacao/#demo-formulario).

### Opção A: formulário

O cliente escreve "emitir nota" no WhatsApp do escritório e recebe um botão que abre um
formulário nativo (WhatsApp Flows, definido em `app/whatsapp/flow_pedido_nota.json`, Flow JSON 7.3).
As respostas chegam ao webhook como `nfm_reply` e viram um pedido na fila. Depois da aprovação,
a nota volta pela conversa em PDF (e em XML, se o cadastro do cliente pedir).

- O telefone identifica o cliente (`app/cadastro.py`). Número desconhecido vai para atendimento humano.
- O webhook confere a assinatura `X-Hub-Signature-256` da Meta.
- `app/whatsapp/canais.py` isola o fornecedor: `CloudAPI` (oficial da Meta, único com Flows),
  `ZApi` e `Twilio` como alternativas (mandam o link do formulário web). A Z-API não é oficial,
  então o número pode ser bloqueado. Use só como plano B.

### Opção B: conversa

`app/whatsapp/conversa.py` extrai CNPJ/CPF, valor e serviço da primeira mensagem (por exemplo
"emitir nota de R$ 1.500 para 08.765.432/0001-55, consultoria") e pergunta só o que faltar,
validando cada resposta. Termina com um resumo e os botões Confirmar ou Corrigir. A extração é
por regras; pode ser trocada por um modelo de linguagem sem mudar o resto.

Para ativar: criar o app na Meta, ligar o número do escritório à Cloud API, publicar o Flow
(colar o JSON no Flow Builder), apontar o webhook para `https://SEU-SERVIDOR/whatsapp/webhook`
e preencher as variáveis `WHATSAPP_*` do `.env`.

## Roteamento por município

`app/emissores.py` decide por onde a nota sai: municípios no padrão nacional vão direto à Sefin;
os demais vão para um provedor (Focus NFe ou PlugNotas), que ainda é só um ponto de encaixe.
Preencher `MUNICIPIOS_NACIONAL` com a carteira real.

## Reforma Tributária (IBS/CBS)

A DPS sai no leiaute 1.02 (NT 009), o único aceito na produção restrita desde 07/12/2026. Em produção, ele tem
endereço próprio (`https://sefin.nfse.gov.br/v2`). O grupo `IBSCBS` só vai na nota de quem não é do Simples: para o
Simples ele passa a ser obrigatório em 2027. Antes disso, ligar em `app/dps.py` e rever CST, `cClassTrib` e `cIndOp`.

Os serviços, as NBS, os municípios e os países vêm das tabelas oficiais, em `app/tabelas_oficiais/` (refeitas por `gerar.py`).
Os testes validam a DPS contra os esquemas oficiais do governo, em `tests/xsd/`.

## Rodar

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload    # documentação interativa em http://localhost:8000/docs
pytest -q
```

## WhatsApp pelo n8n (versão de baixo custo)

O n8n recebe e envia as mensagens do WhatsApp; o sistema cuida do pedido, da fila e da nota.
Com `WHATSAPP_CANAL=n8n`, o sistema manda as respostas para o webhook do n8n (`N8N_URL_ENVIO`) e
aceita as mensagens que o n8n repassa com o cabeçalho `X-N8N-Token`. Os fluxos prontos estão em
[`n8n/`](n8n/). Os clientes que podem pedir nota ficam em `clientes.json` (modelo em
`clientes.exemplo.json`); o telefone é reconhecido com ou sem o nono dígito.

## WhatsApp por QR code (Z-API)

Para usar o número que o escritório já tem, sem cadastro na Meta: o celular lê o QR code da Z-API
e o sistema passa a receber e responder por ele. Não é a API oficial: o número pode ser bloqueado
pelo WhatsApp. Serve para teste e piloto.

1. Na Z-API, crie a instância e leia o QR code com o WhatsApp do número.
2. No `.env`: `WHATSAPP_CANAL=zapi`, `WHATSAPP_MODO=conversa`, `ZAPI_INSTANCIA`, `ZAPI_TOKEN`,
   `ZAPI_SECRET_KEY` (Z-API Omni) ou `ZAPI_CLIENT_TOKEN` (conta antiga) e uma senha sua em `ZAPI_WEBHOOK_TOKEN`.
3. Suba o sistema e o túnel (`cloudflared tunnel --url http://localhost:8000`).
4. Na Z-API, em Webhooks, mensagem recebida, formato Z-API: `https://SEU-TUNEL/whatsapp/zapi?token=SUA_SENHA`.

Modo silencioso (padrão com Z-API): o robô ignora quem não está em `clientes.json` e conversa comum.
Só responde a cliente cadastrado que escreveu "emitir nota" (ou nota, NFS-e) ou que já está no meio
de um pedido. O resto continua sendo atendido pela equipe no celular, como sempre.

## Ensaio no seu WhatsApp

`bash ensaio.sh` instala tudo, pergunta os dados da Z-API, abre o túnel, cadastra o endereço na Z-API e
abre o painel. As notas são simuladas. Precisa do Python 3.12 ou 3.13 e de um segundo celular.
`bash ensaio.sh --outro-celular` inclui mais um celular no papel de cliente.

## Piloto com emissão manual

Para começar antes de validar a emissão automática: o robô recebe e confirma o pedido, e a equipe
emite a nota. No `.env`:

- `EMISSAO_MODO=manual`: no painel, a equipe abre o pedido, emite no Emissor Nacional, cola a chave em
  "Registrar nota" e o cliente é avisado. O PDF é enviado pela equipe na conversa.
- `DADOS_ARQUIVO=dados/pedidos.db`: pedidos e numeração sobrevivem a uma reinicialização. Conversas pela
  metade não: o cliente escreve "emitir nota" de novo.
- `PAINEL_SENHA`: obrigatória para abrir o painel pelo túnel ou servidor. Use sempre HTTPS.
- `SERVICOS_ARQUIVO=servicos.json`: serviços do menu do robô (modelo em `servicos.exemplo.json`) na demonstração.
  No escritório instalado, cada cliente tem os próprios serviços, escolhidos no painel.

Notas feitas em simulação ou produção restrita avisam o cliente que são teste, sem valor fiscal.
Limite atual: se um telefone tiver mais de uma empresa, o robô usa a primeira.

### Instalar no computador do escritório (Windows)
No PowerShell, sem precisar de administrador:

    irm https://raw.githubusercontent.com/jcjcprimeiro/nfse-automacao/main/windows/instalar.ps1 | iex

O instalador baixa tudo para `%LOCALAPPDATA%\RoboNotas` sem perguntar nada, cria o ícone **Notas Fiscais** na Área de
Trabalho e abre o painel. Senha, WhatsApp (Z-API), equipe, clientes, certificados A1 e modo de emissão são
cadastrados no painel, só no próprio computador. Rodar de novo atualiza e mantém tudo.

No cadastro do cliente, o CNPJ traz razão social, cidade, regime e os serviços prováveis pela atividade; a equipe
confirma o serviço na lista nacional (com a NBS) e preenche a alíquota efetiva do Simples. A nota tem os mesmos campos do
Emissor Nacional: quem recebe com endereço, serviço, NBS, cidade da prestação, descontos, retenções e informações
complementares. Pedido recusado pelo governo volta com o motivo e o botão **Corrigir**.
Quando quem recebe é uma empresa, a equipe precisa responder se o ISS é retido: nada vem marcado, nem no pedido do WhatsApp.
A conferência mostra também o que sai sempre igual (regime especial, exigibilidade suspensa e benefício municipal).

**Nota com o exterior:** a equipe diz se quem recebe está fora do Brasil e se o serviço foi prestado lá. Aparecem então o
número fiscal do cliente (NIF), o endereço de fora, a moeda e os outros dados de comércio exterior que o governo exige. A
equipe responde onde ficou o resultado do serviço: fora do Brasil é exportação, sem ISS; aqui, paga ISS normalmente. O painel
recusa antes o que o governo recusaria. Pelo WhatsApp, o cliente responde "exterior" e a equipe completa.

Ainda não saem por aqui, e sim pelo portal: serviços que exigem dados de obra ou de evento, ISS retido por intermediário,
imunidade, benefício municipal e empresas fora do Simples.

O pedido chega pelo WhatsApp ou pelo botão **Emitir nota fiscal**, e só sai depois que alguém aprova. Há três modos:
pelo portal (a equipe emite no Emissor Nacional e registra a chave e o PDF), automática em teste (produção restrita) e
automática valendo, que só aparece depois de uma nota de teste aceita. As senhas dos A1 ficam cifradas pelo Windows.

**Cancelar nota** fica dentro de **Ver nota**. Pede o motivo e a palavra CANCELAR, manda o pedido assinado com o A1 para o
ambiente em que a nota saiu e só marca **Cancelada** depois que o governo confirma. O PDF passa a ter a marca CANCELADA e o
cliente é avisado no WhatsApp. O prazo e o valor máximo são de cada prefeitura: fora deles, a nota continua valendo e o
painel manda pedir análise fiscal no Emissor Nacional. O painel ainda não substitui notas nem abre essa análise.

`robo.py` liga com o Windows, mantém o mesmo túnel quando o robô é atualizado ou cai e abre outro se preciso, recadastra o
endereço na Z-API, avisa no painel se o celular saiu da conexão e guarda uma cópia diária dos pedidos em `dados/copias`. O
registro fica em `dados/robo.log`, sem chaves. O computador precisa ficar ligado e com o usuário dentro do Windows.
Só um computador por vez pode ter o robô ligado no mesmo WhatsApp: antes de instalar em outro, use o atalho
**Mudar de computador**.
O workflow `instalador do Windows` instala do zero num Windows limpo e testa tudo isso a cada mudança.

## Certificados A1 (um por empresa)

Cada cliente do escritório assina as próprias notas com o seu A1. `app/certificados.py` escolhe o
certificado pelo CNPJ do prestador e, antes de emitir, confere se ele existe, se não venceu e se o
CNPJ do certificado é o da empresa. `GET /certificados` (e `python -m app.certificados`) mostra a
situação de todos e avisa os que vencem em até 30 dias, sem expor chave nem senha.

Os arquivos ficam numa pasta segura do servidor (`CERT_A1_PASTA`), nunca no repositório:
`12345678000190.pfx` e `12345678000190.senha`. Em produção, as senhas vão para um gerenciador de segredos.

## Antes de produção

- Emitir uma nota aceita na produção restrita com o certificado A1 real da empresa.
- Guardar certificados A1 em cofre (nunca no repositório; `.gitignore` já bloqueia `.pfx`).
- Integrar com o ERP do escritório.
