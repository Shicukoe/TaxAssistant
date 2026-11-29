# Do toc do tho cua model viet (Qwen3.5-2B) tren CPU may chu (TaxAssistant). Khong cai gi, khong can quyen admin.
#
#   Mo PowerShell tren Windows cua may chu, chay tu thu muc repo:
#        powershell -ExecutionPolicy Bypass -File scripts\measure_model_speed.ps1
#   Ket qua: E:\taxassistant-bench\ket_qua.txt
#
# Tai khoang 1,3 GB vao E:\taxassistant-bench (llama.cpp b12359 ban CPU cho Windows, file Qwen3.5-2B cua unsloth),
# kiem SHA-256 tung file. Da chep san file .gguf vao thu muc do thi khong tai lai.
# Do bang llama-bench voi cung co nhu server: 4 luong, flash attention, KV cache q8_0.
#   pp2048 = toc do doc 2.048 token ngu canh (token/giay); tg128 = toc do viet 128 token (token/giay).
# Thoi gian mot cau ~ token ngu canh / pp2048 + token viet / tg128. Dung app truoc (docker compose stop llm embed web)
# de so do khong bi chia CPU. Tong thoi gian khoang 10 phut.

$ErrorActionPreference = "Stop"
$root = "E:\taxassistant-bench"
New-Item -ItemType Directory -Force $root | Out-Null
Set-Location $root

$files = @(
    @{ Name = "llama-b12359-bin-win-cpu-x64.zip"
       Url  = "https://github.com/ggml-org/llama.cpp/releases/download/b12359/llama-b12359-bin-win-cpu-x64.zip"
       Sha  = "837c1655e87df3b66989f4be33a792a1399c785bf259038dc75c900096683e69" },
    @{ Name = "Qwen3.5-2B-Q4_K_M.gguf"
       Url  = "https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf"
       Sha  = "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223" }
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

$bench = "$root\llama-b12359\llama-bench.exe"
if (-not (Test-Path $bench)) {
    Expand-Archive -Force "$root\llama-b12359-bin-win-cpu-x64.zip" "$root\llama-b12359"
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

foreach ($model in @("Qwen3.5-2B-Q4_K_M.gguf")) {
    Write-Host "Dang do $model (vai phut) ..."
    "== $model" | Out-File $out -Append -Encoding utf8
    & $bench -m "$root\$model" -t 4 -p 2048 -n 128 -fa on -ctk q8_0 -ctv q8_0 -r 2 -o md 2>&1 |
        Where-Object { $_ -match "^\|" -or $_ -match "error|failed" } |
        Tee-Object -FilePath $out -Append
    $free = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 1)
    "RAM trong sau khi do: $free GB" | Out-File $out -Append -Encoding utf8
    "" | Out-File $out -Append -Encoding utf8
}

Write-Host ""
Write-Host "Xong. Gui lai file: $out"
Get-Content $out
