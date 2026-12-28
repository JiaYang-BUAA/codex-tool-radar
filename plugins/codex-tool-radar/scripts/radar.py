"""Entrypoint runnable from any working directory."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Windows resolves the sender name and icon from an unpackaged app ID.
# The PowerShell source is constant. Only bounded local status strings are
# passed as data, never interpolated into code, registry paths or markup.
_SHOW_NOTICE = r"""
$ErrorActionPreference = 'Stop'
$id = 'JiaYang.CodexToolRadar'
$name = '工具雷达'
$key = "HKCU:\Software\Classes\AppUserModelId\$id"
$icon = Join-Path $env:LOCALAPPDATA 'JiaYang\CodexToolRadar\notification-dark.png'
if (Test-Path -LiteralPath $key) {
    $current = Get-ItemProperty -LiteralPath $key
    $old = Join-Path $env:LOCALAPPDATA 'JiaYang\CodexToolRadar\notification.png'
    if ($current.DisplayName -ne $name -or $current.IconUri -notin @($old,$icon)) { exit 4 }
}
if (!(Test-Path -LiteralPath $icon)) {
    Add-Type -AssemblyName System.Drawing
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($icon))
    $bmp = [Drawing.Bitmap]::new(96,96)
    $g = [Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'
    $navy = [Drawing.SolidBrush]::new([Drawing.Color]::FromArgb(13,32,59))
    $blue = [Drawing.SolidBrush]::new([Drawing.Color]::FromArgb(151,200,255))
    $pen = [Drawing.Pen]::new($blue,6)
    try {
        $g.FillEllipse($navy,0,0,96,96)
        $g.DrawEllipse($pen,9,9,78,78)
        $g.DrawEllipse($pen,27,27,42,42)
        $pen.Color = [Drawing.Color]::FromArgb(217,237,255)
        $pen.Width = 9
        $pen.EndCap = 'Round'
        $g.DrawLine($pen,48,48,78,18)
        $g.FillEllipse([Drawing.Brushes]::White,41,41,14,14)
        $bmp.Save($icon,[Drawing.Imaging.ImageFormat]::Png)
    } finally { $pen.Dispose(); $navy.Dispose(); $blue.Dispose(); $g.Dispose(); $bmp.Dispose() }
}
if ($current.IconUri -ne $icon) {
    $app = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey("Software\Classes\AppUserModelId\$id")
    try {
        $app.SetValue('DisplayName',$name)
        $app.SetValue('IconUri',$icon)
    } finally { $app.Dispose() }
}
$manager = [Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]
$notifier = $manager::CreateToastNotifier($id)
[void][Windows.UI.Notifications.NotificationSetting,Windows.UI.Notifications,ContentType=WindowsRuntime]
if ([int]$notifier.Setting -ne 0) { exit 2 }
$doc = [Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime]::new()
$doc.LoadXml('<toast><visual><binding template="ToastGeneric"><text/><text/></binding></visual><audio silent="true"/></toast>')
$text = $doc.GetElementsByTagName('text')
$text.Item(0).InnerText = $env:RADAR_NOTICE_TITLE
$text.Item(1).InnerText = $env:RADAR_NOTICE_BODY
$toast = [Windows.UI.Notifications.ToastNotification,Windows.UI.Notifications,ContentType=WindowsRuntime]::new($doc)
$toast.Tag = 'recommendation'
$toast.ExpirationTime = [DateTimeOffset]::Now.AddHours(12)
$notifier.Show($toast)
"""


def _desktop_notice(home, run_id, delay, title, body):
    import os
    import subprocess
    import time
    from radar.scheduler import notice_pending
    time.sleep(min(32, max(0, int(delay))))
    if not notice_pending(Path(home)/'tool-radar', run_id):
        return 1
    ps = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    if not ps.is_absolute() or not ps.is_file():
        return 4
    process = subprocess.run(
        [str(ps), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', _SHOW_NOTICE],
        env=dict(os.environ, RADAR_NOTICE_TITLE=title, RADAR_NOTICE_BODY=body),
        timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    # Distinguish API submission (0) from a visible banner. Windows decides
    # whether to display it based on notification permissions and Do Not Disturb.
    return {0: 3, 2: 2}.get(process.returncode, 4)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--desktop-notice'] and len(sys.argv) == 7:
        raise SystemExit(_desktop_notice(*sys.argv[2:]))
    from radar.cli import main
    raise SystemExit(main())
