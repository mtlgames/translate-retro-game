"""`import nostdin` first in a script that starts processes: a harness without a console can start a check with a dead
stdin handle, and on Windows every subprocess call that redirects output then dies with "[WinError 6] The handle is
invalid". Gives this process and its children an empty stdin instead; a stdin that works is left alone."""
import os

try:
    os.fstat(0)
except OSError:
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
