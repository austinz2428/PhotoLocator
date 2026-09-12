#!/bin/bash
# Move to the PhotoLocator directory
cd "$(dirname "$0")"

# Run the GUI using the virtual environment
./venv/bin/python gui.py
