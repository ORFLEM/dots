{
  description = "NixOS flake для ORFLEMPC";

  inputs = {
    jes.url = "github:ORFLEM/just_enough_shell";

    # --- Nixpkgs ---
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
    nixpkgs-unstable.url = "github:NixOS/nixpkgs/nixos-unstable";
    nur.url = "github:nix-community/NUR";

    home-manager = {
      url = "github:nix-community/home-manager/release-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    keyboard-center = {
      url = "git+https://altlinux.space/dark-siders/keyboard-control";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    driftwm = {
        url = "github:malbiruk/driftwm";
        inputs.nixpkgs.follows = "nixpkgs";
    };
    zwwm = {
        url = "github:zwwmWM/zwwm";
        inputs.nixpkgs.follows = "nixpkgs";
    };
    persway.url = "github:saylesss88/persway";

    # ── Hermes Agent: используем форк, который корректно определяет версию ──
    nix-hermes.url = "github:0xrsydn/nix-hermes-agent";

    helix-fork = {
      url = "github:gj1118/helix";
      flake = false;
    };
  };

  outputs = { self, nixpkgs, nixpkgs-unstable, nur, home-manager, nix-hermes, driftwm, zwwm, keyboard-center, helix-fork, jes, ... }@inputs:
  let
    system = "x86_64-linux";
    rawUserConfig = builtins.fromTOML (builtins.readFile ./user-config.toml);
    userConfig = rawUserConfig // {
      prefered_WM = rawUserConfig.preferred_WM or (rawUserConfig.prefered_WM or "driftwm-session");
    };

    specialArgs = { inherit inputs system userConfig; };

    unstablePkgs = import nixpkgs-unstable {
      inherit system;
      config.allowUnfree = true;
    };

    helixForkOverlay = final: prev:
    let
      forkSrc = final.fetchFromGitHub {
        owner = "gj1118";
        repo = "helix";
        rev = "7170ccd18d56797de3e0c6bf710d9fe3010147fb";
        hash = "sha256-W1gYj6bKl3KVQf91wJ2BYwHQy5qZgyyc8KPaXpNFEY8=";
      };
    in {
      helix-unwrapped = prev.helix-unwrapped.overrideAttrs (old: {
        version = "25.07.1-fork-gj1118";
        src = forkSrc;
        cargoHash = null;
        dontVersionCheck = true;
        cargoDeps = final.rustPlatform.fetchCargoVendor {
          name = "helix-unwrapped-25.07.1-fork-gj1118-vendor";
          src = forkSrc;
          hash = "sha256-K+yLJo8urBFpgF5uqt5ZajN7HV4KPbLk503Y31t1588=";
        };
        postPatch = (old.postPatch or "") + ''
          grep -rl 'once_cell::sync::Lazy' helix-*/src | while read -r f; do
            sed -i \
              -e 's/once_cell::sync::Lazy/std::sync::LazyLock/g' \
              -e 's/\bLazy::/LazyLock::/g' \
              -e 's/\bLazy</LazyLock</g' \
              "$f"
          done
          NEED=""
          for crate in helix-*/; do
            crate=''${crate%/}
            [ -d "$crate/src" ] || continue
            grep -rqs 'once_cell' "$crate/src" || continue
            grep -q '^once_cell' "$crate/Cargo.toml" && continue
            NEED="$NEED $crate"
            if grep -q '^\[dependencies\]' "$crate/Cargo.toml"; then
              sed -i '0,/^\[dependencies\]/s//[dependencies]\nonce_cell = "1"/' "$crate/Cargo.toml"
            else
              printf '\n[dependencies]\nce_cell = "1"\n' >> "$crate/Cargo.toml"
            fi
          done
          for lock in Cargo.lock /build/*vendor*/Cargo.lock; do
            [ -f "$lock" ] || continue
            for crate in $NEED; do
              CRATE="$crate" awk '
                BEGIN { t = ENVIRON["CRATE"]; inblk = 0; hit = 0 }
                $0 == "[[package]]"       { inblk = 0 }
                $0 == "name = \"" t "\"" { inblk = 1 }
                inblk && !hit && $0 == "dependencies = [" {
                  print; print " \"once_cell\","; hit = 1; next
                }
                { print }
                END { if (!hit) exit 1 }
              ' "$lock" > "$lock.tmp" && mv "$lock.tmp" "$lock"
            done
          done
        '';
      });
    };
  in {
    nixosConfigurations.${userConfig.hostname} = nixpkgs.lib.nixosSystem {
      inherit system specialArgs;

      modules = [
        ./configuration.nix
        { _module.args = { inherit unstablePkgs; }; }

        { nixpkgs.overlays = [ nur.overlays.default helixForkOverlay jes.overlays.default ]; }

        home-manager.nixosModules.home-manager
        driftwm.nixosModules.default
        keyboard-center.nixosModules.default
        zwwm.nixosModules.default
        jes.nixosModules.default

        # ── Hermes Agent: правильный модуль из форка ──
        nix-hermes.nixosModules.hermes-agent
      ];
    };
  };
}
