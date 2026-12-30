; Installeur Grindmeter : par utilisateur, sans droits administrateur.
; Compilé par packaging/build.py (ISCC /DAppVersion=... /DSourceDir=...). Ne jamais l'exécuter pendant le dev.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\release\Grindmeter"
#endif
; Éditeur et contact : brand.PUBLISHER / brand.CONTACT, passés par build.py
#ifndef Publisher
  #define Publisher "Grindmeter"
#endif
#ifndef Contact
  #define Contact ""
#endif
#define AppName "Grindmeter"
#define AppExe "Grindmeter.exe"
#define RunKey "Software\Microsoft\Windows\CurrentVersion\Run"
; Mention Mojang (texte exact, = brand.LEGAL_NOTICE ; vérifié par tests/test_legal_notice.py)
#define LegalNotice "NOT AN OFFICIAL MINECRAFT PRODUCT. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT."

[Setup]
AppId={{6C1B7E52-3D0A-4F6B-9A55-2F0C8B1D4E77}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#Publisher}
AppContact={#Contact}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=Grindmeter-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=grindmeter.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
AppCopyright={#LegalNotice}
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}
VersionInfoCopyright={#LegalNotice}
CloseApplications=yes
RestartApplications=no

[Languages]
; Page d'information avant l'installation : mention Mojang (legal-*.txt)
Name: "french"; MessagesFile: "compiler:Languages\French.isl"; InfoBeforeFile: "legal-fr.txt"
Name: "english"; MessagesFile: "compiler:Default.isl"; InfoBeforeFile: "legal-en.txt"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"

[Run]
; Lancement proposé en fin d'installation (jamais en mode silencieux)
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

; La valeur Run « Grindmeter » est écrite par l'appli elle-même (réglage « démarrer avec Windows »,
; activé par défaut) et pointe sur l'exe installé ; elle est supprimée ici à la désinstallation.

[CustomMessages]
french.WebView2Missing=Le composant Microsoft WebView2 n'est pas installé. Grindmeter en a besoin pour afficher sa fenêtre (le suivi du temps de jeu fonctionnerait quand même).%n%nOuvrir la page de téléchargement de Microsoft maintenant ?
english.WebView2Missing=The Microsoft WebView2 component is not installed. Grindmeter needs it to display its window (playtime tracking would still work).%n%nOpen Microsoft's download page now?
french.KeepData=Conserver vos données (historique du temps de jeu et réglages) ?%n%nOui : elles restent dans %1 et %2.%nNon : elles sont supprimées définitivement.
english.KeepData=Keep your data (playtime history and settings)?%n%nYes: they stay in %1 and %2.%nNo: they are deleted permanently.

[Code]
const
  WebView2Url = 'https://developer.microsoft.com/microsoft-edge/webview2/';
  WebView2Guid = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasWebView2Value(Root: Integer; const Key: String): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(Root, Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
end;

function WebView2Installed: Boolean;
begin
  Result :=
    HasWebView2Value(HKLM32, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WebView2Guid) or
    HasWebView2Value(HKLM64, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WebView2Guid) or
    HasWebView2Value(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\' + WebView2Guid);
end;

function InitializeSetup: Boolean;
var
  ErrorCode: Integer;
begin
  Result := True;
  if not WebView2Installed then
    if not WizardSilent then
      if MsgBox(CustomMessage('WebView2Missing'), mbConfirmation, MB_YESNO) = IDYES then
        ShellExec('open', WebView2Url, '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  RoamingDir, LocalDir: String;
  ResultCode: Integer;
begin
  if CurUninstallStep = usUninstall then
  begin
    { arrêt de l'appli (le tracker ferme ses sessions à l'arrêt ; sinon réparation au dernier heartbeat) }
    Exec('taskkill.exe', '/IM {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Sleep(1500);
    RegDeleteValue(HKCU, '{#RunKey}', '{#AppName}');
  end;
  if CurUninstallStep = usPostUninstall then
  begin
    RoamingDir := ExpandConstant('{userappdata}\{#AppName}');
    LocalDir := ExpandConstant('{localappdata}\{#AppName}');
    { profil WebView2 de la fenêtre (cache du navigateur intégré, pas des données) : toujours supprimé }
    DelTree(LocalDir + '\webview', True, True, True);
    { données : conservées par défaut ; supprimées seulement si l'utilisateur le demande }
    if (DirExists(RoamingDir) or DirExists(LocalDir)) and (not UninstallSilent) then
      if MsgBox(FmtMessage(CustomMessage('KeepData'), [RoamingDir, LocalDir]), mbConfirmation, MB_YESNO or MB_DEFBUTTON1) = IDNO then
      begin
        DelTree(RoamingDir, True, True, True);
        DelTree(LocalDir, True, True, True);
      end;
  end;
end;
