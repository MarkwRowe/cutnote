# Cutnote for Windows

Download Cutnote.exe from a verified release and open it on Windows x64. The first launch expands a local runtime. If WebView2 is missing, the optional Microsoft installer needs internet access. No Python, .NET or FFmpeg setup is needed. This preview excludes dictation.

The app stores its library in %LOCALAPPDATA%\CutnotePrivate\Workspace. Keep this folder and your Windows account accessible. Saved working notes use Windows account protection. Media files and exported reviews remain readable on disk. Import only trusted footage.

## Build from the repository root

Use Windows x64, Python 3.12 with pip, Node 22 or newer, WebView2, PowerShell 7 and .NET SDK 10.0.405. From the project root run `./windows/build.ps1` in PowerShell. This builds, runs the embedded Python tests, and opens the packaged host in an isolated smoke test. The single file to sign is `windows/dist/Cutnote.exe`. For a build without the smoke test, use the following commands.

```powershell
dotnet restore windows/host --locked-mode
python windows/prepare.py
node --test windows/tests/suggestions.test.cjs
dotnet publish windows/host --no-restore -c Release -o windows/dist
```

The Windows host uses the private desktop adapter. The original cross-platform launcher and its library remain independent. Build inputs include the [Python embeddable distribution](https://www.python.org/downloads/release/python-31411/), locked Python wheels, .NET, the Microsoft WebView2 SDK and Microsoft-signed Evergreen installer, and standalone [FFmpeg 9.1 essentials programs](https://github.com/GyanD/codexffmpeg/releases/tag/9.1). The extracted runtime contains their notices, including media/LICENSE and media/README.txt. The MIT license covers Cutnote. The bundled media tools include GPL components. Before public distribution, provide the matching complete corresponding source, build scripts and notices for the distributed binaries, and review codec licensing and Microsoft redistribution terms. Do not publish the build as a trusted Windows release without verifying and signing it.
