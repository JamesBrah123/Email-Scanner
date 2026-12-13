# Double-click to check your mail right now (on Windows this runs without a console window).
import os
import runpy
import sys

script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mail_popup.py")
sys.argv = [script]
runpy.run_path(script, run_name="__main__")
