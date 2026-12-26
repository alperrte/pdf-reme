# Değiştirilmemiş uygulamayı ekrandaki düğmelerle süren yardımcılar.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms, System.Drawing
$UIA = [System.Windows.Automation.AutomationElement]
$Tree = [System.Windows.Automation.TreeScope]
$HostsFile = "$env:SystemRoot\System32\drivers\etc\hosts"
$HostNames = 'api.github.com', 'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'
New-Item -ItemType Directory -Force shots | Out-Null

function Save-Shot($name) {
    $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
    [System.Drawing.Graphics]::FromImage($bmp).CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
    $bmp.Save("$PWD\shots\$name.png"); $bmp.Dispose()
}
function Start-FakeGitHub {
    $ssl = 'C:\Program Files\Git\usr\bin\openssl.exe'
    New-Item -ItemType Directory -Force tls | Out-Null
    $names = ($HostNames | ForEach-Object { "DNS:$_" }) -join ','
    Set-Content tls\leaf.ext "subjectAltName=$names`nextendedKeyUsage=serverAuth`nbasicConstraints=CA:FALSE"
    & $ssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj '/CN=PDF-REME trial root' -keyout tls\root.key -out tls\root.pem 2>$null
    & $ssl req -newkey rsa:2048 -nodes -subj '/CN=github.com' -keyout tls\leaf.key -out tls\leaf.csr 2>$null
    & $ssl x509 -req -in tls\leaf.csr -CA tls\root.pem -CAkey tls\root.key -CAcreateserial -days 2 -extfile tls\leaf.ext -out tls\leaf.pem 2>$null
    Import-Certificate tls\root.pem -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
    Set-Mode '0.0.1' 'error'
    $python = (Get-Command python).Source
    $script:Server = Start-Process $python "-u $PSScriptRoot\fake_github.py packages state.json tls\leaf.pem tls\leaf.key server.log" -PassThru -WindowStyle Hidden -RedirectStandardError server.err
    $script:Server.Id | Set-Content server.pid
    $lines = $HostNames | ForEach-Object { "127.0.0.1 $_" }
    Add-Content $HostsFile ("`r`n" + ($lines -join "`r`n"))
    ipconfig /flushdns | Out-Null
    Start-Sleep 3
    $code = & curl.exe -s -o NUL -w '%{http_code}' --ssl-no-revoke https://api.github.com/repos/alperrte/pdf-reme/releases/latest
    Write-Host "denetimli yanıt: $code"
    if ($code -ne '503') { Get-Content server.log, server.err; throw 'Denetimli sunucu yanıt vermiyor' }
}
function Stop-FakeGitHub { Stop-Process -Id (Get-Content server.pid) -Force -ErrorAction SilentlyContinue }
function Set-Mode($version, $mode) {
    @{ version = $version; mode = $mode } | ConvertTo-Json | Set-Content state.json -Encoding utf8
    Write-Host "-- yayın: $version ($mode)"
}
function Get-Windows($processId) {
    $c = New-Object System.Windows.Automation.PropertyCondition $UIA::ProcessIdProperty, $processId
    @($UIA::RootElement.FindAll($Tree::Children, $c))
}
function Find-Element($processId, $name, $type = 'Button') {
    $control = [System.Windows.Automation.ControlType]::$type
    foreach ($w in Get-Windows $processId) {
        $c = New-Object System.Windows.Automation.AndCondition @(
            (New-Object System.Windows.Automation.PropertyCondition $UIA::ControlTypeProperty, $control),
            (New-Object System.Windows.Automation.PropertyCondition $UIA::IsEnabledProperty, $true),
            (New-Object System.Windows.Automation.PropertyCondition $UIA::IsOffscreenProperty, $false))
        foreach ($e in $w.FindAll($Tree::Descendants, $c)) {
            try { if ($e.Current.Name -match $name) { return $e } } catch { }
        }
    }
}
function Get-Texts($processId) {
    $c = New-Object System.Windows.Automation.PropertyCondition $UIA::IsOffscreenProperty, $false
    foreach ($w in Get-Windows $processId) {
        foreach ($e in $w.FindAll($Tree::Descendants, $c)) {
            try { if ($e.Current.Name) { "[$($e.Current.ControlType.ProgrammaticName -replace 'ControlType.')] $($e.Current.Name)" } } catch { }
        }
    }
}
function Wait-Element($processId, $name, $seconds = 60, $type = 'Button') {
    $deadline = (Get-Date).AddSeconds($seconds)
    do {
        $e = Find-Element $processId $name $type
        if ($e) { return $e }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    Save-Shot "yok-$($name -replace '[^\w]', '_')"
    Get-Texts $processId | Select-Object -First 80 | Out-Host
    throw "'$name' ekranda yok"
}
function Press($processId, $name, $seconds = 60, $type = 'Button') {
    $e = Wait-Element $processId $name $seconds $type
    Write-Host "   düğme: $($e.Current.Name)"
    # Invoke, açılan modal pencere kapanana kadar dönmeyebilir; gerçek tıklama kullanılır.
    $r = $e.Current.BoundingRectangle
    [System.Windows.Forms.Cursor]::Position = [System.Drawing.Point]::new([int]($r.X + $r.Width / 2), [int]($r.Y + $r.Height / 2))
    Start-Sleep -Milliseconds 200
    [Trial.Mouse]::Click()
    Start-Sleep -Milliseconds 700
}
Add-Type -Namespace Trial -Name Mouse -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("user32.dll")] static extern void mouse_event(uint f, uint x, uint y, uint d, System.UIntPtr e);
public static void Click() { mouse_event(2, 0, 0, 0, System.UIntPtr.Zero); mouse_event(4, 0, 0, 0, System.UIntPtr.Zero); }
'@
# Kurulum pencereleri UI Automation'da düğmelerini göstermez; Win32 ile okunur ve basılır.
Add-Type -TypeDefinition @'
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public static class SetupWindow {
    delegate bool Each(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(Each f, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr p, Each f, IntPtr l);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32.dll")] static extern int GetDlgCtrlID(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetParent(IntPtr h);
    [DllImport("user32.dll")] static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr w, StringBuilder l, uint f, uint t, out IntPtr r);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    static string Text(IntPtr h) { var s = new StringBuilder(2048); IntPtr r; SendMessageTimeout(h, 13, (IntPtr)2048, s, 2, 1000, out r); return s.ToString(); }
    static string Class(IntPtr h) { var s = new StringBuilder(256); GetClassName(h, s, 256); return s.ToString(); }
    public class Item { public IntPtr Handle; public string Class; public string Text; public bool Enabled; }
    public static List<Item> Read(int pid) {
        var all = new List<Item>();
        Each add = (h, l) => { if (IsWindowVisible(h)) all.Add(new Item { Handle = h, Class = Class(h), Text = Text(h), Enabled = IsWindowEnabled(h) }); return true; };
        EnumWindows((h, l) => { uint p; GetWindowThreadProcessId(h, out p); if (p == pid && IsWindowVisible(h)) { add(h, l); EnumChildWindows(h, add, IntPtr.Zero); } return true; }, IntPtr.Zero);
        return all;
    }
    public static void Press(IntPtr b) { PostMessage(GetParent(b), 0x111, (IntPtr)(GetDlgCtrlID(b) & 0xffff), b); }
}
'@
function Invoke-SetupButton($version, $name, $shot) {
    foreach ($p in @(Get-Process "PDF-REME-v$version-Setup*" -ErrorAction SilentlyContinue)) {
        $items = [SetupWindow]::Read($p.Id)
        $b = $items | Where-Object { $_.Enabled -and $_.Class -match 'Button' -and ($_.Text -replace '&') -match $name } | Select-Object -First 1
        if (-not $b) { continue }
        Save-Shot $shot
        Write-Host "   kurulum penceresi: $(($items.Text | Where-Object { $_ }) -join ' | ')"
        Write-Host "   kurulum düğmesi: $($b.Text)"
        [SetupWindow]::Press($b.Handle); Start-Sleep 1
        return $true
    }
    return $false
}
function Get-App($exe) {
    Get-Process PDF-REME -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe -and $_.MainWindowHandle -ne 0 } | Select-Object -First 1
}
function Open-App($exe) {
    Start-Process $exe | Out-Null
    $deadline = (Get-Date).AddSeconds(120)
    do { Start-Sleep 1; $p = Get-App $exe } until ($p -or (Get-Date) -gt $deadline)
    if (-not $p) { Save-Shot 'acilmadi'; throw 'Uygulama açılmadı' }
    Start-Sleep 6
    (Get-App $exe).Id
}
function Close-App($exe) {
    foreach ($p in @(Get-Process PDF-REME -ErrorAction SilentlyContinue | Where-Object Path -eq $exe)) {
        [void]$p.CloseMainWindow()
        if (-not $p.WaitForExit(20000)) { Stop-Process -Id $p.Id -Force; Write-Host '   (zorla kapatıldı)' }
    }
}
function Get-Version($exe) { if (Test-Path $exe) { (Get-Item $exe).VersionInfo.ProductVersion } }
function Wait-Updated($exe, $version, $old, $seconds = 300) {
    $deadline = (Get-Date).AddSeconds($seconds); $n = 0
    do {
        Start-Sleep 2
        if (($n++ % 6) -eq 0) { Save-Shot "gecis-$version-$('{0:d2}' -f $n)" }
        $p = Get-App $exe
        if ($p -and $p.Id -ne $old -and (Get-Version $exe).StartsWith($version)) {
            Start-Sleep 8; Save-Shot "yeni-$version"
            Write-Host "   $version kendiliğinden açıldı (süreç $($p.Id))"
            return $p.Id
        }
    } while ((Get-Date) -lt $deadline)
    Save-Shot "guncellenmedi-$version"
    throw "$version açılmadı; dosya sürümü $(Get-Version $exe)"
}
function Assert-NoBrowser {
    $b = @(Get-Process msedge, chrome, firefox, iexplore -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0)
    if ($b) { Save-Shot 'tarayici'; throw "Tarayıcı açıldı: $($b.ProcessName -join ', ')" }
    if (Select-String -Path server.log -Pattern '/releases/tag/' -SimpleMatch -Quiet) { throw 'Yayın sayfası istendi' }
    Write-Host '   tarayıcı açılmadı'
}
function Install-Setup($file) {
    $p = Start-Process $file '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-' -Wait -PassThru
    if ($p.ExitCode) { throw "Kurulum kodu $($p.ExitCode)" }
}
function Assert-Registered($version) {
    $entry = @(Get-ChildItem HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall | Get-ItemProperty |
        Where-Object { $_.PSObject.Properties['DisplayName'] -and $_.DisplayName -eq 'PDF-REME' })
    Write-Host "   kayıt: $($entry.Count) adet, $($entry.DisplayVersion), $($entry.InstallLocation)"
    if ($entry.Count -ne 1 -or $entry.DisplayVersion -ne $version) { throw 'Kurulum kaydı yanlış' }
}
function Invoke-Library {
    python "$PSScriptRoot\library_check.py" @args
    if ($LASTEXITCODE) { throw "library_check $args" }
}
function Compare-Snapshot($a, $b) {
    # Son denetim zamanı her denetimde yenilenir.
    $diff = Compare-Object ((Get-Content $a) -notmatch 'last_check') ((Get-Content $b) -notmatch 'last_check')
    if ($diff) { $diff | Out-Host; throw 'Veri veya ayar değişti' }
    Write-Host "   $a = $b"
}
$Work = 'HKCU:\Software\PDF-REME\PDF-REME\updates'
$OldPrompt = '^(Download now|Şimdi indir)$'
$Update = '^(Update|Güncelle)$'
$Again = '^(Try again|Yeniden dene)$'
$InstallNow = '^(Install update|Güncellemeyi kur)$'
$Later = '^(Later|Daha sonra)$'
$Cancel = '^(Cancel|İptal)$'

function Reset-Check { Remove-ItemProperty $Work last_check -ErrorAction SilentlyContinue }
function Test-Text($processId, $text) { @(Get-Texts $processId | Select-String $text).Count -gt 0 }
function Assert-Text($processId, $text, $seconds = 60) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Text $processId $text) { Write-Host "   ileti: $text"; return }
        Start-Sleep -Milliseconds 500
    }
    Save-Shot 'ileti-yok'; Get-Texts $processId | Select-Object -First 80 | Out-Host
    throw "'$text' ekranda yok"
}
function Assert-Absent($processId, $name, $seconds = 12) {
    Start-Sleep $seconds
    if (Find-Element $processId $name) { Save-Shot 'beklenmeyen'; throw "'$name' görünmemeliydi" }
    Write-Host "   '$name' görünmedi"
}
function Invoke-Wizard($version, $exe, $old) {
    # V1.5.0 tam sihirbazı açar; adımlar gerçek düğmelerle geçilir.
    $deadline = (Get-Date).AddSeconds(300); $n = 0
    do {
        Start-Sleep 1
        if (Invoke-SetupButton $version '^(OK|Next|Install|Finish|Tamam|İleri|Kur|Son|Bitti|Bitir)( ?>)?$' "sihirbaz-$('{0:d2}' -f ($n + 1))") { $n++ }
        $p = Get-App $exe
    } until (($p -and $p.Id -ne $old -and (Get-Version $exe).StartsWith($version)) -or (Get-Date) -gt $deadline)
    Write-Host "   sihirbazda basılan düğme: $n"
}
