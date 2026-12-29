import unittest

import discord

from core.utils.paginator import PaginationControls


async def noop(_interaction: discord.Interaction) -> None:
    pass


class PaginationControlsTests(unittest.TestCase):
    def controls(self, *, current_index: int, total_pages: int) -> PaginationControls:
        callbacks = dict.fromkeys(("first", "previous", "next", "last", "skip", "quit"), noop)
        return PaginationControls(callbacks=callbacks, current_index=current_index, total_pages=total_pages)

    def test_updates_labels_and_boundaries_from_page_count(self) -> None:
        controls = self.controls(current_index=1, total_pages=3)

        self.assertEqual(controls.previous_button.label, "1")
        self.assertEqual(controls.current_button.label, "2 / 3")
        self.assertEqual(controls.next_button.label, "3")
        self.assertFalse(controls.previous_button.disabled)
        self.assertFalse(controls.next_button.disabled)

        controls.update(1, 2)

        self.assertEqual(controls.current_button.label, "2 / 2")
        self.assertEqual(controls.next_button.label, "…")
        self.assertTrue(controls.next_button.disabled)
        self.assertTrue(controls.last_button.disabled)

    def test_adds_controls_to_view_and_layout_rows(self) -> None:
        view = discord.ui.View()
        self.controls(current_index=0, total_pages=1).add_to(view)
        self.assertEqual([item.row for item in view.children], [0, 0, 0, 0, 0, 1, 1])

        layout = discord.ui.LayoutView()
        self.controls(current_index=0, total_pages=1).add_to(layout)
        self.assertEqual(len(layout.children), 2)
        self.assertTrue(all(isinstance(row, discord.ui.ActionRow) for row in layout.children))
