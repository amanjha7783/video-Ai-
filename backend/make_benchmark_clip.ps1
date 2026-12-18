# Windows PowerShell 5.1, default System.Speech desktop voice and FFmpeg on PATH.
[CmdletBinding()]
param(
    [string]$Python = (Join-Path $PSScriptRoot '.venv313\Scripts\python.exe'),
    [string]$Destination = (Join-Path $env:TEMP ('videomind-fixture-' + [guid]::NewGuid().ToString('N')))
)
$ErrorActionPreference = 'Stop'
$folder = (New-Item -ItemType Directory -Path $Destination).FullName
$reference = 'Welcome to linear algebra. We will solve a simple equation. If x plus three equals seven, then x equals four. Check the result by adding three to four. The sum is seven.'
[System.IO.File]::WriteAllText((Join-Path $folder 'reference.txt'), $reference)
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voice.SetOutputToWaveFile((Join-Path $folder 'sample.wav'))
    $voice.Speak($reference)
} finally {
    $voice.Dispose()
}
Push-Location -LiteralPath $PSScriptRoot
try {
    & $Python -c "import sys,pathlib;sys.path.insert(0,'tests');from test_boards import board;pathlib.Path(sys.argv[1]).write_bytes(board('Linear algebra','x + 3 = 7','x = 4','4 + 3 = 7'))" (Join-Path $folder 'board.jpg')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create board fixture.' }
    ffmpeg -nostdin -hide_banner -loglevel error -n -loop 1 -framerate 10 -i (Join-Path $folder 'board.jpg') -i (Join-Path $folder 'sample.wav') -c:v libx264 -pix_fmt yuv420p -c:a aac -t 19.6 (Join-Path $folder 'sample.mp4')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create test video.' }
} finally {
    Pop-Location
}
Write-Output $folder
