# Instala o robô de notas no Windows, só para o usuário atual (não precisa de administrador).
# Uso, no PowerShell:
#   irm https://raw.githubusercontent.com/jcjcprimeiro/nfse-automacao/main/windows/instalar.ps1 | iex
# Rodar de novo atualiza o programa. Chaves, clientes e pedidos continuam como estão.
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # a barra de progresso deixa o download muito lento
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    [Console]::OutputEncoding = [Text.Encoding]::UTF8
    $env:PYTHONUTF8 = '1'

    $versao = if ($env:ROBO_VERSAO) { $env:ROBO_VERSAO } else { 'main' }
    $pasta = Join-Path $env:LOCALAPPDATA 'RoboNotas'
    $python = Join-Path $pasta 'python\python.exe'
    $temp = Join-Path ([IO.Path]::GetTempPath()) ('robo-' + [guid]::NewGuid())

    # Versões fixas, com a impressão digital de cada arquivo: se vier diferente, a instalação para.
    $pyUrl = 'https://api.nuget.org/v3-flatcontainer/python/3.13.17/python.3.13.17.nupkg'
    $pySha = 'dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5'
    $cfUrl = 'https://github.com/cloudflare/cloudflared/releases/download/2026.12.2/cloudflared-windows-amd64.exe'
    $cfSha = '6957105acaf646bd45a85f651057bde93738a7124dc41d6324f8abfe530a7264'

    function Baixar($url, $destino, $sha) {
        Invoke-WebRequest -Uri $url -OutFile $destino -UseBasicParsing
        if ($sha -and (Get-FileHash $destino -Algorithm SHA256).Hash -ne $sha) {
            throw "O arquivo baixado de $url veio diferente do esperado. Nada foi instalado."
        }
    }
    # Direto pelo .NET: o Expand-Archive é lento e falha se houver outra versão do PowerShell instalada.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    function Extrair($zip, $destino) { [IO.Compression.ZipFile]::ExtractToDirectory($zip, $destino) }
    function Rodar { & $args[0] $args[1..($args.Count - 1)]; if ($LASTEXITCODE -ne 0) { throw "Falhou: $($args -join ' ')" } }

    if (-not [Environment]::Is64BitOperatingSystem) { throw 'Este computador é 32 bits. O robô precisa do Windows 64 bits.' }
    New-Item -ItemType Directory -Force $pasta, $temp | Out-Null
    try {
        if ((Test-Path $python) -and (Test-Path "$pasta\robo.py")) {
            Write-Host 'Desligando o robô para atualizar...'
            Push-Location $pasta; & $python robo.py parar; Pop-Location
        }

        Write-Host '1 de 4. Baixando o programa...'
        Baixar "https://codeload.github.com/jcjcprimeiro/nfse-automacao/zip/$versao" "$temp\robo.zip"
        Extrair "$temp\robo.zip" "$temp\robo"
        $origem = Get-ChildItem "$temp\robo" -Directory | Select-Object -First 1
        Copy-Item "$($origem.FullName)\*" $pasta -Recurse -Force

        if (-not (Test-Path $python)) {
            Write-Host '2 de 4. Baixando o Python...'
            Baixar $pyUrl "$temp\python.zip" $pySha
            Extrair "$temp\python.zip" "$temp\python"
            Copy-Item "$temp\python\tools" "$pasta\python" -Recurse
        }
        Write-Host '3 de 4. Instalando as partes do sistema (pode levar uns minutos)...'
        Rodar $python -m pip install -q --disable-pip-version-check --no-warn-script-location -r "$pasta\requirements.txt"

        $cf = "$pasta\ferramentas\cloudflared.exe"
        if (-not (Test-Path $cf) -or (Get-FileHash $cf -Algorithm SHA256).Hash -ne $cfSha) {
            Write-Host '4 de 4. Baixando o túnel da Cloudflare...'
            New-Item -ItemType Directory -Force "$pasta\ferramentas" | Out-Null
            Baixar $cfUrl "$temp\cloudflared.exe" $cfSha
            Move-Item "$temp\cloudflared.exe" $cf -Force
        }

        # Atalhos: na Área de Trabalho e na inicialização do Windows
        $shell = New-Object -ComObject WScript.Shell
        function Atalho($arquivo, $alvo, $argumentos) {
            $a = $shell.CreateShortcut($arquivo)
            $a.TargetPath = $alvo; $a.Arguments = $argumentos; $a.WorkingDirectory = $pasta; $a.Save()
        }
        $mesa = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Robo de notas'
        New-Item -ItemType Directory -Force $mesa | Out-Null
        Atalho "$mesa\1 Abrir o painel.lnk" "$env:WINDIR\explorer.exe" 'http://localhost:8000/'
        Atalho "$mesa\2 Clientes.lnk" "$pasta\windows\robo.cmd" 'cliente'
        Atalho "$mesa\3 Ver se esta funcionando.lnk" "$pasta\windows\robo.cmd" 'situacao'
        Atalho "$mesa\4 Ligar o robo.lnk" "$pasta\windows\ligar.cmd" ''
        Atalho "$mesa\5 Desligar o robo.lnk" "$pasta\windows\robo.cmd" 'parar'
        Atalho "$mesa\6 Mudar de computador.lnk" "$pasta\windows\robo.cmd" 'retirar'
        Atalho (Join-Path ([Environment]::GetFolderPath('Startup')) 'Robo de notas.lnk') "$pasta\python\pythonw.exe" 'robo.py vigiar'

        Write-Host "`nPrograma instalado."
        # Start-Process entrega a janela direto ao Python; chamado de outro jeito, as perguntas não aparecem.
        function NaJanela($comando) {
            (Start-Process $python -ArgumentList 'robo.py', $comando -WorkingDirectory $pasta -NoNewWindow -Wait -PassThru).ExitCode
        }
        if (-not (Test-Path "$pasta\.env") -and (NaJanela 'configurar') -ne 0) {
            throw 'A configuração não terminou. Rode a instalação de novo.'
        }
        Start-Process "$pasta\python\pythonw.exe" -ArgumentList 'robo.py', 'vigiar' -WorkingDirectory $pasta
        Write-Host 'Ligando o robô. Pode levar até 10 minutos. Não feche esta janela...'
        if ((NaJanela 'esperar') -eq 0) { Start-Process 'http://localhost:8000/' }
    } finally {
        Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
