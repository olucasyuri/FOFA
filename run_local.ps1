$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$VenvActivate = Join-Path $ProjectRoot ".venv\Scripts\Activate.ps1"
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (Test-Path $VenvActivate) {
    . $VenvActivate
} elseif (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python não encontrado. Crie a venv com: python -m venv .venv"
    exit 1
} else {
    $PythonExe = "python"
}

$LanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    Select-Object -First 1 -ExpandProperty IPAddress)

Write-Host "===============================================" -ForegroundColor Cyan
Write-Host "  FOFA — Assistente Pessoal (Servidor Local)" -ForegroundColor Cyan
Write-Host "===============================================" -ForegroundColor Cyan
Write-Host "  PC local : http://127.0.0.1:8000" -ForegroundColor Green
if ($LanIp) {
    Write-Host "  Rede Wi-Fi (celular): http://${LanIp}:8000" -ForegroundColor Yellow
    Write-Host "  Nota: microfone no celular geralmente exige HTTPS (use deploy na Vercel)." -ForegroundColor DarkGray
}
Write-Host "===============================================" -ForegroundColor Cyan

& $PythonExe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
