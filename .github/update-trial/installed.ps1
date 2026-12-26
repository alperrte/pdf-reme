. $PSScriptRoot\trial.ps1
$exe = "$env:ProgramFiles\PDF-REME\PDF-REME.exe"
$app = Split-Path $exe
New-Item -ItemType Directory old | Out-Null
git archive v1.5.0 src -o old.tar; tar -xf old.tar -C old
function Old-Library { $env:PYTHONPATH = "$PWD\old\src"; Invoke-Library @args }
function New-Library { $env:PYTHONPATH = "$PWD\src"; Invoke-Library @args }

Write-Host '== V1.5.0 kurulu, sentetik kütüphane'
Install-Setup packages\v1.5.0\PDF-REME-v1.5.0-Setup.exe
Assert-Registered '1.5.0'
Old-Library create
Start-FakeGitHub
Set-Mode '1.5.1' 'ok'

Write-Host '== V1.5.0 -> V1.5.1 (eski istemci)'
$id = Open-App $exe
if (Find-Element $id '^(Keep it on|Açık kalsın)$') { Save-Shot 'eski-soru'; Press $id '^(Keep it on|Açık kalsın)$' }
[void](Wait-Element $id $OldPrompt 60); Save-Shot 'eski-pencere'
Old-Library snapshot once.json
Press $id $OldPrompt
[void](Wait-Element $id '^(Start setup|Kurulumu başlat)$' 180); Save-Shot 'eski-indi'
Press $id '^(Start setup|Kurulumu başlat)$'
Invoke-Wizard '1.5.1' $exe $id
$id = Wait-Updated $exe '1.5.1' $id
Assert-Registered '1.5.1'
Old-Library snapshot sonra.json
Compare-Snapshot once.json sonra.json
Assert-NoBrowser

Write-Host '== Çevrimdışı/hatalı denetim: açılışta sessiz, elle denetimde açıklamalı'
Close-App $exe; Reset-Check; Set-Mode '1.5.2' 'error'
$id = Open-App $exe
Assert-Absent $id $Update
Press $id '^(Settings|Ayarlar)$'
$check = '^(Check for updates|Güncellemeleri denetle|Güncelleme denetle|Güncellemeleri kontrol et)$'
$e = Wait-Element $id $check 20
try { $e.GetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern).ScrollIntoView() } catch { }
$e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
Assert-Text $id 'GitHub did not return'; Save-Shot 'elle-denetim-hata'

Write-Host '== Çelişen veya eksik özet: güncelleme sunulmaz'
foreach ($mode in 'mismatch', 'nosums') {
    Close-App $exe; Reset-Check; Set-Mode '1.5.2' $mode
    $id = Open-App $exe
    Assert-Text $id 'cannot be verified|has no update file'; Save-Shot "ozet-$mode"
    if (Find-Element $id $Update) { throw "$mode ile Güncelle sunuldu" }
}
Close-App $exe; Reset-Check; Set-Mode '1.5.0' 'ok'
$id = Open-App $exe
Write-Host '== Eski sürüm sunulmaz'
Assert-Absent $id $Update

Write-Host '== İptal, kopan bağlantı, bozuk dosya, yeniden deneme'
Close-App $exe; Reset-Check; Set-Mode '1.5.2' 'slow'
$id = Open-App $exe
[void](Wait-Element $id $Update 60); Save-Shot 'yeni-pencere'
New-Library snapshot once2.json
Press $id $Update
Start-Sleep 4; Save-Shot 'indiriliyor'
Press $id $Cancel
[void](Wait-Element $id $Update 30); Save-Shot 'iptal-sonrasi'
Set-Mode '1.5.2' 'cut'
Press $id $Update
Assert-Text $id 'connection failed'; Save-Shot 'kopan-baglanti'
Set-Mode '1.5.2' 'corrupt'
Press $id $Again
Assert-Text $id 'could not be verified' 180; Save-Shot 'bozuk-dosya'
if ((Get-Version $exe) -notlike '1.5.1*') { throw 'Bozuk paket kuruldu' }

Write-Host '== Kullanımdaki dosya: kurulum vazgeçer, eski sürüm geri açılır'
Set-Mode '1.5.2' 'ok'
$before = Get-ChildItem $app -Recurse -File | Get-FileHash | ForEach-Object { "$($_.Hash) $($_.Path)" }
$lock = [IO.File]::Open("$app\_internal\base_library.zip", 'Open', 'Read', 'Read')
Press $id $Again
$deadline = (Get-Date).AddSeconds(240); $ok = $null
do {
    Start-Sleep 1
    foreach ($p in @(Get-Process 'PDF-REME-v1.5.2-Setup*' -ErrorAction SilentlyContinue)) {
        $ok = Find-Element $p.Id '^&?(OK|Tamam)$'
        if ($ok) { Save-Shot 'dosya-kullanimda'; Get-Texts $p.Id | Out-Host; Press $p.Id '^&?(OK|Tamam)$'; break }
    }
} until ($ok -or (Get-Date) -gt $deadline)
$lock.Close()
if (-not $ok) { Save-Shot 'kilit-uyari-yok'; Get-App $exe | Out-Host; throw 'Kullanımda uyarısı çıkmadı' }
$id = Wait-Updated $exe '1.5.1' $id 60
$after = Get-ChildItem $app -Recurse -File | Get-FileHash | ForEach-Object { "$($_.Hash) $($_.Path)" }
if (Compare-Object $before $after) { Compare-Object $before $after | Select-Object -First 20 | Out-Host; throw 'Vazgeçilen kurulum dosyaları değiştirdi' }
Write-Host '   program dosyaları aynı'

Write-Host '== V1.5.1 -> 1.5.2 (yalnızca SHA256SUMS.txt ile)'
Close-App $exe; Reset-Check; Set-Mode '1.5.2' 'nodigest'
$id = Open-App $exe
New-Library snapshot once2.json
Press $id $Update
$id = Wait-Updated $exe '1.5.2' $id
if (Get-Process 'PDF-REME-v1.5.2-Setup*' -ErrorAction SilentlyContinue) { Start-Sleep 5 }
Assert-Registered '1.5.2'
Assert-Absent $id $Update 5
New-Library snapshot sonra2.json
Compare-Snapshot once2.json sonra2.json
$left = @(Get-ChildItem $app -Recurse -Filter '*.old')
if ($left) { $left | Out-Host; throw 'Yedek kaldı' }
foreach ($link in "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\PDF-REME") {
    Get-ChildItem $link* -Recurse -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "   kısayol: $($_.Name)" }
}
Assert-NoBrowser
Close-App $exe
New-Library tools 1.5.1
Write-Host 'KURULU SÜRÜM DENEMESİ GEÇTİ'
