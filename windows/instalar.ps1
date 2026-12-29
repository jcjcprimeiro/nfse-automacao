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
        for ($i = 1; ; $i++) {  # o GitHub às vezes responde 503 por alguns segundos
            try { Invoke-WebRequest -Uri $url -OutFile $destino -UseBasicParsing; break }
            catch { if ($i -ge 4) { throw }; Write-Host '  O download falhou. Tentando de novo...'; Start-Sleep (10 * $i) }
        }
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
            Push-Location $pasta
            & $python robo.py pausar | Out-Null  # mantém o endereço na internet; a versão antiga não conhece
            if ($LASTEXITCODE -ne 0) { & $python robo.py parar }
            Pop-Location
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
            Get-Process cloudflared -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $cf } | Stop-Process -Force
            Start-Sleep 1
            Move-Item "$temp\cloudflared.exe" $cf -Force
        }

        # Atalhos: na Área de Trabalho e na inicialização do Windows
        $shell = New-Object -ComObject WScript.Shell
        function Atalho($arquivo, $alvo, $argumentos) {
            $a = $shell.CreateShortcut($arquivo)
            $a.TargetPath = $alvo; $a.Arguments = $argumentos; $a.WorkingDirectory = $pasta
            $a.IconLocation = "$pasta\windows\notas.ico"; $a.Save()
        }
        $areaDeTrabalho = [Environment]::GetFolderPath('Desktop')
        Atalho (Join-Path $areaDeTrabalho 'Notas Fiscais.lnk') "$pasta\python\pythonw.exe" 'robo.py abrir'
        $mesa = Join-Path $areaDeTrabalho 'Robo de notas'  # o que só se usa de vez em quando
        New-Item -ItemType Directory -Force $mesa | Out-Null
        Remove-Item "$mesa\*.lnk"
        Atalho "$mesa\1 Ver se esta funcionando.lnk" "$pasta\windows\robo.cmd" 'situacao'
        Atalho "$mesa\2 Desligar o robo.lnk" "$pasta\windows\robo.cmd" 'parar'
        Atalho "$mesa\3 Mudar de computador.lnk" "$pasta\windows\robo.cmd" 'retirar'
        Atalho (Join-Path ([Environment]::GetFolderPath('Startup')) 'Robo de notas.lnk') "$pasta\python\pythonw.exe" 'robo.py vigiar'

        Write-Host "`nPrograma instalado."
        Push-Location $pasta
        try { & $python robo.py preparar } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { throw 'A configuração não foi criada. Rode a instalação de novo.' }
        Write-Host 'Abrindo o painel. Daqui em diante, use o ícone Notas Fiscais, na Área de Trabalho.'
        Start-Process "$pasta\python\pythonw.exe" -ArgumentList 'robo.py', 'abrir' -WorkingDirectory $pasta
    } finally {
        Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
