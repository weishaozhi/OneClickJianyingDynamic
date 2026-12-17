Add-Type @"
using System; using System.Runtime.InteropServices; using System.Text;
public class W5 {
 [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc p, IntPtr l);
 public delegate bool EnumProc(IntPtr h,IntPtr l);
 [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h,StringBuilder s,int n);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int c);
 [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
}
"@
$cb=[W5+EnumProc]{param($h,$l) $sb=New-Object System.Text.StringBuilder 512; [W5]::GetWindowText($h,$sb,512)|Out-Null; if($sb.ToString() -eq '剪映专业版' -and [W5]::IsWindowVisible($h)){[W5]::ShowWindow($h,3)|Out-Null; [W5]::BringWindowToTop($h)|Out-Null; [W5]::SetForegroundWindow($h)|Out-Null}; return $true}
[W5]::EnumWindows($cb,[IntPtr]::Zero)|Out-Null
Start-Sleep -Milliseconds 800
'ACTIVATED'
