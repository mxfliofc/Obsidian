# Importador IPTV para API JSON

Script Python sem dependências externas. Quando executado sem `--input`, pede a URL ou o caminho da lista. Para URLs HTTP/HTTPS, baixa a lista para `lista.m3u`, extrai os canais e enriquece os metadados usando os catálogos públicos `channels.json` e `logos.json` do [iptv-org/api](https://github.com/iptv-org/api). Os resultados são salvos em `canais.json`. Se uma API for configurada, também envia os registros via `POST application/json`.

## Requisitos

- Python 3.10 ou superior
- Endpoint de API que aceite um array JSON no corpo do `POST`

## Uso

```powershell
py .\iptv_importer.py
```

O programa pedirá a URL M3U. Ele usa cabeçalhos HTTP de navegador, timeout padrão de 90 segundos e até três tentativas de download. Ao terminar, a playlist baixada ficará em `lista.m3u`, os canais estruturados em `canais.json` e uma prévia será exibida no terminal. Para processar um arquivo local, informe seu caminho quando solicitado ou use `--input .\lista.m3u`.

O cruzamento usa primeiro o `tvg-id` e depois o nome do canal e nomes alternativos do catálogo. Quando encontra uma correspondência, adiciona o objeto `iptv_org` (ID, nome oficial, país, categorias e rede) e usa um logo do catálogo somente se a M3U não trouxer um. Os URLs de transmissão da M3U são preservados. `--no-enrich` desativa a consulta ao catálogo.

## Atualização diária no GitHub

O workflow em `.github/workflows/daily-iptv-update.yml` baixa a M3U diariamente às 03:17 no horário de Brasília, gera `canais.json` e faz um commit somente quando o JSON muda. Também pode ser iniciado manualmente na aba **Actions** do GitHub.

1. Crie um repositório **privado** no GitHub e envie para ele este projeto, incluindo a pasta `.github/workflows`.
2. Em **Settings → Secrets and variables → Actions**, crie o segredo `IPTV_SOURCE_URL` com a URL completa da lista M3U.
3. Na aba **Actions**, execute **Atualizar canais IPTV diariamente → Run workflow** para fazer a primeira atualização.

O JSON contém URLs de transmissão que podem incluir credenciais. Mantenha o repositório privado e não publique esse arquivo em um site aberto. A URL da M3U é mantida em um Secret; a playlist original fica apenas no diretório temporário do runner, e a prévia com URLs é suprimida nos logs.

Para uma lista remota e API com token:

```powershell
$env:IPTV_API_TOKEN = "seu-token"
py .\iptv_importer.py --input "https://exemplo.com/lista.m3u" --api-url "https://api.exemplo.com/canais"
```

Também é possível definir `IPTV_INPUT`, `IPTV_API_URL` e `IPTV_API_TOKEN` no ambiente. Sem `--api-url`, o programa apenas baixa/lê a lista, salva `canais.json` e mostra uma prévia. Use `--dry-run` para deixar explícito que nenhum dado será enviado. `--download-to` e `--json-output` alteram os arquivos de saída; `--batch-size`, `--timeout` e `--retries` ajustam o envio e as tentativas de download.

## Formato enviado

Cada requisição envia um array de objetos. Exemplo:

```json
[
  {
    "name": "Canal Exemplo HD",
    "url": "https://stream.exemplo.com/canal.m3u8",
    "tvg_id": "canal.exemplo",
    "tvg_name": "Canal Exemplo HD",
    "logo": "https://exemplo.com/logo.png",
    "group": "Entretenimento"
  }
]
```

O token, quando configurado, é enviado como `Authorization: Bearer ...`. Para adequar o corpo ao contrato de uma API específica, serão necessários o endpoint e um exemplo do JSON esperado.
