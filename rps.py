"""Rock-paper-scissors: a member bets Bobux against the bot."""
import asyncio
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
CHOICE_NAME = {"rock": "Rock", "paper": "Paper", "scissors": "Scissors"}

# rock beats scissors, paper beats rock, scissors beats paper.
BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}

# Reason text for each winning pair (winner, loser).
REASONS = {
    ("paper", "rock"): "paper covers rock",
    ("rock", "scissors"): "rock destroy scissors",
    ("scissors", "paper"): "scissors cut paper",
}


class RpsView(discord.ui.View):
    """One round of rock-paper-scissors. Only the starter can press a button."""

    def __init__(self, author_id: int, guild_id: int, bet: int):
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self.author_id = author_id
        self.guild_id = guild_id
        self.bet = bet
        self.author_name = None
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
        elif self.outcome == "tie":
            add_balance(self.guild_id, self.author_id, self.bet, "rps_tie", self.author_id)
        # A loss pays nothing: the bet was already debited.

        self._disable()
        try:
            await interaction.response.edit_message(view=self)
        except discord.HTTPException as e:
            print(f"Failed to disable rps buttons: {e}")

        user_name = self.author_name or f"<@{self.author_id}>"
        plays_text = (
            f"✊ {user_name} plays {CHOICE_EMOJI[self.player_choice]} {CHOICE_NAME[self.player_choice]}, "
            f"RaDS plays {CHOICE_EMOJI[self.bot_choice]} {CHOICE_NAME[self.bot_choice]}."
        )

        new_message = None
        try:
            new_message = await interaction.followup.send(plays_text)
        except discord.HTTPException as e:
            print(f"Failed to send the rps plays message: {e}")

        # Let the plays show briefly before the result is revealed.
        await asyncio.sleep(1.5)

        if self.outcome == "win":
            reason = REASONS[(self.player_choice, self.bot_choice)]
            result_text = f"{reason}, {user_name} won {self.bet:,} 🅱️."
        elif self.outcome == "lose":
            reason = REASONS[(self.bot_choice, self.player_choice)]
            result_text = f"{reason}, {user_name} lose {self.bet:,} 🅱️."
        else:
            result_text = f"✊ {user_name}, it's a draw. You get back your bet"

        if new_message is not None:
            try:
                await new_message.edit(content=result_text)
            except discord.HTTPException as e:
                print(f"Failed to update the rps result message: {e}")

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This round belongs to another member. Run `/rps` to start your own.",
            ephemeral=True,
        )
        return False

    async def on_timeout(self):
        self._disable()
        if self.outcome is not None:
            return
        # No choice made: refund the bet.
        add_balance(self.guild_id, self.author_id, self.bet, "rps_timeout", self.author_id)
        text = "✊ Time is up. Your bet is refunded."
        if self.message is None:
            return
        try:
            await self.message.edit(content=text, view=self)
        except discord.HTTPException as e:
            print(f"Failed to update the timed out rps message: {e}")

    @discord.ui.button(label="🪨 Rock", style=discord.ButtonStyle.danger)
    async def rock(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._play(interaction, "rock")

    @discord.ui.button(label="📄 Paper", style=discord.ButtonStyle.primary)
    async def paper(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._play(interaction, "paper")

    @discord.ui.button(label="✂️ Scissors", style=discord.ButtonStyle.success)
    async def scissors(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._play(interaction, "scissors")


async def send_rps(interaction: discord.Interaction, bet: int):
    if bet < MIN_BET:
        return await interaction.response.send_message(
            f"The minimum bet is **{format_coins(MIN_BET)}**."
        )
    if bet > MAX_BET:
        return await interaction.response.send_message(
            f"The maximum bet is **{format_coins(MAX_BET)}**."
        )

    if not debit_balance(
        interaction.guild.id, interaction.user.id, bet, "rps_bet", interaction.user.id
    ):
        balance = get_balance(interaction.user.id, interaction.guild.id)
        return await interaction.response.send_message(
            f"You don't have enough {CURRENCY_NAME}. Your balance is **{format_coins(balance)}**."
        )

    view = RpsView(interaction.user.id, interaction.guild.id, bet)
    view.author_name = interaction.user.display_name
    await interaction.response.send_message(content="✊ 1, 2, 3...", view=view)
    try:
        view.message = await interaction.original_response()
    except discord.HTTPException as e:
        print(f"Failed to keep the rps message for the timeout: {e}")
