# Windows.Media.Ocr wrapper: image -> JSON lines (text + union bbox in pixels)
# usage: powershell -NoProfile -ExecutionPolicy Bypass -File ocr_win.ps1 <img.png> <out.json>
param([string]$Img, [string]$Out)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
[Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime] > $null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime] > $null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] > $null

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Img)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) {
    $lang = New-Object Windows.Globalization.Language 'zh-Hans-CN'
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
}
if (-not $engine) {
    @{ error = 'no ocr engine' } | ConvertTo-Json | Out-File -Encoding utf8 $Out
    Write-Output 'no ocr engine'
    exit 2
}
$res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

$lines = New-Object System.Collections.ArrayList
foreach ($l in $res.Lines) {
    $words = @($l.Words)
    if ($words.Count -eq 0) { continue }
    $xs = @(); $ys = @(); $xe = @(); $ye = @()
    foreach ($w in $words) {
        $r = $w.BoundingRect
        $xs += [double]$r.X
        $ys += [double]$r.Y
        $xe += [double]$r.X + [double]$r.Width
        $ye += [double]$r.Y + [double]$r.Height
    }
    $x0 = ($xs | Measure-Object -Minimum).Minimum
    $y0 = ($ys | Measure-Object -Minimum).Minimum
    $x1 = ($xe | Measure-Object -Maximum).Maximum
    $y1 = ($ye | Measure-Object -Maximum).Maximum
    $null = $lines.Add([pscustomobject]@{
        text = $l.Text; x = $x0; y = $y0; w = ($x1 - $x0); h = ($y1 - $y0) })
}
$obj = [pscustomobject]@{
    lang = $engine.RecognizerLanguage.LanguageTag
    imgw = $bitmap.PixelWidth
    imgh = $bitmap.PixelHeight
    count = $lines.Count
    lines = $lines
}
$obj | ConvertTo-Json -Depth 5 | Out-File -Encoding utf8 $Out
Write-Output ('lines=' + $lines.Count + ' lang=' + $engine.RecognizerLanguage.LanguageTag)
