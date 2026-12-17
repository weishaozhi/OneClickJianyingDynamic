param([Parameter(Mandatory=$true)][string]$ImagePath,[Parameter(Mandatory=$true)][string]$Name)
$ImagePath=[System.IO.Path]::GetFullPath($ImagePath)
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$generic=([System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Await($op,[type]$t){$m=$generic.MakeGenericMethod($t);$task=$m.Invoke($null,@($op));$task.Wait();return $task.Result}
$file=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream=Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language('zh-CN')))
$result=Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
foreach($line in $result.Lines){$words=@($line.Words | Where-Object{[int]$_.BoundingRect.Y -gt 600}); if($words.Count){$text=(($words|ForEach-Object{$_.Text}) -join '').Trim(); if($text -eq $Name -or $text.Replace('．','.') -eq $Name.Replace('．','.')){$r=$words[0].BoundingRect; $last=$words[-1].BoundingRect; $cy=[int](($r.Y+$r.Height/2+$last.Y+$last.Height/2)/2); Write-Output ("{0}|{1}|{2}" -f $text,[int](($r.X+$r.Width/2+$last.X+$last.Width/2)/2),($cy+70))}}}
