# Fluxos do n8n

Importe no n8n em **Workflows > Import from File**:

1. `1-receber-whatsapp.json`: recebe as mensagens do WhatsApp (gatilho da Meta) e repassa ao sistema
   (`POST /whatsapp/webhook`, cabeçalho `X-N8N-Token`).
2. `2-enviar-whatsapp.json`: o sistema chama este webhook (`/webhook/nfse-envio`) para mandar textos e
   os arquivos da nota; o n8n envia pelo WhatsApp.

Depois de importar: escolha as credenciais em cada nó, troque `SEU_PHONE_NUMBER_ID`, a URL do túnel
e o token, e ative os dois fluxos. Os nós foram montados para o n8n 1.x; se algum campo vier vazio
após a importação, preencha conforme o passo a passo.
