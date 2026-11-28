# Do toc do Qwen3.5-2B va Qwen3.5-4B tren CPU may host (TaxAssistant). Khong cai gi, khong can quyen admin.
#
#   Mo PowerShell tren Windows cua may host (docs/dung-may-chu.md, buoc D), chay tu thu muc repo:
#        powershell -ExecutionPolicy Bypass -File scripts\measure_model_speed.ps1
#   Ket qua: E:\taxassistant-bench\ket_qua.txt
#
# Tai khoang 4 GB vao E:\taxassistant-bench (llama.cpp b11796 ban CPU cho Windows + 2 file model cua unsloth), kiem
# SHA-256 tung file. Da chep san 2 file .gguf vao thu muc do thi khong tai lai.
# Do bang llama-bench voi cung co nhu server: 4 luong, flash attention, KV cache q8_0.
#   pp2048 = toc do doc 2.048 token ngu canh (token/giay); tg128 = toc do viet 128 token (token/giay).
# Tong thoi gian khoang 20-40 phut. Dong cac chuong trinh khac de so do dung.

$ErrorActionPreference = "Stop"
$root = "E:\taxassistant-bench"
New-Item -ItemType Directory -Force $root | Out-Null
Set-Location $root

$files = @(
    @{ Name = "llama-b11796-bin-win-cpu-x64.zip"
       Url  = "https://github.com/ggml-org/llama.cpp/releases/download/b11796/llama-b11796-bin-win-cpu-x64.zip"
       Sha  = "d3ae3e9f395175b5a1cf8e9a82bbc92d21c1f44201dd0321f0196f8a4d2d0b69" },
    @{ Name = "Qwen3.5-2B-Q4_K_M.gguf"
       Url  = "https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf"
       Sha  = "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223" },
    @{ Name = "Qwen3.5-4B-Q4_K_M.gguf"
       Url  = "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-Q4_K_M.gguf"
       Sha  = "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4" }
)

foreach ($file in $files) {
    $path = Join-Path $root $file.Name
    $ok = (Test-Path $path) -and ((Get-FileHash $path -Algorithm SHA256).Hash -eq $file.Sha)
    if (-not $ok) {
        Write-Host "Dang tai $($file.Name) ..."
        curl.exe -L --fail --retry 3 -o $path $file.Url
        if ($LASTEXITCODE -ne 0) { throw "Tai loi: $($file.Url)" }
        if ((Get-FileHash $path -Algorithm SHA256).Hash -ne $file.Sha) { throw "Sai SHA-256: $($file.Name) - xoa file va chay lai" }
    }
    Write-Host "OK $($file.Name)"
}

if (-not (Test-Path "$root\llama\llama-bench.exe")) {
    Expand-Archive -Force "$root\llama-b11796-bin-win-cpu-x64.zip" "$root\llama"
}

$out = Join-Path $root "ket_qua.txt"
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$os = Get-CimInstance Win32_OperatingSystem
@(
    "May: $env:COMPUTERNAME  ngay $(Get-Date -Format 'yyyy-MM-dd HH:mm')"
    "CPU: $($cpu.Name)  nhan $($cpu.NumberOfCores)  luong $($cpu.NumberOfLogicalProcessors)"
    "RAM: tong $([math]::Round($os.TotalVisibleMemorySize / 1MB, 1)) GB  trong luc bat dau $([math]::Round($os.FreePhysicalMemory / 1MB, 1)) GB"
    ""
) | Out-File $out -Encoding utf8

foreach ($model in "Qwen3.5-2B-Q4_K_M.gguf", "Qwen3.5-4B-Q4_K_M.gguf") {
    Write-Host "Dang do $model (vai phut) ..."
    "== $model" | Out-File $out -Append -Encoding utf8
    & "$root\llama\llama-bench.exe" -m "$root\$model" -t 4 -p 2048 -n 128 -fa on -ctk q8_0 -ctv q8_0 -r 2 -o md 2>&1 |
        Where-Object { $_ -match "^\|" -or $_ -match "error|failed" } |
        Tee-Object -FilePath $out -Append
    $free = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 1)
    "RAM trong sau khi do: $free GB" | Out-File $out -Append -Encoding utf8
    "" | Out-File $out -Append -Encoding utf8
}

Write-Host ""
Write-Host "Xong. Gui lai file: $out"
Get-Content $out
