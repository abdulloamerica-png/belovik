; Установщик Беловика: один файл, ни одного вопроса. Собирает build_portable.py (Inno Setup 6).
; Права администратора не нужны. Повторный запуск того же файла просто открывает программу.
#ifndef AppVersion
  #define AppVersion "0"
#endif

[Setup]
AppId=Belovik
AppName=Беловик
AppVersion={#AppVersion}
AppVerName=Беловик {#AppVersion}
AppPublisher=Беловик
AppPublisherURL=https://github.com/abdulloamerica-png/belovik
VersionInfoVersion={#AppVersion}
VersionInfoDescription=Беловик, редактор PDF
PrivilegesRequired=lowest
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DefaultDirName={localappdata}\Programs\Belovik
UsePreviousAppDir=no
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
DisableFinishedPage=yes
ShowLanguageDialog=no
CloseApplications=no
WizardStyle=modern
WizardSmallImageFile=dist\wizard.bmp
SetupIconFile=app\web\icon.ico
UninstallDisplayName=Беловик
UninstallDisplayIcon={app}\app\web\icon.ico
CreateUninstallRegKey=not IsTest
OutputDir=dist
OutputBaseFilename=Belovik
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=4

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Messages]
SetupAppTitle=Беловик
SetupWindowTitle=Беловик
WizardInstalling=Устанавливаю Беловик
InstallingLabel=Это займёт около минуты. Программа откроется сама, а на рабочем столе появится ярлык.
WizardPreparing=Беловик
PreparingDesc=Подготовка к установке

[Dirs]
Name: "{app}\app\data\signatures"; Flags: uninsneveruninstall

[Files]
Source: "dist\Belovik\*"; DestDir: "{app}"; Excludes: "\app\data\*"; Flags: ignoreversion recursesubdirs
; раньше программа называлась «PDF Редактор»: забираем оттуда подписи и печати, саму папку не трогаем
Source: "{localappdata}\Programs\PDF-Redaktor\app\data\*"; DestDir: "{app}\app\data"; Flags: external skipifsourcedoesntexist onlyifdoesntexist recursesubdirs uninsneveruninstall; Check: not IsTest

[Icons]
Name: "{code:Place|autodesktop}\Беловик"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\start.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\app\web\icon.ico"; Comment: "Беловик, редактор PDF"
Name: "{code:Place|autoprograms}\Беловик"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\start.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\app\web\icon.ico"; Comment: "Беловик, редактор PDF"

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\start.pyw"""; WorkingDir: "{app}"; Flags: nowait

[UninstallDelete]
Type: filesandordirs; Name: "{app}\app\__pycache__"

[Code]
// /TEST: проверка сборки. Ярлыки ложатся в папку установки, а рабочий стол и список программ не меняются.
function IsTest(): Boolean;
begin
  Result := ExpandConstant('{param:TEST|0}') = '1';
end;

function Place(Where: String): String;
begin
  if IsTest() then Result := ExpandConstant('{app}\') + Where
  else Result := ExpandConstant('{' + Where + '}');
end;

function Target(): String;
begin
  Result := ExpandConstant('{param:DIR|{localappdata}\Programs\Belovik}');
end;

// Работающую программу Windows не даёт открыть на запись: так узнаём, что окно не закрыто.
function Running(): Boolean;
var S: TFileStream; F: String;
begin
  Result := False;
  F := Target() + '\python\pythonw.exe';
  if not FileExists(F) then Exit;
  try
    S := TFileStream.Create(F, fmOpenReadWrite or fmShareDenyNone);
    S.Free;
  except
    Result := True;
  end;
end;

function InitializeSetup(): Boolean;
var V: AnsiString; Code: Integer;
begin
  Result := True;
  // эта версия уже стоит: просто открываем её
  if LoadStringFromFile(Target() + '\app\version.txt', V) and (Trim(String(V)) = '{#AppVersion}')
     and FileExists(Target() + '\start.pyw') and FileExists(Target() + '\python\pythonw.exe') then begin
    if Exec(Target() + '\python\pythonw.exe', '"' + Target() + '\start.pyw"', Target(), SW_SHOW, ewNoWait, Code) then
      Result := False;
  end;
end;

// Страницу «Всё готово к установке» Inno Setup показывает даже отключённой: нажимаем её кнопку сами.
procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpReady then
    PostMessage(WizardForm.NextButton.Handle, $00F5, 0, 0);
end;

function WaitClosed(): Boolean;
var I: Integer;
begin
  for I := 1 to 20 do begin            // после закрытия окна программа живёт ещё несколько секунд
    Result := not Running();
    if Result then Exit;
    Sleep(500);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  while not WaitClosed() do
    if SuppressibleMsgBox('Беловик сейчас открыт. Сохраните документ, закройте окно программы и нажмите «Повторить».',
                          mbInformation, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY then begin
      Result := 'Установка остановлена: программа была открыта. Закройте её и запустите файл ещё раз.';
      Exit;
    end;
end;

function InitializeUninstall(): Boolean;
var S: TFileStream;
begin
  Result := True;
  try
    S := TFileStream.Create(ExpandConstant('{app}\python\pythonw.exe'), fmOpenReadWrite or fmShareDenyNone);
    S.Free;
  except
    Result := False;
    SuppressibleMsgBox('Беловик сейчас открыт. Закройте его окно и попробуйте ещё раз.', mbInformation, MB_OK, IDOK);
  end;
end;
