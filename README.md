# _ORFLEM_\'s dotfiles

## based on NixOS, primary WM - driftwm

> !WARNING!
>
> This dotfiles don't good for ctrl c - ctrl v because it's snapshot for \_ORFLEM\_\'s PC
> In this dotfiles you should look on NixOS configurations - it's very big config, it's eat a lot of ssd. You should modify this config!
> Dotfiles hardcored on author monitor, in wm configs you need change output params

### Install the home dotfiles

From the repository root, run `python3 install-dotfiles.py`. This copies the entire public `.config/` snapshot and both Bash files into your home directory. It does not replace existing files, follow existing directory symlinks, or source Bash configs. Use `--jes-only` for just JES. The older `install-jes-config.py` command now opens the same installer.

### NixOS snapshot

JES comes from [ORFLEM/just_enough_shell](https://github.com/ORFLEM/just_enough_shell); no local JES checkout is required. If the snapshot has no `flake.lock`, run `nix flake lock "$HOME/nixos-dots"` to generate one before evaluating the prepared system.

The original snapshot targets ORFLEMPC. Prepare a separate copy for another host:

```sh
python3 install-dotfiles.py --prepare-nixos ~/nixos-dots
```

All five flags are optional: the installer detects the hostname, account name, description, timezone and preferred desktop from the installed OS. If it cannot detect the timezone or desktop, it falls back to UTC and DriftWM. Use `--hostname`, `--username`, `--description`, `--timezone` and `--preferred-wm` to override them.

This creates a separate flake with a generated `user-config.toml`; it never writes to `/etc/nixos` or runs a rebuild. Add your own `hardware-configuration.nix` and review the mounts and machine-specific settings before using it. The flake accepts both `preferred_WM` and the older spelling `prefered_WM`.

After adding the hardware file, evaluate the prepared system without applying it. Replace `my-pc` with the hostname in the generated TOML:

```sh
nix eval --raw "path:$HOME/nixos-dots#nixosConfigurations.my-pc.config.system.build.toplevel.drvPath"
```

### JES v2 config and wallpapers

The snapshot contains no API keys. Select `131029294_p3.jpg` in the wallpaper picker for the desktop; the lockscreen uses `melancholic-forest-moewalls-com.mp4`. Other, older examples in the repo are not part of this snapshot.

The installer resolves the lockscreen video path for the current home directory. On an existing setup, back up your config and merge the files manually; the installer does not overwrite your wallpaper selection. The snapshot includes VW versions of huizabro, huizabro-api12, Track ID and Bonsai Chat. They are disabled by default; review their manifests before enabling them. Track ID and Bonsai Chat need their own runtime dependencies and explicit native panel permission.

Color templates use JES Spectralium; a separate Matugen installation is not needed. Helix and Kvantum use the theme named `spectralium`.

### Bash

The full installer copies both Bash files when they are absent; review and merge manually if they already exist.

### Kakoune

The full installer includes the Kakoune keybindings and the bundled `hex_steel` theme. Clipboard mappings use `wl-clipboard`. JES can update the bundled theme through its Kakoune Spectralium template.

### Images:
#### Panels
![JES bar on DriftWM](./images/1.webp)
![Weather panel](./images/2.webp)

#### Wallpaper picker
![Wallpaper picker](./images/3.webp)

#### Player and audio
![Player panel](./images/4.webp)
![Audio panel](./images/5.webp)

#### Power menu
![Power menu](./images/6.webp)

#### Jwindow
![Jwindow system overview](./images/7.webp)

#### OSD
![Volume OSD](./images/8.webp)

#### Launcher
![Application launcher](./images/9.webp)

#### Lockscreen
![Lockscreen preview](./images/10.webp)
