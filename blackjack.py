"""Blackjack: a member plays one hand against the dealer and bets Bobux."""
import random

import discord

from economy import (
    CURRENCY_NAME, add_balance, debit_balance, format_coins, get_balance
)
from achievements import check_achievements, format_unlock

MIN_BET = 10
MAX_BET = 100_000
# A natural blackjack pays 3:2, so the payout is the bet plus half of it again.
BLACKJACK_MULTIPLIER = 1.5
VIEW_TIMEOUT_SECONDS = 120

SUITS = ("\u2660", "\u2665", "\u2666", "\u2663")
RANKS = ("A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K")
TEN_RANKS = ("10", "J", "Q", "K")


# ========== CARDS ==========
def _new_deck() -> list:
    return [(rank, suit) for suit in SUITS for rank in RANKS]


def card_text(card) -> str:
    rank, suit = card
    return f"`{rank}{suit}`"


def hand_text(hand: list, hide_second: bool = False) -> str:
    if hide_second:
        return f"{card_text(hand[0])} `?`"
    return " ".join(card_text(card) for card in hand)


def hand_value(hand: list) -> int:
    """Total of a hand. An ace counts as 11, or as 1 when 11 would bust."""
    total = 0
    aces = 0
    for rank, _ in hand:
        if rank == "A":
            aces += 1
            total += 11
        elif rank in TEN_RANKS:
            total += 10
        else:
            total += int(rank)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def is_blackjack(hand: list) -> bool:
    return len(hand) == 2 and hand_value(hand) == 21


# ========== VIEW ==========
class BlackjackView(discord.ui.View):
    """One hand of blackjack. Only the player who placed the bet can use it."""

    def __init__(self, author_id: int, guild_id: int, bet: int, deck: list,
                 player: list, dealer: list):
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self.author_id = author_id
        self.guild_id = guild_id
        self.bet = bet
        self.deck = deck
        self.player = player
        self.dealer = dealer
        self.outcome = None
        self.result_line = ""
        self.message = None

    def payout(self) -> int:
        if self.outcome == "blackjack":
            return self.bet + int(self.bet * BLACKJACK_MULTIPLIER)
        if self.outcome == "win":
            return self.bet * 2
        if self.outcome in ("push", "timeout"):
            return self.bet
        return 0

    def build_embed(self) -> discord.Embed:
        finished = self.outcome is not None
        if not finished:
            color = discord.Color.blurple()
        elif self.outcome == "lose":
            color = discord.Color.red()
        else:
            color = discord.Color.green()
        embed = discord.Embed(
            title=f"Blackjack  -  Bet {format_coins(self.bet)}",
            color=color,
        )
        embed.add_field(
            name=f"Your hand  -  {hand_value(self.player)}",
            value=hand_text(self.player),
            inline=False,
        )
        if finished:
            embed.add_field(
                name=f"Dealer  -  {hand_value(self.dealer)}",
                value=hand_text(self.dealer),
                inline=False,
            )
            embed.add_field(name="Result", value=self.result_line, inline=False)
            embed.set_footer(text="Hand closed. Run /play blackjack to play again.")
        else:
            embed.add_field(
                name="Dealer  -  ?",
                value=hand_text(self.dealer, hide_second=True),
                inline=False,
            )
            embed.set_footer(text="Hit for another card. Stand to keep your hand.")
        return embed

    def _disable(self):
        for item in self.children:
            item.disabled = True

    def settle(self, outcome: str) -> int:
        """Pay out the hand and mark the view as finished. Returns the payout."""
        self.outcome = outcome
        payout = self.payout()
        if payout > 0:
            reason = "blackjack_refund" if outcome in ("push", "timeout") else "blackjack_payout"
            add_balance(self.guild_id, self.author_id, payout, reason, self.author_id)
        balance = get_balance(self.author_id, self.guild_id)
        if outcome == "blackjack":
            text = f"\U0001F389 **Blackjack!** You win **{format_coins(payout - self.bet)}**."
        elif outcome == "win":
            text = f"\U0001F389 **You win!** Payout: **{format_coins(payout)}**."
        elif outcome == "push":
            text = "\U0001F91D **Push.** Your bet comes back."
        elif outcome == "timeout":
            text = f"**Time is up.** The hand closed and your bet of **{format_coins(payout)}** is back."
        else:
            text = f"\U0001F480 **Dealer wins.** You lost **{format_coins(self.bet)}**."
        self.result_line = f"{text}\nNew balance: **{format_coins(balance)}**"
        for achievement in check_achievements(self.author_id, self.guild_id):
            self.result_line += "\n" + format_unlock(achievement)
        self._disable()
        return payout

    async def finish(self, interaction: discord.Interaction, outcome: str):
        self.settle(outcome)
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def stand(self, interaction: discord.Interaction):
        while hand_value(self.dealer) < 17:
            self.dealer.append(self.deck.pop())
        player_value = hand_value(self.player)
        dealer_value = hand_value(self.dealer)
        if dealer_value > 21 or player_value > dealer_value:
            await self.finish(interaction, "win")
        elif player_value == dealer_value:
            await self.finish(interaction, "push")
        else:
            await self.finish(interaction, "lose")

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This hand belongs to another member. Run `/play blackjack` to start your own.",
            ephemeral=True,
        )
        return False

    async def on_timeout(self):
        self._disable()
        if self.outcome is not None:
            return
        # Nobody played the hand, so the bet goes back to the player.
        self.settle("timeout")
        if self.message is None:
            return
        try:
            await self.message.edit(embed=self.build_embed(), view=self)
        except discord.HTTPException as e:
            print(f"Failed to update the timed out blackjack message: {e}")

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary)
    async def hit(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.player.append(self.deck.pop())
        if hand_value(self.player) > 21:
            return await self.finish(interaction, "lose")
        if hand_value(self.player) == 21:
            return await self.stand(interaction)
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary)
    async def stand_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.stand(interaction)


# ========== COMMAND ==========
async def send_blackjack(interaction: discord.Interaction, bet: int):
    if bet < MIN_BET:
        return await interaction.response.send_message(
            f"The minimum bet is **{format_coins(MIN_BET)}**."
        )
    if bet > MAX_BET:
        return await interaction.response.send_message(
            f"The maximum bet is **{format_coins(MAX_BET)}**."
        )

    if not debit_balance(
        interaction.guild.id, interaction.user.id, bet, "blackjack_bet", interaction.user.id
    ):
        balance = get_balance(interaction.user.id, interaction.guild.id)
        return await interaction.response.send_message(
            f"You don't have enough {CURRENCY_NAME}. Your balance is **{format_coins(balance)}**."
        )

    deck = _new_deck()
    random.shuffle(deck)
    player = [deck.pop(), deck.pop()]
    dealer = [deck.pop(), deck.pop()]
    view = BlackjackView(
        interaction.user.id, interaction.guild.id, bet, deck, player, dealer
    )

    # A natural blackjack ends the hand before anyone presses a button.
    if is_blackjack(player):
        view.settle("push" if is_blackjack(dealer) else "blackjack")
    elif is_blackjack(dealer):
        view.settle("lose")

    await interaction.response.send_message(embed=view.build_embed(), view=view)
    try:
        view.message = await interaction.original_response()
    except discord.HTTPException as e:
        print(f"Failed to keep the blackjack message for the timeout: {e}")
