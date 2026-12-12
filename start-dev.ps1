# MemoryAI 本機開發一鍵啟動（Windows PowerShell）
# 用法：在專案根目錄執行  .\start-dev.ps1
# 會開三個視窗：後端 API、背景任務 worker、前端。

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"

if (-not (Test-Path (Join-Path $backend "venv"))) {
    Write-Host "第一次執行：建立 Python 虛擬環境並安裝套件..."
    Push-Location $backend
    python -m venv venv
    .\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
    Pop-Location
}
if (-not (Test-Path (Join-Path $frontend "node_modules"))) {
    Write-Host "第一次執行：安裝前端套件..."
    Push-Location $frontend
    npm install
    Pop-Location
}

Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$backend'; .\venv\Scripts\activate; uvicorn main:app --reload --port 8000"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$backend'; .\venv\Scripts\activate; python scripts\dev_worker.py"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$frontend'; npm run dev"

Write-Host "已啟動。瀏覽器打開 http://localhost:5173"
