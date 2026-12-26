param(
    [string]$ImagePath,
    [switch]$Check
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime

[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]

$language = [Windows.Globalization.Language]::new('zh-Hans-CN')
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)

if ($Check) {
    @{
        available = ($null -ne $engine)
        engine = 'Windows.Media.Ocr zh-Hans-CN'
    } | ConvertTo-Json -Compress
    exit 0
}

if ($null -eq $engine) {
    throw 'Windows Simplified Chinese OCR is unavailable.'
}
if (-not (Test-Path -LiteralPath $ImagePath -PathType Leaf)) {
    throw 'OCR image file was not found.'
}

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.IsGenericMethod
})[0]

function Await-Result($WinRtOperation, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $task = $asTask.Invoke($null, @($WinRtOperation))
    $task.Wait()
    return $task.Result
}

$file = Await-Result ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream = Await-Result ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result = Await-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

$lines = @($result.Lines | ForEach-Object {
    @{
        text = $_.Text
        words = @($_.Words | ForEach-Object {
            @{
                text = $_.Text
                x = $_.BoundingRect.X
                y = $_.BoundingRect.Y
                width = $_.BoundingRect.Width
                height = $_.BoundingRect.Height
            }
        })
    }
})

@{
    text = $result.Text
    lines = $lines
} | ConvertTo-Json -Compress -Depth 8
