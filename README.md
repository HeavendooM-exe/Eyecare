# EyeCare

An eye-comfort app for Windows. It warms your screen, dims it past the usual limit, takes the color out for reading, and reminds you to rest your eyes. Think CareUEyes, with its own look.

Current version: 2.6.0

## Download

Get the installer, the zip or the plain exe from the [latest release](https://github.com/HeavendooM-exe/Eyecare/releases/latest). Windows 10 and 11.

The app checks GitHub for new versions once a day. You can turn that off in General.

## What it does

- **Warm filter in Kelvin** from 6500 K down to 2700 K, plus brightness.
- **Extra dim** that goes darker than your screen's own limit.
- **Grayscale** from 0 to 100 percent, for reading.
- **Presets**: Normal, Reading, Night, Grayscale, and your own.
- **Schedule**: custom times, or automatic sunset to sunrise from your coordinates.
- **Per-app profiles**, for example no tint while Photoshop is focused.
- **Break reminders** (20-20-20) with eye exercises, an optional sound, and idle detection. A long absence counts as a break.
- **Bedtime nudge** that warms and dims the screen overnight until 05:00.
- **Floating button** that hides at a screen edge. Move the mouse there and it slides out. Click it for warmth, brightness and modes. Drag it to move it to another edge. Its opacity is set in the Look tab.
- **Quick panel**: click the tray icon.
- **Fix screen** if anything ever looks wrong.
- **Stats**, settings backup (import and export), and start with Windows.
- **Look**: Red & Black, Dark and Light themes, your own accent color, and a roundness slider.

When several things apply, the order is: pause, then app profile, then schedule, then your manual settings.

## Hotkeys

They work in any app.

- Ctrl+Alt+E: filter on or off
- Ctrl+Alt+Up and Ctrl+Alt+Down: brighter and dimmer
- Ctrl+Alt+P: pause or resume
- Ctrl+Alt+G: grayscale on or off
- Ctrl+Alt+R: fix the screen

## Run from source

```
pip install -r requirements.txt
python eyecare.py
```

The files `eyecare.py`, `eyecare_ui.py` and `eyecare_widget.py` must sit in the same folder as `eyecare.ico` and `logo.png`.

## Build

Run `build.bat`. It makes the exe, the zip and the installer (the installer needs Inno Setup 6).

Releases are built on GitHub by `.github/workflows/release.yml`. The tag must be `v` plus the version inside `eyecare.py`, for example `v2.6.0`.

## Settings and logs

Everything is stored on your PC in `%APPDATA%\EyeCare`: `settings.json`, `stats.json` and `eyecare.log`.

## Code signing policy

We are applying for free code signing from the SignPath Foundation. Until it is approved, the installer is unsigned and Windows may show a blue warning.

Once approved: free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

- **Roles**: the maintainer, Nazmul Hossain (GitHub: HeavendooM-exe), is author, reviewer and approver.
- **What is signed**: only binaries built from this repository by the GitHub Actions workflow.
- **Security**: everyone with access uses multi-factor authentication on GitHub and SignPath.

## Privacy

EyeCare does not collect or send your data. Settings and stats stay on your PC. The only network request is the optional update check, which contacts GitHub.

## License

MIT. See the LICENSE file.
