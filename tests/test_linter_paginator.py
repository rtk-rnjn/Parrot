import unittest

from colorama import Fore

from extensions.rtfm.linter.utils import _stderr_paginator


class StderrPaginatorTests(unittest.TestCase):
    def test_preserves_ansi_lines_and_page_wrapper(self) -> None:
        paginator = _stderr_paginator("first error\nsecond error\n")

        self.assertEqual(paginator.pages, [f"```ansi\n{Fore.RED}first error\n\n{Fore.RED}second error\n\n```"])
