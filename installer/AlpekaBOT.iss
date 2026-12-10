; Instalador de AlpekaBOT (Inno Setup 6). Lo compila scripts/release.py con /DAppVersion=x.y.z.
; Los datos del usuario viven en %LOCALAPPDATA%\AlpekaBOT: ni actualizar ni desinstalar los toca.

[Setup]
AppId={{8E3F6B52-4A1D-4C7E-9B20-6D5A1F3C7E94}
AppName=AlpekaBOT
AppVersion={#AppVersion}
AppPublisher=Producciones Alpeka/LonyArts
AppCopyright=Producciones Alpeka/LonyArts
PrivilegesRequired=lowest
DefaultDirName={autopf}\AlpekaBOT
; auto = pregunta dónde instalar solo la primera vez; al actualizar reutiliza la carpeta de la instalación anterior
DisableDirPage=auto
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist\release
OutputBaseFilename=AlpekaBOT-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
; Estilo de la app (Inno Setup 6.7): modo oscuro fijo, fondo #090a0d y sin líneas de separación
WizardStyle=modern dark hidebevels
WizardBackColor=#090a0d
WizardImageBackColor=#090a0d
; Inno Setup 6 oculta la bienvenida por defecto; con ella el retrato de la mascota sale también al empezar
DisableWelcomePage=no
CloseApplications=force
RestartApplications=no
SetupIconFile=..\alpekabot\assets\app.ico
; Imágenes del asistente (las genera scripts/make_installer_art.py desde art\avatar.png); varias medidas por escala de pantalla
WizardImageFile=art\wizard-164x314.bmp,art\wizard-246x459.bmp,art\wizard-328x628.bmp
WizardSmallImageFile=art\wizard-small-55.bmp,art\wizard-small-64.bmp,art\wizard-small-80.bmp,art\wizard-small-110.bmp
UninstallDisplayIcon={app}\AlpekaBOT.exe

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
; checkedonce: la casilla recuerda lo que se eligió en la primera instalación
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"; Flags: checkedonce

[InstallDelete]
; Sin esto quedarían archivos sueltos de la versión anterior mezclados con los nuevos
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\AlpekaBOT\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\AlpekaBOT"; Filename: "{app}\AlpekaBOT.exe"
Name: "{autodesktop}\AlpekaBOT"; Filename: "{app}\AlpekaBOT.exe"; Tasks: desktopicon

[Run]
; Sin skipifsilent: tras una actualización silenciosa la app se vuelve a abrir sola
Filename: "{app}\AlpekaBOT.exe"; Description: "Abrir AlpekaBOT"; Flags: nowait postinstall
