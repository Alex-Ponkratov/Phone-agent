# Сборка PhoneAgent.exe
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "Устанавливаю зависимости..." -ForegroundColor Cyan
python -m pip install --upgrade pyinstaller | Out-Null

Write-Host "Собираю exe..." -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name PhoneAgent --icon icon.ico --hidden-import PIL._imagingtk app.py

Copy-Item "dist\PhoneAgent.exe" "." -Force
Remove-Item -Recurse -Force "build", "dist", "PhoneAgent.spec" -ErrorAction SilentlyContinue

Write-Host "Готово: $PSScriptRoot\PhoneAgent.exe" -ForegroundColor Green
