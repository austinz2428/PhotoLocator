#!/bin/bash
# Move to the PhotoLocator directory
cd "$(dirname "$0")"

# Use the virtual environment if there is one
if [ -x venv/bin/python ]; then
    PYTHON=venv/bin/python
else
    PYTHON=python3
fi

if ! "$PYTHON" gui.py; then
    echo
    echo "Photo Locator could not start."
    echo "Make sure dependencies are installed (run: pip install -r requirements.txt)"
    read -r -p "Press Enter to close."
fi
