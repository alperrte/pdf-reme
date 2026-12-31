; PDF-REME Windows kurulum tanimi (Inno Setup 6).
;
; Derleme (proje kokunden):
;   ISCC.exe packaging\windows\PDF-REME.iss
;
; Kaynak: build_portable.ps1'in urettigi portable klasoru
;   dist\PDF-REME-v<surum>-Portable  (PDF-REME.exe, _internal\, runtime\libreoffice\)
; Cikti: dist\installers\PDF-REME-v<surum>-Setup.exe
;
; Kararli surum "PDF-REME", on surumler "PDF-REME Preview" kimligiyle yan yana
; kurulur: AppId, klasor, kisayol ve mutex adlari ayridir.
;
; Tum yollar bu dosyanin konumuna gore hesaplanir.
; Kullanici verisi Documents\<AppName> altindadir; kurulum/kaldirma bu klasore
; dokunmaz (yalnizca kurulumun kopyaladigi dosyalar kaldirilir).
;
; Surum ve kimlik degerleri, build_portable.ps1'in APP_VERSION'dan uretip
; yazdigi AppVersion.generated.iss dosyasindan gelir; burada elle tekrarlanmaz.
; Once build_portable.ps1 calistirin.

; NOT: FileExists/DirExists (ISPP), #include'in aksine, ISCC'nin CALISTIRILDIGI
; dizine (cwd) gore degil -- burada SourcePath (bu .iss dosyasinin kendi
; klasoru) ile mutlak yola cevrilerek kontrol ediliyor; boylece ISCC proje
; kokunden de, packaging\windows icinden de calistirilsa ayni sonucu verir.
#if FileExists(SourcePath + "AppVersion.generated.iss")
  #include SourcePath + "AppVersion.generated.iss"
#else
  #error "AppVersion.generated.iss bulunamadi. Once build_portable.ps1 calistirip Portable paketini uretin (surum APP_VERSION'dan otomatik alinir)."
#endif

#define AppPublisher "Alper Temiz"
#define AppExeName "PDF-REME.exe"
; Windows simgeyi dosya yoluna gore onbellekte tutar. Simge degisirse bu ad da
; degistirilir; yoksa guncelleyen kullanici kisayollarda eski simgeyi gorur.
#define AppIconName "PDF-REME-icon-v2.ico"
#define SourceRoot SourcePath + "..\..\dist\PDF-REME-v" + AppVersion + "-Portable"

#if !DirExists(SourceRoot)
  #error "Portable kaynak klasoru bulunamadi. Once build_portable.ps1 -Build calistirip Portable paketini uretin."
#endif

[Setup]
; Sabit uygulama kimligi (bkz. shared\app_identity.py): guncelleme/kaldirma
; bu degere baglanir.
AppId={{{#AppGuid}}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#NumericVersion}
VersionInfoTextVersion={#AppVersion}
VersionInfoProductTextVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
; Yeni kurulum: Hos Geldiniz > Konum > Kisayol > Hazir > Kurulum > Tamamlandi
; Guncelleme: Hos Geldiniz > Hazir > Kurulum > Tamamlandi (onceki secimler korunur)
DisableWelcomePage=no
DisableProgramGroupPage=yes
DisableDirPage=auto
DisableReadyPage=no
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppIconName}
SetupIconFile=PDF-REME.ico
; Gorseller scripts\build_brand.py ile brand\ altindaki SVG'lerden uretilir.
WizardImageFile=assets\wizard-164.png,assets\wizard-246.png,assets\wizard-328.png,assets\wizard-410.png
WizardImageFileDynamicDark=assets\wizard-164.png,assets\wizard-246.png,assets\wizard-328.png,assets\wizard-410.png
WizardSmallImageFile=assets\wizard-icon-58.png,assets\wizard-icon-92.png,assets\wizard-icon-119.png,assets\wizard-icon-147.png
WizardSmallImageFileDynamicDark=assets\wizard-icon-58.png,assets\wizard-icon-92.png,assets\wizard-icon-119.png,assets\wizard-icon-147.png
OutputDir=..\..\dist\installers
OutputBaseFilename=PDF-REME-v{#AppVersion}-Setup
Compression=lzma2/ultra64
LZMAUseSeparateProcess=yes
SolidCompression=yes
WizardStyle=modern dynamic windows11 hidebevels
; Uygulamanin acik ve koyu tema zeminleri.
WizardBackColor=#ffffff
WizardBackColorDynamicDark=#0f1420
WizardSmallImageBackColor=#ffffff
WizardSmallImageBackColorDynamicDark=#0f1420
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
CloseApplications=yes
; Kurulum sonunda Windows'a kisayollarin degistigini haber verir.
ChangesAssociations=yes

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
turkish.WelcomeLabel1={#AppName} {#AppVersion}
english.WelcomeLabel1={#AppName} {#AppVersion}
turkish.WelcomeLabel2=PDF belgelerinizi birleştirin, bölün, sıkıştırın, dönüştürün ve düzenleyin.%n%nBelgeleriniz bilgisayarınızda işlenir, hiçbir yere gönderilmez.
english.WelcomeLabel2=Merge, split, compress, convert and edit your PDF documents.%n%nYour documents are processed on your computer and are not sent anywhere.
turkish.FinishedHeadingLabel={#AppName} hazır
english.FinishedHeadingLabel={#AppName} is ready
turkish.FinishedLabel={#AppName} {#AppVersion} bilgisayarınıza kuruldu.
turkish.FinishedLabelNoIcons={#AppName} {#AppVersion} bilgisayarınıza kuruldu.
english.FinishedLabel={#AppName} {#AppVersion} has been installed on your computer.
english.FinishedLabelNoIcons={#AppName} {#AppVersion} has been installed on your computer.
turkish.ReadyLabel2a=Kurulumu başlatmak için Kur düğmesine, seçimlerinizi değiştirmek için Önceki düğmesine tıklayın.
turkish.ReadyLabel2b=Kurulumu başlatmak için Kur düğmesine tıklayın.
turkish.SelectDirBrowseLabel=Farklı bir klasör seçmek için Göz at düğmesini kullanın.
english.SelectDirBrowseLabel=Use Browse to choose a different folder.

[CustomMessages]
turkish.UpdateWelcome=Bilgisayarınızda {#AppName} %1 kurulu. Bu kurulum onu {#AppVersion} sürümüne günceller.%n%nBelgeleriniz, kütüphaneniz ve ayarlarınız olduğu gibi kalır.
english.UpdateWelcome={#AppName} %1 is installed on your computer. This will update it to version {#AppVersion}.%n%nYour documents, library and settings stay as they are.
turkish.RepairWelcome={#AppName} {#AppVersion} bilgisayarınızda zaten kurulu. Devam ederseniz program dosyaları yenilenir.%n%nBelgeleriniz, kütüphaneniz ve ayarlarınız olduğu gibi kalır.
english.RepairWelcome={#AppName} {#AppVersion} is already installed on your computer. Continuing will refresh the program files.%n%nYour documents, library and settings stay as they are.
turkish.FilesInUse={#AppName} dosyaları kullanımda olduğu için güncelleme yapılamadı.%n%nAçık {#AppName} pencerelerini kapatıp yeniden deneyin. Hiçbir şey değiştirilmedi.
english.FilesInUse=The update could not be installed because {#AppName} files are in use.%n%nClose all {#AppName} windows and try again. Nothing was changed.
turkish.OtherEditionFolder=Seçilen klasörde {#OtherAppName} kurulu. {#AppName} ayrı bir klasöre kurulmalıdır.
english.OtherEditionFolder={#OtherAppName} is installed in the selected folder. {#AppName} must be installed in a separate folder.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Guncellemede eski surumun artik dagitilmayan dosyalari kalmasin.
Type: filesandordirs; Name: "{app}\_internal"; Check: IsUpgrade
Type: filesandordirs; Name: "{app}\runtime\libreoffice"; Check: IsUpgrade

[Files]
; Yalnizca calisan dagitim icerigi: exe, lisanslar, _internal ve runtime\libreoffice.
Source: "{#SourceRoot}\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "PDF-REME.ico"; DestDir: "{app}"; DestName: "{#AppIconName}"; Flags: ignoreversion
Source: "{#SourceRoot}\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceRoot}\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceRoot}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceRoot}\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppIconName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppIconName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; Uygulama icinden guncellemede kurulum sessizdir; uygulama yeniden acilir.
Filename: "{app}\{#AppExeName}"; Flags: nowait runasoriginaluser skipifnotsilent; Check: StartedByApp

[UninstallDelete]
; Uygulama icinden guncellemeden silinemeyen yedekler kalmasin.
Type: filesandordirs; Name: "{app}\_internal.old"
Type: filesandordirs; Name: "{app}\runtime\libreoffice.old"
Type: files; Name: "{app}\{#AppExeName}.old"
Type: files; Name: "{app}\LICENSE.old"
Type: files; Name: "{app}\THIRD-PARTY-NOTICES.md.old"

[Code]
const
  { Uygulamanin guncellemede kullandigi adlar (shared\app_identity.py). }
  InstallingMutex = '{#InstallingMutex}';
  WaitingMutex = '{#WaitingMutex}';
  AppCloseStepMs = 100;
  AppCloseSteps = 150;
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#AppGuid}}_is1';
  OtherUninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#OtherAppGuid}}_is1';
  { Uygulama icinden guncellemede kenara alinan oge sayisi. }
  MovedCount = 5;

var
  Moved: array[0..4] of Boolean;
  AppAskedToClose: Boolean;
  UpdateSucceeded: Boolean;

function IsUpgrade: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\unins000.exe'))
    and FileExists(ExpandConstant('{app}\{#AppExeName}'));
end;

function InstalledVersion: String;
begin
  if not RegQueryStringValue(HKA, UninstallKey, 'DisplayVersion', Result) then
    Result := '';
end;

procedure InitializeWizard();
begin
  if InstalledVersion = '{#AppVersion}' then
    WizardForm.WelcomeLabel2.Caption := CustomMessage('RepairWelcome')
  else if InstalledVersion <> '' then
    WizardForm.WelcomeLabel2.Caption :=
      FmtMessage(CustomMessage('UpdateWelcome'), [InstalledVersion]);
end;

{ Diger kimligin klasorune kurulum onu ezer. }
function IsOtherEditionFolder: Boolean;
var
  Folder: String;
begin
  Result := RegQueryStringValue(HKA, OtherUninstallKey, 'InstallLocation', Folder)
    and (CompareText(AddBackslash(Folder), AddBackslash(ExpandConstant('{app}'))) = 0);
end;

{ Uygulama kurulumu /APPUPDATE=1 ve /SILENT ile baslatir. }
function StartedByApp: Boolean;
begin
  Result := (ExpandConstant('{param:APPUPDATE|0}') = '1') and WizardSilent;
end;

{ Calisan exe yazmaya acilamaz. Yeniden adlandirma bunu gostermez: Windows
  kullanimdaki klasorun adini degistirmeye izin verir. }
function AppIsOpen: Boolean;
var
  ExePath: String;
begin
  Result := CheckForMutexes(WaitingMutex);
  ExePath := ExpandConstant('{app}\{#AppExeName}');

  if Result or not FileExists(ExePath) then
    Exit;

  try
    TFileStream.Create(ExePath, fmOpenReadWrite or fmShareDenyNone).Free;
  except
    Result := True;
  end;
end;

function ItemPath(Index: Integer): String;
begin
  case Index of
    0: Result := '{app}\_internal';
    1: Result := '{app}\runtime\libreoffice';
    2: Result := '{app}\{#AppExeName}';
    3: Result := '{app}\LICENSE';
  else
    Result := '{app}\THIRD-PARTY-NOTICES.md';
  end;

  Result := ExpandConstant(Result);
end;

function PathExists(const Path: String): Boolean;
begin
  Result := FileExists(Path) or DirExists(Path);
end;

procedure DeletePath(const Path: String);
begin
  if DirExists(Path) then
    DelTree(Path, True, True, True)
  else
    DeleteFile(Path);
end;

{ Inno'nun geri alma islemi uzerine yazilan dosyalari geri getirmez; eski
  dosyalar bu yuzden kurulumdan once yeniden adlandirilir. }
function MoveAside(Index: Integer): Boolean;
var
  Live, Backup: String;
  Step: Integer;
begin
  Live := ItemPath(Index);
  Backup := Live + '.old';

  if not PathExists(Live) then
  begin
    { Yarim kalmis onceki guncellemenin yedegi korunur. }
    Moved[Index] := PathExists(Backup);
    Result := True;
    Exit;
  end;

  for Step := 1 to AppCloseSteps do
  begin
    DeletePath(Backup);

    if RenameFile(Live, Backup) then
    begin
      Moved[Index] := True;
      Result := True;
      Exit;
    end;

    Sleep(AppCloseStepMs);
  end;

  Result := False;
end;

procedure RestoreItems;
var
  Index: Integer;
begin
  for Index := MovedCount - 1 downto 0 do
    if Moved[Index] then
    begin
      DeletePath(ItemPath(Index));
      RenameFile(ItemPath(Index) + '.old', ItemPath(Index));
      Moved[Index] := False;
    end;
end;

{ Guncellemeyi baslatan uygulama, kurulum gercekten baslayinca kapanir. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Step, Index: Integer;
begin
  { Mutex'ten once: kurulum baslamayacaksa uygulama kapanmasin. }
  if IsOtherEditionFolder then
  begin
    Result := CustomMessage('OtherEditionFolder');
    Exit;
  end;

  CreateMutex(InstallingMutex);
  AppAskedToClose := StartedByApp;
  Result := '';

  if not (StartedByApp and IsUpgrade) then
  begin
    for Step := 1 to AppCloseSteps do
    begin
      if not CheckForMutexes(WaitingMutex) then
        Break;
      Sleep(AppCloseStepMs);
    end;

    Exit;
  end;

  Step := 0;

  while AppIsOpen do
  begin
    { Kapanmayan uygulamanin dosyalarina dokunulmaz. }
    if Step = AppCloseSteps then
    begin
      Result := CustomMessage('FilesInUse');
      Exit;
    end;

    Step := Step + 1;
    Sleep(AppCloseStepMs);
  end;

  for Index := 0 to MovedCount - 1 do
    if not MoveAside(Index) then
    begin
      RestoreItems;
      Result := CustomMessage('FilesInUse');
      Break;
    end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Index: Integer;
begin
  if CurStep <> ssPostInstall then
    Exit;

  UpdateSucceeded := True;

  for Index := 0 to MovedCount - 1 do
    if Moved[Index] then
      DeletePath(ItemPath(Index) + '.old');
end;

{ Basarisiz guncellemede eski surum geri konur ve yeniden acilir. }
procedure DeinitializeSetup();
var
  ResultCode: Integer;
begin
  if not AppAskedToClose or UpdateSucceeded then
    Exit;

  RestoreItems;

  { Uygulama kapanmadiysa ikinci bir pencere acilmaz. }
  if not AppIsOpen then
    ExecAsOriginalUser(ExpandConstant('{app}\{#AppExeName}'), '',
      ExpandConstant('{app}'), SW_SHOWNORMAL, ewNoWait, ResultCode);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = wpSelectTasks) and (InstalledVersion <> '');
end;
