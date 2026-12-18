# 本机个人环境启动脚本
$ErrorActionPreference = "Stop"
$python = "D:\HackFlows\05-Python环境\Scripts\python.exe"
$entry = Join-Path $PSScriptRoot "实验台.pyw"
if (-not (Test-Path -LiteralPath $python)) { throw "找不到原实验环境 Python: $python" }
if (-not (Test-Path -LiteralPath $entry)) { throw "找不到实验台程序: $entry" }
& $python $entry
