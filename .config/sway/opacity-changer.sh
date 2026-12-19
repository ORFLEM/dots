#!/bin/sh
# One daemon per Sway session; lock released automatically on exit.
: "${XDG_RUNTIME_DIR:?}" "${SWAYSOCK:?}"
exec 9>"$XDG_RUNTIME_DIR/jes-opacity-${SWAYSOCK##*/}.lock"
flock -n 9 || exit 0

refresh() {
    commands=$(swaymsg -t get_tree -r | jq -r '
        [.. | objects | select(.type == "con" or .type == "floating_con")
         | select(.app_id != null or .window != null)
         | (.app_id // .window_properties.class // "") as $app
         | select(($app | test("^(eww|rofi)$"; "i")) | not)
         | (if ($app | test("^zoom$"; "i")) or ((.name // "") | test("^(Картинка в картинке|picture.in.picture)$"; "i")) then 1
            elif .focused then 0.85 else 0.45 end) as $opacity
         | "[con_id=\(.id)] opacity \($opacity)"] | join("; ")') || return
    [ -z "$commands" ] || swaymsg -q "$commands"
}

# Subscription acknowledgement triggers initial refresh.
swaymsg -t subscribe -m -r '["window","workspace"]' | while IFS= read -r event; do
    case $(printf '%s\n' "$event" | jq -r 'if .success == true then "initial" else .change // "" end') in
        initial|focus|new|close|title|move|floating|init|empty) refresh ;;
    esac
done
