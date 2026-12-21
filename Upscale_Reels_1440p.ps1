# --- Configuration ---
$InputFolder  = "C:\Comfy\ComfyUI\output\Ohlsen Family Memories Reels\_YouTube_Staged"
$OutputFolder = Join-Path $InputFolder "1440p"
$Filter       = "*.mp4"

# Verify input folder exists
if (-not (Test-Path $InputFolder)) {
    Write-Host "Folder not found: $InputFolder" -ForegroundColor Red
    exit
}

# Create output subfolder if it doesn't exist
if (-not (Test-Path $OutputFolder)) {
    New-Item -ItemType Directory -Path $OutputFolder | Out-Null
}

# Gather MP4 files (excluding anything already suffixed with _1440p)
$Files = Get-ChildItem -Path $InputFolder -Filter $Filter -File |
         Where-Object { $_.BaseName -notlike "*_1440p" }

if ($Files.Count -eq 0) {
    Write-Host "No MP4 files found in $InputFolder" -ForegroundColor Yellow
    exit
}

$Total = $Files.Count
$Index = 0

foreach ($File in $Files) {
    $Index++
    $OutName = "$($File.BaseName)_1440p.mp4"
    $OutPath = Join-Path $OutputFolder $OutName

    if (Test-Path $OutPath) {
        Write-Host "[$Index/$Total] Skipping (already exists): $OutName" -ForegroundColor DarkGray
        continue
    }

    Write-Host "[$Index/$Total] Upscaling: $($File.Name) -> $OutName" -ForegroundColor Cyan
    $Stopwatch = [System.Diagnostics.Stopwatch]::StartNew()

    $FfmpegArgs = @(
        "-hide_banner"
        "-loglevel", "warning"
        "-stats"
        "-i", $File.FullName
        "-vf", "scale=2160:1440:flags=lanczos"
        "-c:v", "h264_nvenc"
        "-preset", "p7"
        "-rc", "vbr"
        "-cq", "16"
        "-b:v", "0"
        "-pix_fmt", "yuv420p"
        "-c:a", "copy"
        "-movflags", "+faststart"
        $OutPath
    )

    & ffmpeg @FfmpegArgs

    $Stopwatch.Stop()
    if ($LASTEXITCODE -eq 0) {
        $Elapsed = $Stopwatch.Elapsed.ToString("mm\:ss")
        Write-Host "[$Index/$Total] Done in $Elapsed" -ForegroundColor Green
    } else {
        Write-Host "[$Index/$Total] Failed on $($File.Name) (exit code $LASTEXITCODE)" -ForegroundColor Red
    }
}

Write-Host "`nAll done! Files saved to: $OutputFolder" -ForegroundColor Green
