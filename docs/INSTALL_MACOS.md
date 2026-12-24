# Install Hertzon on a Mac

You need no experience with Terminal and no Python for this. You download one file, double-click it, type one
word in Terminal and drag a file into the window. The rest runs by itself and takes a few minutes, depending on
your internet connection.

## Before you start

Open the Apple menu at the top left of the screen and choose **About This Mac**.

- **Chip** must say **Apple M1** or newer (M2, M3, ...). If it says *Intel*, see [Intel Macs](#intel-macs).
- **macOS** should be **15 (Sequoia) or newer**. This is the version the package is tested on.

The installation downloads about 1 GB, so use a good connection. For a Mac without internet, see
[Install without internet](#install-without-internet).

## Install

### 1. Download

Open the [latest release](https://github.com/c8501024/Hertzon/releases/latest), scroll down to **Assets** and click
**`Hertzon-<version>-macos-arm64.tar.gz`**. `<version>` stands for the current version number.

Take the file **without** `offline` in its name.

### 2. Unpack

Open your **Downloads** folder in Finder and double-click the file. A folder **`Hertzon-<version>`** appears next to it.
Open that folder. You will need the file **`install.sh`** in it in a moment.

(Safari may already have unpacked a part of it, and the file then ends in `.tar`. Double-click it all the same.)

### 3. Open Terminal

Press **Cmd + Space**, type **Terminal** and press **Return**. A window with a line of text and a cursor opens. Place it
next to the Finder window so that you see both.

### 4. Start the installation

1. Click into the Terminal window and type **`bash`** followed by **a space**. Do not press Return yet.
2. Drag **`install.sh`** from the Finder window into the Terminal window and let go. Terminal writes the location of the
   file behind `bash`.
3. Click into the Terminal window and press **Return**.

![Type bash and a space in Terminal, drag install.sh from the Finder window into it, press Return](screenshots/macos_install_drag.png)

### 5. Answer the questions

Not every question appears on every Mac.

| What you see | What to do |
| --- | --- |
| *"Terminal" would like to access files in your Downloads folder* | Click **Allow**. The installer lies in that folder. |
| `Install SPARTA? [Y/n]` | Press **Return** for yes. SPARTA is an optional solver, about two to three times faster on a Mac. It is a separate program under the AGPL-3.0 licence. |
| `Put Hertzon.app into /Applications with administrator rights (sudo)? [Y/n]` | Press **Return**, then type the password of your Mac and press **Return** again. Terminal shows nothing while you type the password; this is normal. Without an administrator password, type `n`: Hertzon then goes to the *Applications* folder in your home folder. |

Leave the window open until you see this line:

```text
Hertzon is installed: open it from the Applications folder, Launchpad or Spotlight
```

`Installing packages` and `Preparing the solver` each take a few minutes, sometimes without any new text.

### 6. Start Hertzon

Open **Hertzon** from the **Applications** folder, or press **Cmd + Space**, type **Hertzon** and press **Return**. The
first start takes longer than later ones. To keep Hertzon in the Dock, Control-click its icon there and choose
**Options > Keep in Dock**.

You can close Terminal now and delete the downloaded file and the unpacked folder. The [tutorial](TUTORIAL.md) shows the
first simulation.

## Update

Hertzon tells you when a new version is out. Click **Install** in that dialog. **Help > Check for Updates...** checks at
any time. You can also download the new package and repeat the steps above. Your settings and projects are kept either
way.

## Uninstall

This removes the program and its examples. If you changed an example and want to keep it, save it in another folder first.
Your own projects in other folders stay. Open Terminal, enter this line and press **Return**:

```bash
bash ~/Library/Application\ Support/Hertzon/uninstall.sh
```

If macOS asks about the pasted text, check that it is this line and choose **Paste Anyway**, or type it by hand.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| `permission denied` | The word `bash` was missing. Do step 4 again and type `bash` and a space before you drag the file. |
| `no such file or directory: bash/Users/...` | The space after `bash` was missing. Do step 4 again. |
| `Operation not permitted` | Terminal may not read the Downloads folder. Open **System Settings > Privacy & Security > Files and Folders**, switch on **Downloads Folder** for **Terminal**, and do step 4 again. Or move the `Hertzon-<version>` folder into your home folder and drag `install.sh` from there. |
| `This package is for Macs with Apple Silicon` | Your Mac has an Intel processor, see [Intel Macs](#intel-macs). |
| `This package is for macOS` or a file that does not open | You downloaded the package for another system. Take the one with `macos-arm64` in its name. |
| `Package installation failed` | Usually the connection was interrupted. Do step 4 again; what is already installed is kept. |
| Hertzon does not open | Do step 4 again. If that does not help, report it as described below. |

Still stuck? Open an [issue](https://github.com/c8501024/Hertzon/issues) with your macOS version, your chip and the text
from the Terminal window (click into it, **Cmd + A**, **Cmd + C**). If Hertzon was installed but does not start, add the
file `hertzon.log`: in Finder choose **Go > Go to Folder...** and enter `~/Library/Application Support/Hertzon`.

## Install without internet

On a computer with internet, download **`Hertzon-<version>-macos-arm64-offline.tar.gz`** (about 0.8 GB) from the same
release page and copy it to the Mac, for example with a USB stick. Then follow the same steps from
[Unpack](#2-unpack) on. The package contains everything, so nothing is downloaded.

## Intel Macs

There is no ready package for Intel Macs. Hertzon has to be set up by hand there, which needs Python and a Rust compiler:
see *macOS, manually* in the [README](../README.md#install).

## What the installer does

It installs for your user only and changes nothing in the system:

- the program with its own Python 3.13 in `~/Library/Application Support/Hertzon`,
- `Hertzon.app` in `/Applications`, which opens `.hzn` projects,
- the command `hertzon` in `~/.local/bin`.

Hertzon has no Apple developer signature yet. The installer makes `Hertzon.app` on your Mac, so macOS does not block it. You
can read the script before you run it: [install.sh](../packaging/macos/install.sh).
