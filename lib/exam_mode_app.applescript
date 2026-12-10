-- Exam Mode.app: one click shows whether exam mode is on, one button flips it, then the app quits.
-- Built into ~/Applications by `marvin-exam install-app` (lib/exam_mode.py). Ticket 1620.
-- It does not stay running, so a proctored test sees nothing extra.

set examCmd to quoted form of (POSIX path of (path to home folder) & ".agents/bin/marvin-exam")

try
	set statusText to do shell script examCmd & " status"
on error errText
	display dialog "Exam Mode can't find MARVIN on this Mac." & return & return & errText buttons {"OK"} default button "OK" with title "Exam Mode" with icon stop
	return
end try

if statusText contains "is ON" then
	set question to "Exam Mode is ON." & return & return & "Turning it off reconnects Tailscale and starts MARVIN again, exactly as it was."
	set actionButton to "Turn OFF"
	set actionArg to "off"
else
	set question to "Exam Mode is OFF." & return & return & "Turning it on disconnects Tailscale on this Mac and pauses MARVIN until you turn it off again."
	set actionButton to "Turn ON"
	set actionArg to "on"
end if

try
	display dialog question buttons {"Cancel", actionButton} default button actionButton cancel button "Cancel" with title "Exam Mode" with icon note
on error number -128
	return
end try

try
	set resultText to do shell script examCmd & " " & actionArg
on error errText
	display dialog "Something went wrong:" & return & return & errText buttons {"OK"} default button "OK" with title "Exam Mode" with icon stop
	return
end try

if actionArg is "on" then
	display dialog "Exam Mode is ON." & return & return & "Now: quit WezTerm, turn on Do Not Disturb, and close anything else you don't need." & return & return & "Afterwards, open Exam Mode again to turn it off." buttons {"OK"} default button "OK" with title "Exam Mode" with icon note
else
	display dialog resultText buttons {"OK"} default button "OK" with title "Exam Mode" with icon note
end if
