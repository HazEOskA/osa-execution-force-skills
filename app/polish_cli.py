from __future__ import annotations

import argparse
import sys
from typing import NoReturn


class PolskiParserArgumentow(argparse.ArgumentParser):
    """Parser z polskimi nagłówkami i błędami operatora."""

    def format_usage(self) -> str:
        return super().format_usage().replace("usage:", "użycie:", 1)

    def format_help(self) -> str:
        return (
            super()
            .format_help()
            .replace("usage:", "użycie:", 1)
            .replace("positional arguments:", "argumenty pozycyjne:")
            .replace("options:", "opcje:")
            .replace("show this help message and exit", "pokaż tę pomoc i zakończ")
        )

    def error(self, message: str) -> NoReturn:
        translated = (
            message.replace("the following arguments are required:", "wymagane argumenty:")
            .replace("unrecognized arguments:", "nierozpoznane argumenty:")
            .replace("invalid choice:", "niepoprawny wybór:")
            .replace("expected one argument", "oczekiwano jednego argumentu")
        )
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: błąd: {translated}\n")
