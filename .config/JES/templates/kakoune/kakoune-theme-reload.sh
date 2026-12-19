#!/bin/sh
set -eu
session=${1:-all}
case ${JES_THEME_MODE:-} in light|dark) ;; *) exit 0 ;; esac
conf=${XDG_CONFIG_HOME:-$HOME/.config}/kak
theme=${JES_THEME_FILE:-}
[ -n "$theme" ] && [ -f "$theme" ] && [ -f "$conf/colors/hex_steel.kak" ] && [ -f "$conf/kakrc" ] || exit 0
[ "$(realpath -e -- "$theme")" = "$(realpath -e -- "$conf/colors/hex_steel.kak")" ] || exit 0
grep -Eq '^[[:space:]]*colorscheme[[:space:]]+hex_steel[[:space:]]*(#.*)?$' "$conf/kakrc" || exit 0
sessions=$(command kak -l 2>/dev/null) || exit 0
printf '%s\n' "$sessions" | while IFS= read -r name; do
    [ -n "$name" ] || continue
    [ "$session" = all ] || [ "$session" = "$name" ] || continue
    if [ "$session" = all ]; then
        # Run in the session scope, without picking a client or accessing its buffers.
        printf '%s\n' 'try %{ evaluate-commands %sh{
            [ "$kak_opt_jes_follow_spectralium" = true ] || exit 0
            printf "%s\n" "colorscheme hex_steel"
        } }' | command kak -p "$name" || continue
    else
        printf '%s\n' 'colorscheme hex_steel' | command kak -p "$name" || continue
    fi
done
