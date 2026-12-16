"""Rock-paper-scissors: a member bets Bobux against the bot."""
import random

import discord

from economy import (
    CURRENCY_NAME, add_balance, debit_balance, format_coins, get_balance,
)

MIN_BET = 10
MAX_BET = 100_000
VIEW_TIMEOUT_SECONDS = 60

CHOICES = ("rock", "paper", "scissors")
CHOICE_EMOJI = {"rock": "✊", "paper": "✋", "scissors": "✌️"}
CHOICE_NAME = {"rock": "Batu", "paper": "Paper", "scissors": "Gunting"}

# rock beats scissors, paper beats rock, scissors beats paper.
BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}


class RpsView(discord.ui.View):
    """One round of rock-paper-scissors. Only the starter can press a button."""

    def __init__(self, author_id: int, guild_id: int, bet: int):
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self.author_id = author_id
        self.guild_id = guild_id
        self.bet = bet
        self.player_choice = None
        self.bot_choice = None
        self.outcome = None  # "win", "lose", or "tie"
        self.message = None

    def _disable(self):
        for item in self.children:
            item.disabled = True

    async def _play(self, interaction: discord.Interaction, player_choice: str):
        if self.outcome is not None:
            return
        self.player_choice = player_choice
        self.bot_choice = random.choice(CHOICES)

        if self.player_choice == self.bot_choice:
            self.outcome = "tie"
        elif BEATS[self.player_choice] == self.bot_choice:
            self.outcome = "win"
        else:
            self.outcome = "lose"

        if self.outcome == "win":
            add_balance(self.guild_id, self.author_id, self.bet * 2, "rps_win", self.author_id)
            result_line = f"Kamu menang! +{format_coins(self.bet)}"
        elif self.outcome == "tie":
            add_balance(self.guild_id, self.author_id, self.bet, "rps_tie", self.author_id)
            result_line = "Seri. Taruhan dikembalikan."
        else:
            result_line = f"Kamu kalah! -{format_coins(self.bet)}"

        balance = get_balance(self.author_id, self.guild_id)
        self._disable()

        text = (
            "✊ 1, 2, 3...\n\n"
            f"Kamu: {CHOICE_EMOJI[self.player_choice]} {CHOICE_NAME[self.player_choice]}\n"
            f"Bot: {CHOICE_EMOJI[self.bot_choice]} {CHOICE_NAME[self.bot_choice]}\n"
            f"{result_line}\n"
            f"Saldo baru: **{format_coins(balance)}**"
        )
        await interaction.response.edit_message(content=text, view=self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "Ronde ini milik member lain. Jalankan `/rps` untuk mulai sendiri.",
            ephemeral=True,
        )
        return False

    async def on_timeout(self):
        self._disable()
        if self.outcome is not None:
            return
        # Tidak ada pilihan: kembalikan taruhan.
        add_balance(self.guild_id, self.author_id, self.bet, "rps_timeout", self.author_id)
        balance = get_balance(self.author_id, self.guild_id)
        text = (
            "✊ 1, 2, 3...\n\n"
            "Waktu habis. Taruhan dikembalikan.\n"
            f"Saldo baru: **{format_coins(balance)}**"
        )
        if self.message is None:
            return
        try:
            await self.message.edit(content=text, view=self)
        except discord.HTTPException as e:
            print(f"Failed to update the timed out rps message: {e}")

    @discord.ui.button(label="🪨 Batu", style=discord.ButtonStyle.danger)
    async def rock(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._play(interaction, "rock")

    @discord.ui.button(label="📄 Paper", style=discord.ButtonStyle.primary)
    async def paper(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._play(interaction, "paper")

    @discord.ui.button(label="✂️ Gunting", style=discord.ButtonStyle.success)
    async def scissors(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._play(interaction, "scissors")


async def send_rps(interaction: discord.Interaction, bet: int):
    if bet < MIN_BET:
        return await interaction.response.send_message(
            f"Taruhan minimum adalah **{format_coins(MIN_BET)}**."
        )
    if bet > MAX_BET:
        return await interaction.response.send_message(
            f"Taruhan maksimum adalah **{format_coins(MAX_BET)}**."
        )

    if not debit_balance(
        interaction.guild.id, interaction.user.id, bet, "rps_bet", interaction.user.id
    ):
        balance = get_balance(interaction.user.id, interaction.guild.id)
        return await interaction.response.send_message(
            f"Kamu tidak punya cukup {CURRENCY_NAME}. Saldo kamu **{format_coins(balance)}**."
        )

    view = RpsView(interaction.user.id, interaction.guild.id, bet)
    await interaction.response.send_message(content="✊ 1, 2, 3...", view=view)
    try:
        view.message = await interaction.original_response()
    except discord.HTTPException as e:
        print(f"Failed to keep the rps message for the timeout: {e}")
