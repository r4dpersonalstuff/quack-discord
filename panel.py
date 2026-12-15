"""Shared base for the private setup panels in main.py."""
import discord

PANEL_TIMEOUT = 600


class OwnerPanelView(discord.ui.View):
    """A private panel: one owner, a fixed timeout and one Close button."""

    panel_title = "Panel"

    def __init__(self, author_id: int, close_row: int = 0, timeout: float = PANEL_TIMEOUT):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        close = discord.ui.Button(
            label="Close", style=discord.ButtonStyle.danger, row=close_row
        )
        close.callback = self.close_panel
        self.add_item(close)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This panel belongs to another user.", ephemeral=True
        )
        return False

    def closed_embed(self) -> discord.Embed:
        embed = discord.Embed(title=self.panel_title, color=discord.Color.red())
        embed.description = "Panel closed."
        return embed

    async def close_panel(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=self.closed_embed(), view=None)
