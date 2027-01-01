@echo off
setlocal
where uv.exe >nul 2>&1
if errorlevel 1 (
    echo Install uv from https://docs.astral.sh/uv/ and try again.
    if /I "%~1"=="--prepare" exit /b 1
    pause
    exit /b 1
)
set "BM_REVISION=47b19f83937e0d69943b68c5052ddd7064d55a05"
set "BM_SHA256=97525d0c98e5e6c6aa1f12f6cb77d95d560e63246863535d38544fb4cbc4e6b4"
set "BM_ARCHIVE=%LOCALAPPDATA%\phone-harness\BetterMirroring\%BM_REVISION%.zip"
rem Use .NET directly so verification also works without PowerShell utility modules.
powershell.exe -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference = 'Stop'; $file = $env:BM_ARCHIVE;" ^
  "function Verify-Archive($path) {" ^
  "  $stream = [IO.File]::OpenRead($path); $sha = [Security.Cryptography.SHA256]::Create();" ^
  "  try { $digest = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }" ^
  "  finally { $stream.Dispose(); $sha.Dispose() }" ^
  "  if ($digest -ne $env:BM_SHA256) { throw ('Checksum failed for ' + $path + '. Remove the invalid file and retry.') }" ^
  "};" ^
  "if ([IO.File]::Exists($file)) { Verify-Archive $file } else {" ^
  "  $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($file));" ^
  "  $tmp = $file + [IO.Path]::GetRandomFileName();" ^
  "  $client = [Net.WebClient]::new();" ^
  "  try {" ^
  "    $client.DownloadFile(('https://github.com/phone-harness/phone-harness/archive/' + $env:BM_REVISION + '.zip'), $tmp);" ^
  "    Verify-Archive $tmp;" ^
  "    [IO.File]::Move($tmp, $file)" ^
  "  } finally { $client.Dispose(); [IO.File]::Delete($tmp) }" ^
  "}"
if errorlevel 1 goto failed
if /I "%~1"=="--prepare" (
    echo "%BM_ARCHIVE%"
    exit /b 0
)
uv tool run --python 3.12 --from "%BM_ARCHIVE%" phone-harness iphone preview
if not errorlevel 1 exit /b 0
:failed
if /I "%~1"=="--prepare" exit /b 1
echo BetterMirroring could not open. Check Chrome and your internet connection.
pause
exit /b 1
