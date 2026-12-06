# Build the portable Windows distribution. Run from the repo root in PowerShell:
#   .\packaging\windows\build.ps1
$ErrorActionPreference = "Stop"

py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\pip install -e ".[all,dev]"

.\.venv\Scripts\pyinstaller packaging\pyinstaller\offline_analyzer.spec --noconfirm

$dist = "dist\offline-analyzer"
Copy-Item -Recurse -Force config "$dist\config"
New-Item -ItemType Directory -Force "$dist\models", "$dist\data", "$dist\tesseract" | Out-Null
Copy-Item models\README.md "$dist\models\"
Write-Host "Built $dist. Copy GGUF models into $dist\models and Tesseract into $dist\tesseract."
