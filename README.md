# EyeCare

A lightweight eye-protection app for Windows, inspired by CareUEyes. It warms your screen colors to cut blue light, dims the display, and reminds you to rest your eyes. It is written in Python with no heavy dependencies.

> Windows only. It uses the Windows gamma ramp API, so it will not run on macOS or Linux.

## Features

- **Blue light filter:** adjustable warmth and brightness
- **Presets:** Normal, Reading and Night in one click
- **Break reminders:** the 20-20-20 rule by default (every 20 minutes, look away for 20 seconds), with adjustable times
- **Schedule:** switch to a preset automatically, such as Night from 19:00 to 06:00 (overnight ranges work)
- **Per-app profiles:** give an app its own settings while it is focused, for example no tint in a photo editor
- **System tray:** closing the window hides the app in the tray; the tray menu has quick actions
- **Start with Windows:** optional, and it can start hidden in the tray
- **Saved settings:** stored in `%APPDATA%\EyeCare\settings.json`
- **Safe by design:** the screen resets to normal when the app exits, and brightness never drops below 30%

## Download (easiest)

1. Go to the **Releases** page of this repository and download `EyeCare.zip`.
2. Unzip it and move `EyeCare.exe` to a permanent folder, such as `C:\EyeCare`.
3. Double-click `EyeCare.exe`.

Windows may show "Windows protected your PC" because the app is not code-signed. Click **More info**, then **Run anyway**. Some antivirus programs also flag apps built with PyInstaller by mistake. If that bothers you, run from source (below) and read the code first.

## Run from source

Requirements: Windows and Python 3.8 or newer.

```bat
pip install -r requirements.txt
python eyecare.py
```

`pystray` and `pillow` provide the tray icon. Without them the app still works, but closing the window exits the app.

## Build the .exe yourself

```bat
build.bat
```

This installs PyInstaller and creates `dist\EyeCare.exe`.

## How to use it

| Tab | What it does |
| --- | --- |
| **Filter** | Turn the filter on or off, set warmth and brightness, pick a preset |
| **Break** | Turn reminders on or off, set work minutes and rest seconds, or take a break now |
| **Schedule** | Pick start and end times (`HH:MM`) and the preset to use in that window |
| **Apps** | Add apps by exe name (use **Detect in 3s** to grab the focused app) with their own warmth and brightness |
| **General** | Start with Windows, start hidden in the tray |

**Which setting wins?** App profile, then schedule, then your manual settings. The Filter tab shows which one is active.

**Start with Windows** stores the path of the file you ran. Move `EyeCare.exe` to its permanent folder first, then tick the box. If you move it later, untick and re-tick it.

## Known limitations

- Some fullscreen games and GPU drivers reset the gamma ramp. EyeCare reapplies the filter every 30 seconds, but a few setups may still override it.
- Windows restricts how extreme the gamma ramp can be, so very strong settings may be limited by the system.
- Per-app profiles apply to the whole screen while that app is focused, not just to its window.

## Troubleshooting

- **Screen too dim or too orange:** right-click the tray icon and choose **Quit**. The screen returns to normal. Then lower the warmth or raise the brightness.
- **No tray icon:** run `pip install pystray pillow` and restart the app.
- **Windows hides the tray icon:** click the **^** arrow and drag the eye icon onto the taskbar.
- **Nothing happens when I double-click it:** the app allows only one copy at a time. Look for the eye icon in the tray and choose **Open EyeCare**.

## Project files

| File | Purpose |
| --- | --- |
| `eyecare.py` | The whole app |
| `requirements.txt` | Python packages for the tray icon |
| `build.bat` | Builds the standalone `.exe` with PyInstaller |

## License

Add a license before sharing widely. If you aren't sure which, MIT is a common, simple choice. GitHub can add it for you under **Add file, Create new file, `LICENSE`**.
