<#
Publish a new version as a GitHub release. The installed apps find it on their next start.

1. Raise VERSION in imagesorter/version.py (e.g. 1.0.0 -> 1.1.0) and commit everything.
2. .\release.ps1 -Notes "Was ist neu (wird deiner Freundin in der App angezeigt)"
#>
param(
    [Parameter(Mandatory = $true)][string]$Notes
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$version = (Select-String -Path 'imagesorter\version.py' -Pattern '"(.+)"').Matches[0].Groups[1].Value
$tag = "v$version"

if (git status --porcelain) { throw 'Es gibt noch nicht committete Änderungen. Bitte erst committen.' }
if (git tag --list $tag) { throw "Version $version gibt es schon. Bitte VERSION in imagesorter\version.py erhöhen." }

New-Item -ItemType Directory -Force dist | Out-Null
$zip = 'dist\Fotoverwaltung.zip'
git archive --format zip --prefix Fotoverwaltung/ -o $zip HEAD
if ($LASTEXITCODE -ne 0) { throw 'ZIP konnte nicht erstellt werden.' }

$branch = git branch --show-current
git tag $tag
git push origin $branch $tag
if ($LASTEXITCODE -ne 0) { throw 'Push fehlgeschlagen.' }
gh release create $tag $zip --title "Version $version" --notes $Notes
if ($LASTEXITCODE -ne 0) { throw 'Release konnte nicht erstellt werden.' }
Write-Host "Version $version veröffentlicht." -ForegroundColor Green
