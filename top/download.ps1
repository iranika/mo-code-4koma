param(
    $url = "http://momoirocode.web.fc2.com"
)

$ErrorActionPreference = 'Stop'

$pageUri = [uri]($url.TrimEnd('/') + '/toppage.html')
$source = (Invoke-WebRequest -Uri $pageUri -MaximumRedirection 0 -Headers @{'Cache-Control' = 'no-cache'}).Images[0].src
if ([string]::IsNullOrWhiteSpace($source)) {
    throw "No top image found at $pageUri"
}
$imageUri = [uri]::new($pageUri, $source)
if ($imageUri.Scheme -notin @('http', 'https') -or
    $imageUri.Scheme -ne $pageUri.Scheme -or
    $imageUri.Authority -ne $pageUri.Authority) {
    throw "Top image must use the same HTTP origin as $pageUri"
}
$filename = [IO.Path]::GetFileName($imageUri.LocalPath)
if ([string]::IsNullOrWhiteSpace($filename)) {
    throw "No image filename in $imageUri"
}

$temporaryDirectory = New-Item -ItemType Directory -Path "$PSScriptRoot/.download-$([guid]::NewGuid())"
try {
    $download = Join-Path $temporaryDirectory.FullName 'top.jpg'
    $webp = Join-Path $temporaryDirectory.FullName 'top.webp'
    Invoke-WebRequest -Uri $imageUri -MaximumRedirection 0 -Headers @{'Cache-Control' = 'no-cache'} -OutFile $download

    $newHash = (Get-FileHash $download -Algorithm SHA256).Hash
    $oldHash = if (Test-Path "$PSScriptRoot/top.jpg") {
        (Get-FileHash "$PSScriptRoot/top.jpg" -Algorithm SHA256).Hash
    }
    Write-Host "Top image source $imageUri, SHA256 $newHash"

    if ($newHash -ne $oldHash -or !(Test-Path "$PSScriptRoot/top.webp")) {
        & ffmpeg -nostdin -hide_banner -loglevel error -y -i $download -frames:v 1 $webp
        if ($LASTEXITCODE -ne 0 -or !(Test-Path $webp)) {
            throw "FFmpeg failed to convert $imageUri (exit code $LASTEXITCODE)"
        }
        Copy-Item $webp "$PSScriptRoot/top.webp"
    }

    New-Item -ItemType Directory -Path "$PSScriptRoot/archives" -Force | Out-Null
    $archive = Join-Path "$PSScriptRoot/archives" $filename
    if ((Test-Path -LiteralPath $archive) -and
        (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $newHash) {
        $stem = [IO.Path]::GetFileNameWithoutExtension($filename)
        $extension = [IO.Path]::GetExtension($filename)
        $archive = Join-Path "$PSScriptRoot/archives" "$stem-$($newHash.ToLowerInvariant())$extension"
    }
    if (!(Test-Path -LiteralPath $archive)) {
        Copy-Item $download $archive
    }
    Copy-Item $download "$PSScriptRoot/top.jpg"
    & "$PSScriptRoot/generate-archivejson.ps1"

    if ($newHash -eq $oldHash) {
        Write-Host "Top image content unchanged. Archive files checked."
    } else {
        Write-Host "Top image content changed. Previous SHA256 $oldHash"
    }
} finally {
    Remove-Item $temporaryDirectory.FullName -Recurse -Force
}