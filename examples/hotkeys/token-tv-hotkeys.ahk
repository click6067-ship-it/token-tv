#Requires AutoHotkey v2.0
#SingleInstance Force
; TokenTV screen hotkeys for Windows: hold one screen on the clock with a key.
;   Combo + 1   the face        Combo + 2, 3 ...   a session (the number in its screen's corner)
;   Combo + 0   the loop again, from the start
; TokenTV never watches the keyboard: this script sends the number to the TokenTV running on this computer.

; The keys held with the number. ^ Ctrl, + Shift, ! Alt, # Win; > right side only, < left side only.
; Right Ctrl + Right Shift by default; for example "^!" would be either Ctrl + either Alt.
Combo := ">^>+"

; Where TokenTV says its address while it runs: beside the config `token-tv start` uses.
LiveUrl := EnvGet("USERPROFILE") "\.config\token-tv\state\live.url"

Loop 10 {
    Hotkey(Combo . (A_Index - 1), Show.Bind(A_Index - 1))
}

Show(screen, *) {
    try {
        url := Trim(FileRead(LiveUrl), " `t`r`n")
    } catch {
        Tip("TokenTV is not running on this computer")
        return
    }
    try {
        http := ComObject("WinHttp.WinHttpRequest.5.1")
        http.SetTimeouts(1000, 1000, 2000, 2000)
        http.Open("POST", url "/display/show", false)
        http.SetRequestHeader("Content-Type", "application/json")
        http.Send('{"screen": ' screen '}')
        if (http.Status != 200)
            Tip(Refusal(http.ResponseText, http.Status))
    } catch {
        Tip("TokenTV is not running on this computer")
    }
}

Refusal(text, status) {
    if RegExMatch(text, '"error":\s*"([^"]*)"', &found)
        return found[1]
    return "TokenTV refused (" status ")"
}

Tip(text) {
    ToolTip("TokenTV: " text)
    SetTimer(() => ToolTip(), -2000)
}
