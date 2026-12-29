# Confere as notas assinadas com o .NET, que não usa nada do nosso programa. Uso: conferir_assinatura.ps1 <pasta>
param([string]$pasta)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security
function Conferir([string]$texto, [bool]$espacos) {
    $doc = New-Object System.Xml.XmlDocument
    $doc.PreserveWhitespace = $espacos
    $doc.LoadXml($texto)
    $no = [System.Xml.XmlElement]$doc.GetElementsByTagName('Signature').Item(0)
    $ass = New-Object System.Security.Cryptography.Xml.SignedXml $doc
    $ass.LoadXml($no)
    $b64 = $no.GetElementsByTagName('X509Certificate').Item(0).InnerText
    $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 (, [Convert]::FromBase64String($b64))
    $ass.CheckSignature($cert, $true)
}
$arquivos = Get-ChildItem $pasta -Filter *.xml
if ($arquivos.Count -ne 4) { throw "Esperava 2 notas e 2 cancelamentos assinados, achei $($arquivos.Count)" }
foreach ($a in $arquivos) {
    $texto = [IO.File]::ReadAllText($a.FullName, [Text.Encoding]::UTF8)
    foreach ($espacos in $true, $false) {
        if (-not (Conferir $texto $espacos)) { throw "$($a.Name): assinatura recusada" }
        if (Conferir ($texto.Replace('<nDPS>', '<nDPS>9').Replace('<xMotivo>', '<xMotivo>9')) $espacos) { throw "$($a.Name): aceitou nota adulterada" }
    }
    Write-Host "$($a.Name): assinatura aceita pelo .NET, e recusada quando o texto muda"
}
