function fancy_prompt {
    # 1. Сразу захватываем код возврата предыдущей команды
    local exit_status="$?"

    # Цвета
    local TIME_COLOR="\[\033[01;36m\]"    # Голубой (время)
    local USER_COLOR="\[\033[01;32m\]"    # Зелёный (ник)
    local DIR_COLOR="\[\033[01;34m\]"     # Синий (путь)
    local GIT_COLOR="\[\033[01;35m\]"     # Пурпурный (гит)
    local ERROR_COLOR="\[\033[01;31m\]"   # Красный (ошибки)
    local BRACKET_COLOR="\[\033[01;32m\]" # Зелёный (скобки и $)
    local RESET="\[\033[00m\]"            # Сброс цвета

    # Время (ЧЧ:ММ)
    local current_time="\D{%H:%M}"

    # Пользователь
    local username="\u"

    # Директория (сокращения)
    local dir="$PWD"
    dir="${dir/#$HOME/\~}"
    dir="${dir/#\~\/projects/\~\/proj}"
    dir="${dir/#\~\/documents/\~\/doc}"
    dir="${dir/#\~\/downloads/\~\/dl}"
    dir="${dir/#\~\/music/\~\/mus}"
    dir="${dir/#\~\/videos/\~\/vid}"
    dir="${dir/#\~\/pictures/\~\/pic}"
    dir="${dir/#\~\/.config/\~\/confs}"

    # Быстрый Git-промпт
    local git_branch=""
    # Проверяем, в репозитории ли мы, читая HEAD напрямую без вызова тяжелых утилит
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        local branch
        branch=$(git symbolic-ref --short HEAD 2>/dev/null || git rev-parse --short HEAD 2>/dev/null)
        
        # Быстрая проверка изменений: 
        # --no-optional-locks не дает гиту обновлять индекс во время промпта
        # --porcelain=v1 -unormal выдает мгновенный статус без глубокого сканирования
        if git --no-optional-locks status --porcelain=v1 -unormal 2>/dev/null | grep -q .; then
            git_branch=" ${ERROR_COLOR}${branch}${RESET}"  # Красный, если есть модифицированные/индексированные файлы
        else
            git_branch=" ${GIT_COLOR}${branch}${RESET}"     # Пурпурный, если всё чисто
        fi
    fi

    # Код возврата
    local status_prompt=""
    if [ "$exit_status" -ne 0 ]; then
        status_prompt=" ${ERROR_COLOR}{ec: ${exit_status}}${RESET}"
    fi

    # Формируем промпт, сбрасывая цвет корректно после \$
    PS1="\# ${BRACKET_COLOR}[${TIME_COLOR}${current_time}${RESET} - ${USER_COLOR}${username}${RESET}:${DIR_COLOR}${dir}${RESET}${git_branch}${status_prompt}${BRACKET_COLOR}]\$${RESET}  "
}

# Обновляем промпт перед каждой командой
PROMPT_COMMAND="fancy_prompt"
if [[ -z "$TMUX" && -z "$SSH_TTY" && $- == *i* && -z "$_SHELL_INIT_DONE" ]]; then
    export _SHELL_INIT_DONE=1
    cd ~
fi

    # exports
    export EDITOR=kak
    export PATH=$HOME/.local/bin:$PATH
    export HISTCONTROL=ignoredups:erasedups:ignorespace

    # wallpaper engine
    alias linwp='linux-wallpaperengine -r DP-3 --bg'

    # Показать картинки
    alias shw-img='chafa --format=sixel --scale max'

    # games
    alias tetris='bastet'
    alias snake='nsnake'
    alias moonbuggy='moon-buggy'

    # for unixPORN
    alias tty-clock='tty-clock -s -c -C 5'
    alias pipes.sh='pipes.sh -p 5 -f 60 -r 0'

    # git
    alias pushall="git push github main && git push gitlab"
    alias gitgc="git gc --aggressive --prune=now"
    alias gtree="tree -I 'vendor|.git'"

    # change ls on lsd
    alias ls='lsd --group-dirs first --date relative --size short --icon auto -a'

    # clear
    alias c='clear'

    kak() {
        local arg skip=0 cwd base hash
        for arg in "$@"; do
            if (( skip )); then skip=0; continue; fi
            case "$arg" in
                --) break ;;
                -e|-E|-ui|-debug) skip=1 ;;
                -s|-c|-C|-p|-l|-clear|-version|-help|--help|-d|-f|-i|-q)
                    command kak "$@"; return ;;
            esac
        done
        cwd=$(pwd -P) || return
        base=${cwd##*/}
        base=$(printf '%s' "${base:-root}" | LC_ALL=C tr -cs 'A-Za-z0-9._-' '_' | cut -c1-40)
        hash=$(printf '%s' "$cwd" | sha256sum) || return
        command kak -C "${base:-folder}-${hash:0:8}" "$@"
    }

    # root
    alias op='su -'

    # NixOS
	  # Быстрая пересборка
    alias nrs='sudo nixos-rebuild switch'
	  
	  # Тестовая сборка (без применения)
	  alias nrb='sudo nixos-rebuild test'
	  
	  # Откат на предыдущую генерацию
    alias nrr='sudo nixos-rebuild switch --rollback'
	  
	  # Просмотр различий между поколениями
    alias ndiff='sudo nix store diff-closures /run/current-system /var/run/current-system'
	  
    	# Очистка старых поколений
	  alias ngc='sudo nix-collect-garbage -d'

    # micro
    alias mic='micro'
    alias mic-nix='micro /etc/nixos/configuration.nix'

    # helix
    alias hx-hypr='hx ~/.config/hypr/hyprland.conf'
    alias hx-sway='hx ~/.config/sway/config'
    alias hx-zwwm='hx ~/.config/zwwm/config.zw'
    alias hx-driftwm='hx ~/.config/driftwm/config.toml'
    alias hx-niri='hx ~/.config/niri/config.kdl'
    alias hx-nix='sudo hx /etc/nixos/configuration.nix'

    # быстрый доступ
    alias cdqs='cd ~/.local/JES/quickshell'
    alias cdjes='cd ~/gits/just_enough_shell'
    alias cdconf='cd ~/.config/'
    alias cdnix='cd /etc/nixos/'

    # python
    alias py='python'
