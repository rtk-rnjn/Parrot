# extensions/fun/pour_puzzle/view.py

from __future__ import annotations

import asyncio
from collections import namedtuple
from io import BytesIO
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

__lazy_modules__ = {"PIL"}

from PIL import Image, ImageDraw, ImageFont

from core.utils import BaseView

from .levels import levels

if TYPE_CHECKING:
    from core import Bot

Liquid = namedtuple("Liquid", "color")
MAX_BOTTLE_LIQUIDS = 4


class Bottle:
    def __init__(self, num: int, liquids: list[Liquid]) -> None:
        self.num = num
        self.liquids = liquids

    async def pour(self, onto: Bottle) -> None:
        top = self.liquids[-1]
        for liquid in reversed(self.liquids):
            if liquid.color == top.color and not onto.is_full():
                onto.liquids.append(top)
                self.liquids.pop()
            else:
                break

    def is_full(self):
        return len(self.liquids) == MAX_BOTTLE_LIQUIDS

    def is_empty(self) -> bool:
        return not self.liquids

    def is_completed(self):
        return self.is_full() and len({liq.color for liq in self.liquids}) == 1

    def __repr__(self) -> str:
        return f"Bottle(num={self.num}, Liquids[{', '.join(liq.color for liq in self.liquids)}])"


class BottleButton(discord.ui.Button["PourView"]):
    def __init__(self, bottle: Bottle, **kwargs) -> None:
        super().__init__(**kwargs)
        self.bottle = bottle

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view

        if self.view.state == 0:
            await self._select_bottle(interaction)
        elif self.view.state == 1 and self.view.selected is not None:
            await self._pour_selected(interaction)

    async def _select_bottle(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        self.disabled = True
        self.style = discord.ButtonStyle.primary
        self.view.selected = self
        for btn in self.view.children:
            if isinstance(btn, discord.ui.Button) and btn.custom_id == "cancel_btn":
                btn.disabled = False
            elif isinstance(btn, BottleButton) and btn != self:
                try:
                    btn.disabled = btn.bottle.is_full() or self.bottle.liquids[-1].color != btn.bottle.liquids[-1].color
                except IndexError:
                    btn.disabled = False
        self.view.state = 1
        await interaction.response.edit_message(view=self.view)

    async def _pour_selected(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        assert self.view.selected is not None
        await self.view.selected.bottle.pour(self.bottle)
        for btn in self.view.children:
            if isinstance(btn, discord.ui.Button) and btn.custom_id == "cancel_btn":
                btn.disabled = True
            elif isinstance(btn, BottleButton):
                btn.disabled = btn.bottle.is_empty()
                if btn == self.view.selected:
                    btn.style = discord.ButtonStyle.secondary
                if btn.bottle.is_completed():
                    btn.style = discord.ButtonStyle.success
                    btn.disabled = True

        self.view.state = 0
        assert self.view.message is not None
        embed = self.view.message.embeds[0]
        img_buffer = await asyncio.to_thread(self.view.draw_image)
        img_file = discord.File(img_buffer, "pour_game.png")
        embed.set_image(url="attachment://pour_game.png")
        self._finish_level(embed)
        await interaction.response.edit_message(embed=embed, attachments=[img_file], view=self.view)

    def _finish_level(self, embed: discord.Embed) -> None:
        assert self.view is not None
        if not self.view.win_check():
            return
        embed.description = f"Level : {self.view.level}\nYou've completed this level!"
        for btn in self.view.children:
            if isinstance(btn, discord.ui.Button) and btn.custom_id != "exit_btn":
                btn.disabled = True
        self.view.level += 1
        if self.view.level <= len(levels):
            next_button = discord.ui.Button(
                label=f"Level {self.view.level} >",
                style=discord.ButtonStyle.success,
                row=0,
                custom_id="next_lvl_btn",
            )
            next_button.callback = self.view.next_button_callback
            self.view.add_item(next_button)


class PourView(BaseView):
    font = ImageFont.truetype("assets/GothamMedium.ttf", 30)

    def __init__(self, ctx: commands.Context[Bot], level: int) -> None:
        super().__init__(author=ctx.author)
        self.ctx = ctx
        self.level = level
        self.state = 0
        self.selected: BottleButton | None = None
        self.message: discord.Message | None = None
        self.next_btn = None

        for i, bottle_data in enumerate(levels[self.level], start=1):
            bottle = Bottle(i, [Liquid(color) for color in bottle_data])
            self.add_item(
                BottleButton(
                    bottle,
                    label=i,
                    style=discord.ButtonStyle.secondary,
                    row=1 + (i - 1) // 5,
                    disabled=bool(bottle.is_empty()),
                )
            )

    def draw_image(self):
        total_bottles = len(levels[self.level])
        img = Image.new("RGBA", (50 + 50 * total_bottles, 200), (255, 242, 161))
        draw = ImageDraw.Draw(img)

        for btn in self.children:
            if isinstance(btn, BottleButton):
                for i, liquid in enumerate(btn.bottle.liquids):
                    draw.rectangle(
                        (
                            btn.bottle.num * 50 - 20,
                            130 - i * 20,
                            16 + btn.bottle.num * 50,
                            150 - i * 20,
                        ),
                        liquid.color,
                    )
                draw.rectangle(
                    (
                        btn.bottle.num * 50 - 20,
                        50,
                        16 + btn.bottle.num * 50,
                        150,
                    ),
                    None,
                    "black",
                    3,
                )
                draw.text(
                    (btn.bottle.num * 50, 160),
                    str(btn.bottle.num),
                    "black",
                    self.font,
                    "mt",
                )
        draw.rectangle((0, 50, 1000, 55), (255, 242, 161))

        buf = BytesIO()
        img.save(buf, "PNG")
        buf.seek(0)

        return buf

    def win_check(self):
        checks = [(btn.bottle.is_completed() or btn.bottle.is_empty()) for btn in self.children if isinstance(btn, BottleButton)]
        return all(checks)

    @discord.ui.button(
        label="Exit",
        style=discord.ButtonStyle.danger,
        custom_id="exit_btn",
        row=0,
    )
    async def exit_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        for btn in self.children:
            if isinstance(btn, discord.ui.Button):
                btn.disabled = True

        button.label = "Exited"
        await interaction.response.edit_message(view=self)

        self.stop()

    @discord.ui.button(
        label="Reset",
        style=discord.ButtonStyle.danger,
        custom_id="reset_btn",
        row=0,
    )
    async def reset_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.state = 0
        self.selected = None

        for btn in self.children:
            if isinstance(btn, discord.ui.Button) and btn.custom_id == "cancel_btn":
                btn.disabled = True
                continue
            if isinstance(btn, BottleButton):
                self.remove_item(btn)

        for btn in self.children[:]:
            if isinstance(btn, BottleButton):
                self.remove_item(btn)

        for i, bottle_data in enumerate(levels[self.level], start=1):
            bottle = Bottle(i, [Liquid(color) for color in bottle_data])
            self.add_item(
                BottleButton(
                    bottle,
                    label=i,
                    style=discord.ButtonStyle.secondary,
                    row=1 + (i - 1) // 5,
                    disabled=bool(bottle.is_empty()),
                )
            )

        assert self.message is not None

        embed = self.message.embeds[0]
        img_buf = await asyncio.to_thread(self.draw_image)

        img_file = discord.File(img_buf, "pour_game.png")
        embed.set_image(url="attachment://pour_game.png")

        await interaction.response.edit_message(embed=embed, attachments=[img_file], view=self)

    @discord.ui.button(
        label="Cancel",
        style=discord.ButtonStyle.primary,
        custom_id="cancel_btn",
        disabled=True,
        row=0,
    )
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.state != 1:
            return
        for btn in self.children:
            if isinstance(btn, BottleButton):
                btn.disabled = bool(btn.bottle.is_empty())
                if btn == self.selected:
                    btn.style = discord.ButtonStyle.secondary
                if btn.bottle.is_completed():
                    btn.disabled = True

        button.disabled = True
        self.selected = None
        self.state = 0
        await interaction.response.edit_message(view=self)

    async def next_button_callback(self, interaction: discord.Interaction) -> None:
        self.state = 0
        self.selected = None

        for btn in self.children[:]:
            if isinstance(btn, discord.ui.Button):
                if isinstance(btn, BottleButton) or btn.custom_id == "next_lvl_btn":
                    self.remove_item(btn)
                elif btn.custom_id == "cancel_btn":
                    btn.disabled = True
                    continue
                elif btn.custom_id in ["reset_btn", "exit_btn"]:
                    btn.disabled = False
                    continue

        for i, bottle_data in enumerate(levels[self.level], start=1):
            bottle = Bottle(i, [Liquid(color) for color in bottle_data])
            self.add_item(
                BottleButton(
                    bottle,
                    label=i,
                    style=discord.ButtonStyle.secondary,
                    row=1 + (i - 1) // 5,
                    disabled=bool(bottle.is_empty()),
                )
            )

        assert self.message is not None

        embed = self.message.embeds[0]
        embed.description = f"Level : {self.level}"
        img_buf = await asyncio.to_thread(self.draw_image)
        img_file = discord.File(img_buf, "pour_game.png")

        embed.set_image(url="attachment://pour_game.png")
        await interaction.response.edit_message(embed=embed, attachments=[img_file], view=self)
