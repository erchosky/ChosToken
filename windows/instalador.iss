; Instalador de ChosToken para Windows (Inno Setup 6.5.2 o posterior).
; Lo compila `python distribuir.py windows` con la carpeta ya preparada:
;   ISCC /DAppVersion=1.4 /DSourceDir=<carpeta de la app> /DOutputDir=<salida> /DIconFile=<app.ico> instalador.iss
; Para firmar el instalador, su desinstalador y el ChosToken.exe que contiene, añade /DSignTool=chostoken
; y define la herramienta al llamar a ISCC con /Schostoken="signtool sign ... $f" (ver distribuir.py).

#if VER < EncodeVer(6,5,2)
  #error Para las imagenes PNG del asistente se necesita Inno Setup 6.5.2 o posterior.
#endif
#ifndef IconFile
  #error Falta /DIconFile con el icono de ChosToken.
#endif
#ifndef AppVersion
  #error Falta /DAppVersion
#endif
#ifndef SourceDir
  #error Falta /DSourceDir con la carpeta de la app
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif
#ifndef OutputName
  #define OutputName "ChosToken-" + AppVersion + "-Windows-Setup"
#endif

[Setup]
; No cambies AppId: identifica la instalación para actualizarla y desinstalarla.
AppId={{8F3C2A6E-5B1D-4E7A-9C42-1D6B0E9F7A31}
AppName=ChosToken
AppVersion={#AppVersion}
AppVerName=ChosToken {#AppVersion}
AppPublisher=ChosToken
AppPublisherURL=https://github.com/erchosky/ChosToken
AppSupportURL=https://github.com/erchosky/ChosToken/issues
AppUpdatesURL=https://github.com/erchosky/ChosToken/releases
AppCopyright=ChosToken
VersionInfoVersion={#AppVersion}
VersionInfoProductName=ChosToken
VersionInfoProductVersion={#AppVersion}
VersionInfoDescription=Instalador de ChosToken
; Siempre en Archivos de programa, para todos los usuarios. Se puede elegir otra carpeta.
PrivilegesRequired=admin
DefaultDirName={autopf}\ChosToken
DisableDirPage=no
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
ShowLanguageDialog=no
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
; El mismo icono identifica Setup y su desinstalador.
SetupIconFile={#IconFile}
WizardImageFile=asistente-grande-164.png,asistente-grande-328.png
WizardSmallImageFile=asistente-pequeno-55.png,asistente-pequeno-110.png
UninstallDisplayName=ChosToken
UninstallDisplayIcon={app}\ChosToken.exe
; Compresión estándar de Inno Setup: sin empaquetadores ni ofuscación, que los antivirus miran con lupa.
Compression=lzma2/max
SolidCompression=yes
; Si ChosToken está abierto, se cierra antes de copiar (también el motor) y no se reinicia el equipo.
CloseApplications=yes
RestartApplications=no
SetupMutex=ChosToken-Instalador
#ifdef SignTool
SignTool={#SignTool}
SignedUninstaller=yes
#endif

; El idioma sale del de Windows: español si está en español; para cualquier otro, inglés (el primero de la lista).
[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[CustomMessages]
en.Escritorio=Create a desktop shortcut
es.Escritorio=Crear un acceso directo en el escritorio
en.Accesos=Shortcuts:
es.Accesos=Accesos directos:
en.Comentario=Your AI usage and limits
es.Comentario=Consumo y límites de tus IA
en.AbrirApp=Open ChosToken
es.AbrirApp=Abrir ChosToken
en.FaltaNet=ChosToken needs .NET Framework 4.8, which comes with Windows 10 (version 1903 or later) and Windows 11. Update Windows with Windows Update and open the installer again.
es.FaltaNet=ChosToken necesita .NET Framework 4.8, que viene con Windows 10 (versión 1903 o posterior) y Windows 11. Actualiza Windows con Windows Update y vuelve a abrir el instalador.
en.FaltaWebView=ChosToken needs Microsoft Edge WebView2 to show its panel, and it isn't installed. Without it, the panel will open in your browser.%n%nDo you want to open Microsoft's official page to install it?
es.FaltaWebView=Para ver el panel dentro de ChosToken hace falta Microsoft Edge WebView2, que no está instalado. Sin él, el panel se abrirá en tu navegador.%n%n¿Quieres abrir la página oficial de Microsoft para instalarlo?

[Tasks]
Name: "escritorio"; Description: "{cm:Escritorio}"; GroupDescription: "{cm:Accesos}"

[InstallDelete]
; El Python incluido, el paquete del motor y los activos web se sustituyen enteros: así no quedan restos antiguos.
Type: filesandordirs; Name: "{app}\motor"
Type: filesandordirs; Name: "{app}\chostoken"
Type: filesandordirs; Name: "{app}\web"

[Files]
#ifdef SignTool
Source: "{#SourceDir}\ChosToken.exe"; DestDir: "{app}"; Flags: ignoreversion sign
Source: "{#SourceDir}\*"; Excludes: "\ChosToken.exe"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#else
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#endif

[Icons]
Name: "{autoprograms}\ChosToken"; Filename: "{app}\ChosToken.exe"; WorkingDir: "{app}"; Comment: "{cm:Comentario}"
Name: "{autodesktop}\ChosToken"; Filename: "{app}\ChosToken.exe"; WorkingDir: "{app}"; Comment: "{cm:Comentario}"; Tasks: escritorio

[Run]
; Se abre con el usuario que inició el instalador, no como administrador: sus datos van a su %LOCALAPPDATA%.
Filename: "{app}\ChosToken.exe"; Description: "{cm:AbrirApp}"; Flags: nowait postinstall skipifsilent runasoriginaluser
; Actualización desde la app (/SILENT): se vuelve a abrir sola al terminar.
Filename: "{app}\ChosToken.exe"; Flags: nowait runasoriginaluser; Check: WizardSilent

[Code]
const
  WebView2Cliente = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebView2Descarga = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703';
  NetFramework48 = 528040;

function VersionValida(const Clave: Integer; const Ruta: String): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(Clave, Ruta, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
end;

function WebView2Instalado(): Boolean;
begin
  Result := VersionValida(HKLM32, WebView2Cliente) or VersionValida(HKLM64, WebView2Cliente)
    or VersionValida(HKCU, WebView2Cliente);
end;

function NetFrameworkInstalado(): Boolean;
var
  Release: Cardinal;
begin
  Result := RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full', 'Release', Release)
    and (Release >= NetFramework48);
end;

function InitializeSetup(): Boolean;
begin
  Result := NetFrameworkInstalado();
  if not Result then
    SuppressibleMsgBox(CustomMessage('FaltaNet'), mbCriticalError, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Codigo: Integer;
begin
  if (CurStep = ssPostInstall) and not WebView2Instalado() then
    if SuppressibleMsgBox(CustomMessage('FaltaWebView'), mbConfirmation, MB_YESNO, IDNO) = IDYES then
      ShellExecAsOriginalUser('open', WebView2Descarga, '', '', SW_SHOWNORMAL, ewNoWait, Codigo);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  // El inicio automático lo crea la app en el registro del usuario: se quita al desinstalar.
  // Los datos de %LOCALAPPDATA%\ChosToken (historial y preferencias) se conservan.
  if CurUninstallStep = usUninstall then
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'ChosToken');
end;
