"""python -m ellabella2 [--interpret] [--unchecked] file.msp ...: the native program runs it (71);
python -m ellabella2 --proto [--compile] [--cache=dir] [--erase-check] file.msp ...: the prototype does."""

from .cli import run

run()
