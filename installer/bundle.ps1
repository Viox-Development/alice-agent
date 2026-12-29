# Builds the folder ALICE-Setup.exe ships (installer/alice.iss), from uv.lock:
#   <Out>\           ALICE's source
#   <Out>\python\    its own Python (a standalone build, nothing installed system-wide)
#   <Out>\.venv\     every package of the features below, pinned by uv.lock
#   <Out>\constraints.txt   the same pins, so features added later in the app (pip) get the tested versions
#   <Out>\.alice-packaged   which release this is and which lock it was built from (alice/pkgupdate.py)
# The installer only unpacks it and fixes the venv's Python path: no winget, git, pip or internet on the user's PC.
#
#   powershell -ExecutionPolicy Bypass -File installer\bundle.ps1 -Out dist\app -Tag v0.6.0
param([string]$Out = "dist\app", [string]$Tag = "", [string]$Python = "3.11", [switch]$SkipSource)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repo
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "uv is needed to build the bundle (https://docs.astral.sh/uv/)" }

# Features ALICE-Setup.exe ships ready to use. "voice" includes local Whisper (faster-whisper): the default voice config
# needs it for "Hey Alice" (#1189); the wizard downloads its models when Voice is picked. The big optional one
# (Chatterbox) stays in the app, which installs it with pip against constraints.txt.
$extras = @("app", "computer", "browser", "core", "voice", "home")

New-Item -ItemType Directory -Force $Out | Out-Null
$Out = (Resolve-Path $Out).Path

if (-not $SkipSource) {
    # The committed source only (no local files, history, tests or build leftovers): what git archive gives.
    $zip = Join-Path ([IO.Path]::GetTempPath()) ("alice-src-" + [guid]::NewGuid() + ".zip")
    git archive --format=zip -o $zip HEAD -- . ":!tests" ":!android" ":!evals/tasks" ":!docs/media" ":!.github" ":!.claude"
    if ($LASTEXITCODE -ne 0) { throw "git archive failed" }
    # Zip, not tar: Windows' bsdtar skips git's long-name tar entries, and a GNU tar from Git reads "C:\" as a host.
    Expand-Archive -LiteralPath $zip -DestinationPath $Out -Force
    Remove-Item -Force $zip
}

# 1. Python: a uv-managed standalone build, copied into the install.
uv python install $Python
if ($LASTEXITCODE -ne 0) { throw "uv python install failed" }
$pyexe = (uv python find $Python --managed-python | Select-Object -Last 1).Trim()
$pyhome = Split-Path -Parent $pyexe
if (Test-Path "$Out\python") { Remove-Item -Recurse -Force "$Out\python" }
Copy-Item -Recurse $pyhome "$Out\python"
# uv marks its own Pythons as "externally managed"; this copy belongs to ALICE, pip may install into its venv.
Get-ChildItem "$Out\python" -Recurse -Filter EXTERNALLY-MANAGED | Remove-Item -Force

# 2. The venv on that Python, with pip (the setup wizard still adds the big optional features).
if (Test-Path "$Out\.venv") { Remove-Item -Recurse -Force "$Out\.venv" }
uv venv "$Out\.venv" --python "$Out\python\python.exe" --relocatable --seed --quiet
if ($LASTEXITCODE -ne 0) { throw "uv venv failed" }

# 3. Exactly the locked packages. ALICE itself is an editable install: updates replace the source next to it.
$env:UV_PROJECT_ENVIRONMENT = "$Out\.venv"
$args_ = @("sync", "--frozen", "--no-dev", "--link-mode", "copy", "--compile-bytecode")
foreach ($e in $extras) { $args_ += @("--extra", $e) }
uv @args_
if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }
Remove-Item Env:UV_PROJECT_ENVIRONMENT

# The editable install points at the build folder (a .pth with its path, or setuptools' import finder that maps
# "alice" to it). Replace both with a relative path, "three folders up" (site-packages -> the install), so it works
# wherever the installer puts ALICE.
$site = "$Out\.venv\Lib\site-packages"
Get-ChildItem $site -Filter "__editable__*alice_harness*" | Remove-Item -Force
Get-ChildItem $site -Filter "*.pth" | Where-Object { (Get-Content $_.FullName -Raw) -match [regex]::Escape($repo) } |
    Remove-Item -Force
[IO.File]::WriteAllText("$site\_alice_source.pth", "../../..")
Get-ChildItem "$site" -Recurse -Filter direct_url.json | Where-Object { $_.FullName -match "alice_harness" } | Remove-Item -Force

# 4. Pins for later pip installs, and the build stamp.
uv export --frozen --no-hashes --no-dev --all-extras --no-emit-project --quiet -o "$Out\constraints.txt"
if ($LASTEXITCODE -ne 0) { throw "uv export failed" }
$lock = (Get-FileHash -Algorithm SHA256 uv.lock).Hash.ToLower()
$version = if ($Tag) { $Tag } else { "v" + ((Select-String -Path pyproject.toml -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value) }
[IO.File]::WriteAllText("$Out\.alice-packaged",
    (@{ tag = $version; lock = $lock; python = $Python; extras = $extras } | ConvertTo-Json -Compress))

# 5. Does it start? The same imports the updater's smoke test checks, run from inside the bundle (from the repo,
# python -c would import the repo's own alice).
Push-Location $Out
& "$Out\.venv\Scripts\python.exe" -c "import alice, sys; assert alice.__file__.startswith(sys.argv[1]), alice.__file__; import alice.cli, alice.agent, alice.app.server, alice.core.service, webview, mss, playwright, pystray, sounddevice, sherpa_onnx, faster_whisper; print('bundle ok')" $Out
$code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { throw "the bundled ALICE does not start" }
$mb = [math]::Round(((Get-ChildItem $Out -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB)
Write-Host "Bundle: $Out ($mb MB, $version)"
