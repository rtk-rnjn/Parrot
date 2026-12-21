# extensions/games/games/mafia/views.py

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import discord

from core.utils.views import NoticeLayout

from .constants import ABILITY_TEXT, BOT_DISCUSSION_FOCI, PHASE_COLOURS, PHASE_EMOJI, TUTORIAL_CHALLENGES, TUTORIAL_PAGES, TUTORIAL_PALETTE
from .engine import GameState, Phase, PlayerState

if TYPE_CHECKING:
    from core import Bot

    from . import Mafia


def make_button(
    label: str,
    emoji: str,
    style: discord.ButtonStyle,
    callback: Callable[..., Any],
    *,
    disabled: bool = False,
) -> discord.ui.Button:
    button = discord.ui.Button(label=label, emoji=emoji, style=style, disabled=disabled)
    button.callback = callback
    return button


def content_layout(
    title: str,
    body: str,
    colour: int,
    *,
    footer: str | None = None,
    thumbnail_url: str | None = None,
    rows: tuple[discord.ui.ActionRow, ...] = (),
    timeout: float | None = None,
) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=timeout)
    container = discord.ui.Container(accent_colour=discord.Colour(colour))
    text = discord.ui.TextDisplay(f"## {title}\n{body}")
    if thumbnail_url:
        container.add_item(discord.ui.Section(text, accessory=discord.ui.Thumbnail(thumbnail_url, description=title)))
    else:
        container.add_item(text)
    for row in rows:
        container.add_item(row)
    if footer:
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(f"-# {footer}"))
    view.add_item(container)
    return view


class MafiaStatusView(discord.ui.LayoutView):
    def __init__(self, cog: Mafia, game: GameState) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.game_id = game.game_id
        title, body, colour = cog.status_content(game)
        self.container = discord.ui.Container(accent_colour=discord.Colour(colour))
        self.container.add_item(discord.ui.TextDisplay(f"## {title}\n{body}"))
        if game.phase == Phase.LOBBY:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Join", "\N{HEAVY PLUS SIGN}", discord.ButtonStyle.success, self.join),
                    make_button("Leave", "\N{CROSS MARK}", discord.ButtonStyle.secondary, self.leave),
                    make_button("Add Bot", "\N{ROBOT FACE}", discord.ButtonStyle.secondary, self.add_bot),
                    make_button("Remove Bot", "\N{HEAVY MINUS SIGN}", discord.ButtonStyle.secondary, self.remove_bot),
                )
            )
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Start", "\N{BLACK RIGHT-POINTING TRIANGLE}\N{VARIATION SELECTOR-16}", discord.ButtonStyle.primary, self.start),
                    make_button("Cancel", "\N{WASTEBASKET}", discord.ButtonStyle.danger, self.cancel),
                    make_button("Tutorial", "\N{BOOKS}", discord.ButtonStyle.secondary, self.tutorial),
                )
            )
        elif game.phase == Phase.NIGHT:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Night Action", "\N{CRESCENT MOON}", discord.ButtonStyle.primary, self.night_action),
                    make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role),
                )
            )
        elif game.phase == Phase.DAY:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Skip Discussion", "\N{BLACK RIGHT-POINTING DOUBLE TRIANGLE}", discord.ButtonStyle.primary, self.skip_discussion),
                    make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role),
                )
            )
            if sum(not player.is_bot for player in game.alive_players) == 1:
                self.container.add_item(discord.ui.ActionRow(DiscussionFocusSelect(self.cog, game)))
        elif game.phase == Phase.ACCUSATION:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button(
                        "Accuse",
                        "\N{WHITE RIGHT POINTING BACKHAND INDEX}",
                        discord.ButtonStyle.primary,
                        self.accuse,
                        disabled=game.accused_id is not None,
                    ),
                    make_button(
                        "Second Accusation",
                        "\N{RAISED HAND}",
                        discord.ButtonStyle.danger,
                        self.second_accusation,
                        disabled=game.accused_id is None,
                    ),
                    make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role),
                )
            )
        elif game.phase == Phase.DEFENSE:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Proceed to Vote", "\N{BLACK RIGHT-POINTING DOUBLE TRIANGLE}", discord.ButtonStyle.primary, self.skip_defense),
                    make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role),
                )
            )
        elif game.phase == Phase.VOTING:
            self.container.add_item(
                discord.ui.ActionRow(
                    make_button("Vote Guilty", "\N{THUMBS UP SIGN}", discord.ButtonStyle.danger, self.vote_guilty),
                    make_button("Vote Not Guilty", "\N{THUMBS DOWN SIGN}", discord.ButtonStyle.success, self.vote_not_guilty),
                    make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role),
                )
            )
        else:
            self.container.add_item(
                discord.ui.ActionRow(make_button("My Role", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.role))
            )
        if game.phase != Phase.LOBBY:
            self.container.add_item(
                discord.ui.ActionRow(make_button("Game Log", "\N{SCROLL}", discord.ButtonStyle.secondary, self.show_log)),
            )
        self.container.add_item(discord.ui.Separator())
        self.container.add_item(
            discord.ui.TextDisplay("-# `mafia guide` \N{MIDDLE DOT} `mafia tutorial` \N{MIDDLE DOT} `mafia roles` \N{MIDDLE DOT} `mafia ai`")
        )
        self.add_item(self.container)

    async def _game(self, interaction: discord.Interaction[Bot]) -> GameState | None:
        game = self.cog.games.get(self.game_id)
        if game is None:
            await self.cog.send_notice(interaction, "This game has ended.")
        return game

    async def join(self, interaction: discord.Interaction[Bot]) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        try:
            async with game.lock:
                self.cog.join(game, interaction.user)
        except ValueError as error:
            await self.cog.send_notice(interaction, str(error))
            return
        await self.cog.send_notice(interaction, "You joined the Mafia lobby.")
        await self.cog.update_game_message(game)

    async def leave(self, interaction: discord.Interaction[Bot]) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        async with game.lock:
            if game.phase != Phase.LOBBY:
                await self.cog.send_notice(interaction, "You can only leave before the game starts.")
                return
            if interaction.user.id == game.host_id:
                await self.cog.send_notice(interaction, "The host cannot leave; use Cancel instead.")
                return
            game.players.pop(interaction.user.id, None)
        await self.cog.send_notice(interaction, "You left the Mafia lobby.")
        await self.cog.update_game_message(game)

    async def add_bot(self, interaction: discord.Interaction[Bot]) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        if interaction.user.id != game.host_id:
            await self.cog.send_notice(interaction, "Only the host can add bots.")
            return
        try:
            async with game.lock:
                if game.phase != Phase.LOBBY:
                    msg = "Bots can only be added before the game starts."
                    raise ValueError(msg)
                self.cog.add_bot(game)
        except ValueError as error:
            await self.cog.send_notice(interaction, str(error))
            return
        await self.cog.send_notice(interaction, "A bot joined the lobby.")
        await self.cog.update_game_message(game)

    async def remove_bot(self, interaction: discord.Interaction[Bot]) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        if interaction.user.id != game.host_id:
            await self.cog.send_notice(interaction, "Only the host can remove bots.")
            return
        async with game.lock:
            if game.phase != Phase.LOBBY:
                await self.cog.send_notice(interaction, "Bots can only be removed before the game starts.")
                return
            bot_player = next((player for player in reversed(tuple(game.players.values())) if player.is_bot), None)
            if bot_player is None:
                await self.cog.send_notice(interaction, "There are no bot players to remove.")
                return
            game.players.pop(bot_player.user_id)
        await self.cog.send_notice(interaction, f"\N{ROBOT FACE} {bot_player.name} left the lobby.")
        await self.cog.update_game_message(game)

    async def start(self, interaction: discord.Interaction[Bot]) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        try:
            await self.cog.start_game(game, interaction.user.id)
        except ValueError as error:
            await self.cog.send_notice(interaction, str(error))
            return
        await self.cog.send_notice(interaction, "The game is starting. Press **My Role** on the game panel to see your role.")
        await self.cog.announce_role_assignment(game)
        await self.cog.update_game_message(game)

    async def cancel(self, interaction: discord.Interaction[Bot]) -> None:
        game = await self._game(interaction)
        if game is None:
            return
        if interaction.user.id != game.host_id:
            await self.cog.send_notice(interaction, "Only the host can cancel this game.")
            return
        async with game.lock:
            self.cog.finish_locked(game, "Cancelled", set())
        await self.cog.send_notice(interaction, "The game was cancelled.")
        await self.cog.present_finished(game)

    async def night_action(self, interaction: discord.Interaction[Bot]) -> None:
        await self.cog.open_night_action(interaction, self.game_id, interaction.user.id)

    async def skip_discussion(self, interaction: discord.Interaction[Bot]) -> None:
        await self.cog.submit_skip_discussion(interaction, self.game_id)

    async def accuse(self, interaction: discord.Interaction[Bot]) -> None:
        await self.cog.open_accuse_panel(interaction, self.game_id)

    async def second_accusation(self, interaction: discord.Interaction[Bot]) -> None:
        await self.cog.process_second_accusation(interaction, self.game_id)

    async def skip_defense(self, interaction: discord.Interaction[Bot]) -> None:
        await self.cog.submit_skip_defense(interaction, self.game_id)

    async def vote_guilty(self, interaction: discord.Interaction[Bot]) -> None:
        await self.cog.record_trial_vote(interaction, self.game_id, guilty=True)

    async def vote_not_guilty(self, interaction: discord.Interaction[Bot]) -> None:
        await self.cog.record_trial_vote(interaction, self.game_id, guilty=False)

    async def role(self, interaction: discord.Interaction[Bot]) -> None:
        await self.cog.send_role_panel(interaction, self.game_id)

    async def tutorial(self, interaction: discord.Interaction[Bot]) -> None:
        view = TutorialView(self.cog, (self.game_id, interaction.user.id), interaction.user.id)
        self.cog.track_view(self.game_id, view)
        await interaction.response.send_message(view=view, ephemeral=True)

    async def show_log(self, interaction: discord.Interaction[Bot]) -> None:
        await self.cog.send_log(interaction, self.game_id)


class DiscussionFocusSelect(discord.ui.Select):
    def __init__(self, cog: Mafia, game: GameState) -> None:
        options = [
            discord.SelectOption(label=label, value=value, description=f"Ask the bots to discuss {description}.")
            for value, label, description in BOT_DISCUSSION_FOCI
        ]
        super().__init__(placeholder="Choose what the bots should discuss", min_values=1, max_values=1, options=options)
        self.cog = cog
        self.game_id = game.game_id

    async def callback(self, interaction: discord.Interaction[Bot]) -> None:
        game = self.cog.games.get(self.game_id)
        if game is None or game.phase != Phase.DAY:
            await self.cog.send_notice(interaction, "The discussion has ended.")
            return
        humans = [player for player in game.alive_players if not player.is_bot]
        if len(humans) != 1 or humans[0].user_id != interaction.user.id:
            await self.cog.send_notice(interaction, "Only the solo human player can choose the discussion focus.")
            return
        focus = self.values[0]
        async with game.lock:
            if game.phase != Phase.DAY:
                await self.cog.send_notice(interaction, "The discussion has ended.")
                return
            game.discussion_focus = focus
            game.discussion_event.set()
        label = next(label for value, label, _ in BOT_DISCUSSION_FOCI if value == focus)
        await interaction.response.defer()
        await self.cog.announce(game, f"Discussion focus set to: **{label.lower()}**.")
        await self.cog.update_game_message(game)


class NightActionView(discord.ui.LayoutView):
    def __init__(self, cog: Mafia, game_id: str, user_id: int, ability: str, targets: list[PlayerState]) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        self.game_id = game_id
        self.user_id = user_id
        container = discord.ui.Container(accent_colour=discord.Colour(PHASE_COLOURS[Phase.NIGHT.value]))
        container.add_item(discord.ui.TextDisplay(f"## {PHASE_EMOJI[Phase.NIGHT.value]} Night Action\n{ABILITY_TEXT[ability][1]}"))
        container.add_item(discord.ui.ActionRow(NightTargetSelect(cog, game_id, user_id, ability, targets)))
        container.add_item(discord.ui.TextDisplay("-# Your choice is private and can only be submitted once."))
        self.add_item(container)


class NightTargetSelect(discord.ui.Select):
    def __init__(self, cog: Mafia, game_id: str, user_id: int, ability: str, targets: list[PlayerState]) -> None:
        options = [discord.SelectOption(label=player.name[:100], value=str(player.user_id)) for player in targets]
        is_cupid = ability == "cupid_link"
        required = 2 if is_cupid else 1
        placeholder = "Choose 2 living players to bind as Lovers" if is_cupid else "Choose a living player"
        super().__init__(placeholder=placeholder, min_values=required, max_values=required, options=options)
        self.cog = cog
        self.game_id = game_id
        self.user_id = user_id

    async def callback(self, interaction: discord.Interaction[Bot]) -> None:
        if interaction.user.id != self.user_id:
            await self.cog.send_notice(interaction, "This private action panel belongs to another player.")
            return
        primary = int(self.values[0])
        secondary = int(self.values[1]) if len(self.values) > 1 else None
        await self.cog.process_night_action(interaction, self.game_id, primary, secondary_target_id=secondary)


class AccuseView(discord.ui.LayoutView):
    def __init__(self, cog: Mafia, game_id: str, user_id: int, targets: list[PlayerState]) -> None:
        super().__init__(timeout=120)
        self.cog = cog
        container = discord.ui.Container(accent_colour=discord.Colour(PHASE_COLOURS[Phase.ACCUSATION.value]))
        container.add_item(
            discord.ui.TextDisplay(
                f"## {PHASE_EMOJI[Phase.ACCUSATION.value]} Accuse a Player\n"
                "Choose a living player to put on trial. Another player must second your accusation."
            )
        )
        container.add_item(discord.ui.ActionRow(AccuseSelect(cog, game_id, user_id, targets)))
        container.add_item(discord.ui.TextDisplay("-# Players under protection today cannot be accused."))
        self.add_item(container)


class AccuseSelect(discord.ui.Select):
    def __init__(self, cog: Mafia, game_id: str, user_id: int, targets: list[PlayerState]) -> None:
        options = [discord.SelectOption(label=player.name[:100], value=str(player.user_id)) for player in targets]
        super().__init__(placeholder="Select a suspect to accuse", min_values=1, max_values=1, options=options)
        self.cog = cog
        self.game_id = game_id
        self.user_id = user_id

    async def callback(self, interaction: discord.Interaction[Bot]) -> None:
        if interaction.user.id != self.user_id:
            await self.cog.send_notice(interaction, "This accusation panel belongs to another player.")
            return
        await self.cog.process_accusation(interaction, self.game_id, int(self.values[0]))


class TutorialView(discord.ui.LayoutView):
    def __init__(self, cog: Mafia, key: tuple[str, int], user_id: int) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.key = key
        self.user_id = user_id
        self.solved: set[int] = set()
        self.first_try: dict[int, bool] = {}
        self.wrong: dict[int, set[int]] = {}
        progress = cog.tutorial_progress.get(key, {0})
        self.index = min(max(progress, default=0), len(TUTORIAL_PAGES) - 1)
        self._record_page()
        self._render()

    def _record_page(self) -> None:
        self.cog.tutorial_progress.setdefault(self.key, set()).add(self.index)

    def _render(self) -> None:
        title, text = TUTORIAL_PAGES[self.index]
        self.clear_items()
        container = discord.ui.Container(accent_colour=discord.Colour(TUTORIAL_PALETTE[self.index]))
        container.add_item(discord.ui.TextDisplay(f"## {title}\n{text}"))
        self._add_challenge(container)
        container.add_item(discord.ui.Separator())
        container.add_item(
            discord.ui.TextDisplay(
                f"-# Chapter {self.index + 1}/{len(TUTORIAL_PAGES)} \N{MIDDLE DOT} Quick checks solved: {len(self.solved)}/{self._challenge_count()}"
            )
        )
        container.add_item(
            discord.ui.ActionRow(
                make_button("Previous", "\N{LEFTWARDS BLACK ARROW}", discord.ButtonStyle.secondary, self.previous, disabled=self.index == 0),
                make_button(
                    "Next", "\N{BLACK RIGHTWARDS ARROW}", discord.ButtonStyle.primary, self.next, disabled=self.index == len(TUTORIAL_PAGES) - 1
                ),
                make_button("Skip", "\N{BLACK RIGHT-POINTING DOUBLE TRIANGLE}", discord.ButtonStyle.secondary, self.skip),
                make_button("Finish", "\N{WHITE HEAVY CHECK MARK}", discord.ButtonStyle.success, self.finish),
            )
        )
        container.add_item(
            discord.ui.ActionRow(
                make_button("View Roles", "\N{FLOWER PLAYING CARDS}", discord.ButtonStyle.secondary, self.roles),
                make_button("View Commands", "\N{INFORMATION SOURCE}\N{VARIATION SELECTOR-16}", discord.ButtonStyle.secondary, self.commands),
            )
        )
        self.add_item(container)

    @staticmethod
    def _challenge_count() -> int:
        return sum(challenge is not None for challenge in TUTORIAL_CHALLENGES)

    def _add_challenge(self, container: discord.ui.Container) -> None:
        challenge = TUTORIAL_CHALLENGES[self.index]
        if challenge is None:
            return
        question, options, correct, explanation = challenge
        solved = self.index in self.solved
        wrong = self.wrong.get(self.index, set())
        lines = [f"\N{BLACK QUESTION MARK ORNAMENT} **Quick check:** {question}"]
        if solved:
            lines.append(f"\N{WHITE HEAVY CHECK MARK} **Correct!** {explanation}")
        elif wrong:
            lines.append("\N{CROSS MARK} Not quite \N{EM DASH} pick another answer.")
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay("\n".join(lines)))
        buttons: list[discord.ui.Button] = []
        for option_index, label in enumerate(options):
            if solved:
                style = discord.ButtonStyle.success if option_index == correct else discord.ButtonStyle.secondary
            elif option_index in wrong:
                style = discord.ButtonStyle.danger
            else:
                style = discord.ButtonStyle.primary
            keycap = f"{option_index + 1}\N{VARIATION SELECTOR-16}\N{COMBINING ENCLOSING KEYCAP}"
            buttons.append(
                make_button(
                    label,
                    keycap,
                    style,
                    lambda interaction, chosen=option_index: self.answer(interaction, chosen),
                    disabled=solved or option_index in wrong,
                )
            )
        container.add_item(discord.ui.ActionRow(*buttons))

    async def answer(self, interaction: discord.Interaction[Bot], chosen: int) -> None:
        challenge = TUTORIAL_CHALLENGES[self.index]
        if challenge is None or self.index in self.solved:
            await interaction.response.defer()
            return
        if chosen == challenge[2]:
            self.first_try.setdefault(self.index, not self.wrong.get(self.index))
            self.solved.add(self.index)
        else:
            self.first_try.setdefault(self.index, False)
            self.wrong.setdefault(self.index, set()).add(chosen)
        await self._show(interaction)

    async def interaction_check(self, interaction: discord.Interaction[Bot]) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await self.cog.send_notice(interaction, "This tutorial panel belongs to another player.")
        return False

    async def _show(self, interaction: discord.Interaction[Bot]) -> None:
        self._record_page()
        self._render()
        await interaction.response.edit_message(view=self)

    async def previous(self, interaction: discord.Interaction[Bot]) -> None:
        self.index = max(0, self.index - 1)
        await self._show(interaction)

    async def next(self, interaction: discord.Interaction[Bot]) -> None:
        self.index = min(len(TUTORIAL_PAGES) - 1, self.index + 1)
        await self._show(interaction)

    async def skip(self, interaction: discord.Interaction[Bot]) -> None:
        self.cog.completed_tutorials.add(self.key)
        await interaction.response.edit_message(view=NoticeLayout.warning("Tutorial skipped.", title="Mafia Tutorial"))
        self.stop()

    async def finish(self, interaction: discord.Interaction[Bot]) -> None:
        self.cog.completed_tutorials.add(self.key)
        total = self._challenge_count()
        score = sum(self.first_try.values())
        message = f"Tutorial complete. First-try score on the quick checks: **{score}/{total}**."
        if len(self.solved) < total:
            message += " Re-open `mafia tutorial` to try the quick checks you skipped."
        await interaction.response.edit_message(view=NoticeLayout.success(message, title="Mafia Tutorial"))
        self.stop()

    async def roles(self, interaction: discord.Interaction[Bot]) -> None:
        view = self.cog.roles_view(interaction.user, hide_quit_button=True)
        await interaction.response.send_message(view=view, ephemeral=True)

    async def commands(self, interaction: discord.Interaction[Bot]) -> None:
        command_list = (
            "`mafia create`, `solo`, `join`, `leave`, `start`, `cancel`, `status`, `role`, `guide`, `tutorial`, `rules`, `roles`, `ai`, `ai ping`."
        )
        await interaction.response.send_message(view=content_layout("\N{INFORMATION SOURCE} Mafia Commands", command_list, 0x3498DB), ephemeral=True)
