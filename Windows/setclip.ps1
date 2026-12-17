param([Parameter(Mandatory=$true)][string]$Text)
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Clipboard]::SetText($Text)
Start-Sleep -Milliseconds 500
$actual = [System.Windows.Forms.Clipboard]::GetText()
if ($actual -ne $Text) { Write-Output "CLIPBOARD_MISMATCH"; exit 1 }
Write-Output 'CLIPBOARD_SET'
