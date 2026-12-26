. $PSScriptRoot\trial.ps1
$exe = "$env:ProgramFiles\PDF-REME\PDF-REME.exe"
$policy = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
Get-ItemProperty $policy | Format-List EnableLUA, ConsentPromptBehaviorAdmin, ConsentPromptBehaviorUser, PromptOnSecureDesktop
# Yalnızca bu deneme makinesinde: standart kullanıcı reddedilir, yöneticiye gerçek izin penceresi sorulur.
Set-ItemProperty $policy ConsentPromptBehaviorUser 0
Set-ItemProperty $policy ConsentPromptBehaviorAdmin 4
Set-ItemProperty $policy PromptOnSecureDesktop 0
Install-Setup packages\v1.5.1\PDF-REME-v1.5.1-Setup.exe
$secure = ConvertTo-SecureString "Aa1!$([guid]::NewGuid())" -AsPlainText -Force
foreach ($user in 'standart', 'yonetici') { New-LocalUser $user -Password $secure | Out-Null; Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $user }
Add-LocalGroupMember -SID 'S-1-5-32-544' -Member yonetici
Start-FakeGitHub
Set-Mode '1.5.2' 'ok'
function Open-AsUser($user) {
    New-Item -ItemType Directory C:\uac -Force | Out-Null
    @('@echo off', "set USERPROFILE=C:\Users\$user", "set HOMEPATH=\Users\$user", "set APPDATA=C:\Users\$user\AppData\Roaming", "set LOCALAPPDATA=C:\Users\$user\AppData\Local", "set TEMP=C:\Users\$user\AppData\Local\Temp", "set TMP=C:\Users\$user\AppData\Local\Temp", "start `"`" `"$exe`"") | Set-Content "C:\uac\$user.cmd" -Encoding ascii
    Start-Process cmd.exe "/c C:\uac\$user.cmd" -Credential ([pscredential]::new($user, $secure)) -LoadUserProfile -WorkingDirectory C:\uac -WindowStyle Hidden
    $deadline = (Get-Date).AddSeconds(120)
    do { Start-Sleep 1; $p = Get-App $exe } until ($p -or (Get-Date) -gt $deadline)
    if (-not $p) { Save-Shot "acilmadi-$user"; throw "$user için uygulama açılmadı" }
    Start-Sleep 6; (Get-App $exe).Id
}
function Assert-StillOpen($id) {
    [void](Wait-Element $id $InstallNow 120)
    Assert-Text $id 'was not installed and PDF-REME stayed open|Güncelleme kurulmadı, PDF-REME açık kaldı'
    if ((Get-Version $exe) -notlike '1.5.1*') { throw 'İzinsiz kurulum yapıldı' }
}

Write-Host '== Standart kullanıcı: Windows izni reddeder'
$id = Open-AsUser 'standart'
[void](Wait-Element $id $Update 60); Save-Shot 'uac-pencere'
Press $id $Update
Start-Sleep 3
for ($i = 0; $i -lt 40 -and -not (Find-Element $id $InstallNow); $i++) {
    [void](Invoke-SetupButton '1.5.2' '^(OK|Tamam)$' 'uac-red-kutu')
    Start-Sleep 1
}
Assert-StillOpen $id; Save-Shot 'uac-red'
Press $id $Later
Close-App $exe

Write-Host '== Yönetici: izin penceresi açılır, vazgeçilir, yeniden denenir'
$id = Open-AsUser 'yonetici'
Press $id $Update
$deadline = (Get-Date).AddSeconds(120)
do { Start-Sleep 1; $consent = Get-Process consent -ErrorAction SilentlyContinue } until ($consent -or (Get-Date) -gt $deadline)
if (-not $consent) { Save-Shot 'izin-yok'; throw 'Windows izin penceresi açılmadı' }
Start-Sleep 3; try { Save-Shot 'uac-izin-penceresi' } catch { Write-Host '   izin penceresi güvenli masaüstünde' }
if (-not (Get-App $exe)) { throw 'İzin beklenirken uygulama kapandı' }
Assert-Text $id 'Approve the Windows permission prompt|Windows izin penceresini onaylayın' 5
Stop-Process -Id $consent.Id -Force
for ($i = 0; $i -lt 40 -and -not (Find-Element $id $InstallNow); $i++) { [void](Invoke-SetupButton '1.5.2' '^(OK|Tamam)$' 'uac-vazgec-kutu'); Start-Sleep 1 }
Assert-StillOpen $id; Save-Shot 'uac-vazgecildi'
# Onay düğmesine güvenli masaüstü dışından basılamaz; bu makinede ilke onaylar.
Set-ItemProperty $policy ConsentPromptBehaviorAdmin 0
Press $id $InstallNow
$id = Wait-Updated $exe '1.5.2' $id
$p = Get-Process -Id $id -IncludeUserName
Write-Host "   yeni sürümün kullanıcısı: $($p.UserName)"
if ($p.UserName -notlike '*\yonetici') { throw 'Uygulama başka kullanıcıyla açıldı' }
Assert-Registered '1.5.2'
Assert-NoBrowser
Write-Host 'YÖNETİCİ İZNİ DENEMESİ GEÇTİ'
