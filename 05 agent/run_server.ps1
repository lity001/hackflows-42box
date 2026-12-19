$ErrorActionPreference = "Stop"

$dbDirectory = Join-Path $env:LOCALAPPDATA "PineaCam"
New-Item -ItemType Directory -Path $dbDirectory -Force | Out-Null

$env:CABINET_BRIDGE_HOST = "0.0.0.0"
$env:CABINET_BRIDGE_PORT = "8765"
$env:CABINET_DB_PATH = Join-Path $dbDirectory "inventory.db"

Write-Host "PineaCam cabinet server: port $env:CABINET_BRIDGE_PORT"
Write-Host "Database: $env:CABINET_DB_PATH"
Write-Host "Wi-Fi IPv4 addresses:"
Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred |
    Where-Object {
        $_.InterfaceAlias -notmatch "Loopback" -and
        $_.IPAddress -notlike "169.254.*"
    } |
    Select-Object InterfaceAlias, IPAddress |
    Format-Table -AutoSize
Write-Host "Press Ctrl+C to stop the server."

& py -3 (Join-Path $PSScriptRoot "cabinet_bridge.py")
exit $LASTEXITCODE
