param([Parameter(Mandatory=$true)][string]$ImagePath)
$ImagePath = [System.IO.Path]::GetFullPath($ImagePath)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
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
$words=@()
foreach($line in $result.Lines){$words += $line.Words}
$cur=@()
foreach($w in $words){
  $t=$w.Text.Trim()
  if(-not $t){continue}
  if('复合片段替换'.Contains($t)){
    if($cur.Count -ge 4 -or ($cur.Count -gt 0 -and [Math]::Abs($cur[-1].BoundingRect.Y - $w.BoundingRect.Y) -gt 10)){$cur=@()}
    $cur += $w
    if($cur.Count -eq 4){$text=($cur|ForEach-Object{$_.Text}) -join ''; $r=$cur[0].BoundingRect; Write-Output ("{0}|{1}|{2}" -f $text,[int]($r.X+$r.Width/2),[int]($r.Y+$r.Height/2)); $cur=@()}
  } else {$cur=@()}
}
