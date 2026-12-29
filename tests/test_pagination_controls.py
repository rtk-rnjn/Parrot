import unittest
from types import SimpleNamespace

import discord

from core.help import HelpView
from core.utils.paginator import PaginationControls
from extensions.rtfm.cheat_sh import CheatView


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

    def test_can_omit_goto_and_quit_controls(self) -> None:
        callbacks = dict.fromkeys(("first", "previous", "next", "last"), noop)
        controls = PaginationControls(
            callbacks=callbacks,
            current_index=0,
            total_pages=1,
            hide_skip_button=True,
            hide_quit_button=True,
        )
        view = discord.ui.View()
        controls.add_to(view)

        self.assertIsNone(controls.skip_button)
        self.assertIsNone(controls.quit_button)
        self.assertEqual(len(view.children), 5)
        self.assertTrue(all(item.row == 0 for item in view.children))

    def test_help_page_controls_hide_goto_and_quit(self) -> None:
        help_view = object.__new__(HelpView)

        async def change_page(_index: int) -> None:
            pass

        controls = help_view.page_controls(0, 2, change_page)

        self.assertIsNone(controls.skip_button)
        self.assertIsNone(controls.quit_button)

    def test_reuses_existing_buttons_without_changing_custom_ids(self) -> None:
        previous = discord.ui.Button(label="Previous", custom_id="legacy-previous")
        view = discord.ui.View()
        view.add_item(previous)
        controls = PaginationControls(
            callbacks=dict.fromkeys(("first", "next", "last", "skip", "quit"), noop),
            current_index=1,
            total_pages=3,
            buttons={"previous": previous},
        )

        controls.add_to(view)

        self.assertEqual(previous.custom_id, "legacy-previous")
        self.assertEqual(sum(item is previous for item in view.children), 1)
        self.assertEqual(previous.label, "1")

    def test_adds_controls_to_view_and_layout_rows(self) -> None:
        view = discord.ui.View()
        self.controls(current_index=0, total_pages=1).add_to(view)
        self.assertEqual([item.row for item in view.children], [0, 0, 0, 0, 0, 1, 1])

        layout = discord.ui.LayoutView()
        self.controls(current_index=0, total_pages=1).add_to(layout)
        self.assertEqual(len(layout.children), 2)
        self.assertTrue(all(isinstance(row, discord.ui.ActionRow) for row in layout.children))

        container = discord.ui.Container()
        self.controls(current_index=0, total_pages=1).add_to(container)
        self.assertEqual(len(container.children), 2)
        self.assertTrue(all(isinstance(row, discord.ui.ActionRow) for row in container.children))

    def test_cheat_view_reuses_delete_as_quit_and_moves_extra_actions(self) -> None:
        request = SimpleNamespace(allow_alt=True, quiet=False)
        view = CheatView(None, 1, request, "one page")

        self.assertEqual(view.delete.label, "Quit Pagination")
        self.assertIs(view.pagination_controls.quit_button, view.delete)
        self.assertEqual(
            (view.first.row, view.last.row, view.pagination_controls.skip_button.row, view.another.row, view.comments.row),
            (0, 0, 1, 2, 2),
        )
