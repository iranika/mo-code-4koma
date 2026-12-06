$ErrorActionPreference = 'Stop'

Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    $imagePaths = @('top/top.jpg', 'top/top.webp', 'top/archives', 'top/archives.json')
    & git add -- @imagePaths
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to stage top images (exit code $LASTEXITCODE)"
    }

    & git diff --cached --quiet -- @imagePaths
    $diffExitCode = $LASTEXITCODE
    if ($diffExitCode -eq 0) {
        Write-Host 'No top image or archive changes.'
    } elseif ($diffExitCode -eq 1) {
        $feedPath = Join-Path $PSScriptRoot 'feed.atom'
        $previousFeed = [IO.File]::ReadAllBytes($feedPath)
        try {
            & "$PSScriptRoot/update-feed.ps1"
            & git add -- top/feed.atom
            if ($LASTEXITCODE -ne 0) {
                throw "Failed to stage top feed (exit code $LASTEXITCODE)"
            }
            & git commit -m 'top: update image, archives and feed' -- @imagePaths top/feed.atom
            if ($LASTEXITCODE -ne 0) {
                throw "Failed to commit top update (exit code $LASTEXITCODE)"
            }
        } catch {
            # Keep a retry from adding the same feed entry twice.
            [IO.File]::WriteAllBytes($feedPath, $previousFeed)
            & git add -- top/feed.atom
            throw
        }
    } else {
        throw "Failed to compare top images (exit code $diffExitCode)"
    }

    # Also retry a previous successful commit whose push failed.
    & git push
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to push top update (exit code $LASTEXITCODE)"
    }
} finally {
    Pop-Location
}
