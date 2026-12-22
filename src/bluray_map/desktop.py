"""Open a file in the desktop's default application."""
import os
import subprocess


def open_file(path):
    if os.name == 'nt': os.startfile(str(path))
    else: subprocess.Popen(['xdg-open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
