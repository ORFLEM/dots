# hex_steel x spectralium — Kakoune
# Muted contrast variant; original Spectralium UI retained.
try %{ remove-hooks global hex-steel-cursor }
set-face global Default rgb:a8aeae,default
set-face global comment rgb:b4aba7
set-face global constant rgb:d0a38d
set-face global value rgb:d0a38d
set-face global number rgb:d0a38d
set-face global builtin rgb:c0a7a8
set-face global function rgb:bbbdb9
set-face global method rgb:c6a5a5
set-face global macro rgb:cba3a3
set-face global keyword rgb:9fb0b1
set-face global control_flow rgb:9fb9b5
set-face global operator rgb:a0b0af
set-face global punctuation rgb:adb8b8
set-face global string rgb:9eb0b1+i
set-face global regex rgb:9eb0b1
set-face global type rgb:9fb9b5+b
set-face global module rgb:9fb0b1+b
set-face global variable rgb:a8aeae
set-face global identifier rgb:a8aeae
set-face global parameter rgb:a2afb1
set-face global field rgb:afacac
set-face global attribute rgb:caa4a4
set-face global label rgb:a8aeae
set-face global meta rgb:b9aaa8
set-face global error rgb:ff8e68+b
set-face global StatusLine rgb:a8aeae
set-face global StatusLineMode rgb:afacac
set-face global StatusLineInfo rgb:a8aeae
set-face global StatusLineValue rgb:e6989a
set-face global Prompt rgb:a8aeae
set-face global Whitespace rgb:afacac
set-face global BufferPadding rgb:afacac
set-face global documentation rgb:eceae9,rgb:41707d+i
set-face global comment_doc documentation
set-face global string_escape rgb:d0a38d
set-face global enum rgb:d0a38d
set-face global special rgb:cba3a3
set-face global Information rgb:a8aeae
set-face global MatchingChar rgb:f23672,rgb:0e0e0d+b
set-face global StatusCursor rgb:0e0e0d,rgb:d4d987
evaluate-commands %sh{ printf '%s\n' 'set-face global MenuForeground rgb:d4d987,rgb:#222127' | tr -d '#' }
set-face global MenuBackground rgb:a8aeae
evaluate-commands %sh{ printf '%s\n' 'set-face global LineNumbers rgb:afacac,rgb:222127' | tr -d '#' }
evaluate-commands %sh{ printf '%s\n' 'set-face global LineNumberCursor rgb:d4d987,rgb:222127' | tr -d '#' }
evaluate-commands %sh{ printf '%s\n' 'set-face global LineNumbersWrapped rgb:afacac,rgb:222127' | tr -d '#' }
evaluate-commands %sh{ printf '%s\n' 'set-face global PrimarySelection rgb:1c1b20,rgb:#c6bde8' | tr -d '#' }
evaluate-commands %sh{ printf '%s\n' 'set-face global SecondarySelection rgb:1c1b20,rgb:#c6bde8' | tr -d '#' }
set-face global PrimaryCursor rgb:0e0e0d,rgb:d4d987
set-face global SecondaryCursor rgb:1d1e1b,rgb:f69c3c
set-face global PrimaryCursorEol rgb:0e0e0d,rgb:d4d987
set-face global SecondaryCursorEol rgb:1d1e1b,rgb:f69c3c
set-face global DiagnosticError rgb:ff8e68+u
set-face global DiagnosticWarning rgb:ffbf00+u
set-face global DiagnosticInfo rgb:dad7d5+u
set-face global DiagnosticHint rgb:42baff+u
set-face global DiffAdded rgb:c9d400
set-face global DiffRemoved rgb:ff8e68
set-face global DiffChanged rgb:36b6ff
set-face global InlayHint rgb:a8adb6

hook -group hex-steel-cursor global ModeChange .*:insert %{
    set-face window PrimaryCursor rgb:ffffff,rgb:f23672
    set-face window PrimaryCursorEol rgb:ffffff,rgb:f23672
}
hook -group hex-steel-cursor global ModeChange insert:.* %{
    set-face window PrimaryCursor rgb:0e0e0d,rgb:d4d987
    set-face window PrimaryCursorEol rgb:0e0e0d,rgb:d4d987
}
