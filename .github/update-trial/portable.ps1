. $PSScriptRoot\trial.ps1
New-Item -ItemType Directory old, C:\t | Out-Null
git archive v1.5.0 src -o old.tar; tar -xf old.tar -C old
function Old-Library { $env:PYTHONPATH = "$PWD\old\src"; Invoke-Library @args }
$downloads = "$HOME\Downloads"
function Expand-Package($version, $folder) {
    Expand-Archive "packages\v$version\PDF-REME-v$version-Portable.zip" C:\t\zip
    Move-Item "C:\t\zip\PDF-REME-v$version-Portable" $folder
    Remove-Item C:\t\zip
}
function Get-Listing($folder) {
    Get-ChildItem $folder -Recurse -File -Force | Where-Object FullName -notlike '*\.pdf-reme-update\*' | ForEach-Object {
        "$((Get-FileHash $_.FullName).Hash) $($_.FullName.Substring($folder.Length + 1))" } | Sort-Object
}
Expand-Package '1.5.0' C:\t\eski
Expand-Package '1.5.1' 'C:\t\Taşınabilir PDF'
Expand-Package '1.5.2' C:\t\beklenen
Old-Library create
Start-FakeGitHub

Write-Host '== V1.5.0 -> V1.5.1 (eski istemci paketi indirir)'
Set-Mode '1.5.1' 'ok'
$exe = 'C:\t\eski\PDF-REME.exe'
$id = Open-App $exe
if (Find-Element $id '^(Keep it on|Açık kalsın)$') { Press $id '^(Keep it on|Açık kalsın)$' }
Press $id $OldPrompt
[void](Wait-Element $id '^(Open folder|Klasörü aç)$' 180); Save-Shot 'eski-portable-indi'
$zip = Get-ChildItem $downloads -Filter 'PDF-REME-v1.5.1-Portable*.zip'
if ((Get-FileHash $zip.FullName).Hash -ne (Get-FileHash packages\v1.5.1\PDF-REME-v1.5.1-Portable.zip).Hash) { throw 'İnen ZIP farklı' }
Write-Host "   $($zip.Name) İndirilenler klasöründe, özeti doğru"
Close-App $exe
Assert-NoBrowser

Write-Host '== Kullanıcı dosyaları olan klasörde V1.5.1 -> 1.5.2'
$app = 'C:\t\Taşınabilir PDF'; $exe = "$app\PDF-REME.exe"
New-Item -ItemType Directory "$app\Belgelerim", "$app\runtime\benim", "$app\_internal\benim" | Out-Null
foreach ($f in 'notlar.txt', 'Belgelerim\rapor.pdf', 'runtime\benim\a.txt', '_internal\benim\b.txt', '_internal\kullanici.txt') { Set-Content "$app\$f" "kullanıcı: $f" }
$mine = Get-Listing $app | Select-String 'notlar|Belgelerim|benim|kullanici' | ForEach-Object Line
if ($mine.Count -ne 5) { throw 'Deneme dosyaları eksik' }
$before = Get-Listing $app
Reset-Check; Set-Mode '1.5.2' 'ok'

Write-Host '-- kullanımdaki dosya: eski sürüm geri konur'
$id = Open-App $exe
[void](Wait-Element $id $Update 60); Save-Shot 'portable-pencere'
Old-Library snapshot once.json
$lock = [IO.File]::Open("$app\_internal\base_library.zip", 'Open', 'Read', 'Read')
Press $id $Update
Start-Sleep 3; Save-Shot 'portable-indiriliyor'
$id = Wait-Updated $exe '1.5.1' $id
$lock.Close()
Assert-Text $id 'previous version was restored'; Save-Shot 'portable-geri-alindi'
Start-Sleep 5
if (Compare-Object $before (Get-Listing $app)) { Compare-Object $before (Get-Listing $app) | Select-Object -First 20 | Out-Host; throw 'Geri alma eksik' }
Write-Host '   bütün dosyalar eski sürümle aynı'
Press $id '^(OK|Tamam|Close|Kapat|Got it|Anladım)$'

Write-Host '-- başarılı güncelleme'
Close-App $exe; Reset-Check
$id = Open-App $exe
Press $id $Update
$id = Wait-Updated $exe '1.5.2' $id
Assert-Absent $id $Update 20
Old-Library snapshot sonra.json
Compare-Snapshot once.json sonra.json
$expected = @(Get-Listing C:\t\beklenen) + $mine | Sort-Object
$got = Get-Listing $app
if (Compare-Object $expected $got) { Compare-Object $expected $got | Select-Object -First 20 | Out-Host; throw 'Klasör içeriği beklenenden farklı' }
Write-Host "   $($got.Count) dosya: paket + 5 kullanıcı dosyası"
if (Test-Path "$app\.pdf-reme-update") { Get-ChildItem "$app\.pdf-reme-update" -Force | Out-Host; throw 'Çalışma klasörü kaldı' }
Close-App $exe
Assert-NoBrowser

Write-Host '== Yazılamayan klasör: doğrulanan ZIP İndirilenler klasörüne'
Remove-Item C:\t\eski -Recurse -Force
Expand-Package '1.5.1' C:\t\kilitli
icacls C:\t\kilitli /deny '*S-1-1-0:(OI)(CI)(WD,AD,DC)' /Q
$exe = 'C:\t\kilitli\PDF-REME.exe'
Reset-Check
$id = Open-App $exe
Press $id $Update
[void](Wait-Element $id '^(Open folder|Klasörü aç)$' 180); Save-Shot 'portable-yazilamaz'
Assert-Text $id 'cannot write to its own folder'
$zip = Get-ChildItem $downloads -Filter 'PDF-REME-v1.5.2-Portable*.zip'
if ((Get-FileHash $zip.FullName).Hash -ne (Get-FileHash packages\v1.5.2\PDF-REME-v1.5.2-Portable.zip).Hash) { throw 'İnen ZIP farklı' }
if ((Get-Version $exe) -notlike '1.5.1*') { throw 'Yazılamayan klasör değişti' }
Close-App $exe
Assert-NoBrowser
Write-Host 'PORTABLE DENEMESİ GEÇTİ'
