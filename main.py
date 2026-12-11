"""Protocol entry point; paths are explicit for Python's -P safe-path mode."""
from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(_ROOT), str(_ROOT / 'vendor')]

import makefun_bot
from strategy import create_strategy


def main():
    strategy = create_strategy()
    makefun_bot.run(strategy.on_batch, on_hello=strategy.on_hello,
                    on_done=strategy.on_done)


if __name__ == '__main__':
    main()
