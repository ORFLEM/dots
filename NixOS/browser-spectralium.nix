{ pkgs, unstablePkgs, ... }:
let
  firefox = unstablePkgs.firefox;
  launcher = pkgs.writeShellScriptBin "firefox-spectralium" ''
    set -eu
    profile="$HOME/.local/share/firefox-spectralium/clean-profile"
    if [ "''${1-}" = --clean ]; then shift; fi
    if [ "''${1-}" = --version ]; then exec ${firefox}/bin/firefox --version; fi
    exec ${firefox}/bin/firefox --profile "$profile" "$@"
  '';
  desktop = pkgs.makeDesktopItem {
    name = "firefox-spectralium";
    desktopName = "Firefox Spectralium";
    genericName = "Web Browser";
    exec = "${launcher}/bin/firefox-spectralium %u";
    icon = "${firefox}/share/icons/hicolor/128x128/apps/firefox.png";
    terminal = false;
    categories = [ "Network" "WebBrowser" ];
    mimeTypes = [ "text/html" "application/xhtml+xml" "x-scheme-handler/http" "x-scheme-handler/https" ];
  };
in {
  environment.systemPackages = [ firefox launcher desktop ];

  # System fallback. An explicit choice in the user's mimeapps.list still wins.
  environment.etc."xdg/mimeapps.list".text = ''
    [Default Applications]
    text/html=firefox-spectralium.desktop;
    application/xhtml+xml=firefox-spectralium.desktop;
    x-scheme-handler/http=firefox-spectralium.desktop;
    x-scheme-handler/https=firefox-spectralium.desktop;
  '';
}
