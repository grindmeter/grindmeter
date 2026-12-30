"""Point d'entrée de Grindmeter.exe (PyInstaller). Sans argument : icône + fenêtre (`tray`)."""
import multiprocessing
import sys

from mctracker.cli_tracker import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main(sys.argv[1:] or ["tray"]))
