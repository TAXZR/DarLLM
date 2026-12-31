"""Everything that opens files from elsewhere, in a program of its own.

``client.ask`` is what the rest of Core uses. It never imports the libraries that
open the files; only ``worker.py`` does, inside the box that ``box.py`` builds.
"""
