"""/help: one short page per command group, built from the live command tree.

Nothing is typed by hand per command, so the help can never go out of date.
"""
import discord
from discord import app_commands

COLOR = discord.Color.blurple()
CHAT_TIP = ("💬 **Chat with me:** mention me or reply to my message. "
            "I can also look at pictures.")


def _visible(interaction: discord.Interaction):
    """Top-level commands this member is allowed to see."""
    staff = getattr(interaction.user, "guild_permissions", None)
    is_staff = bool(staff and staff.manage_messages)
    return [c for c in interaction.client.tree.get_commands(type=discord.AppCommandType.chat_input)
            if is_staff or not c.default_permissions]


def _line(command: app_commands.Command) -> str:
    args = " ".join(f"<{p.display_name}>" if p.required else f"[{p.display_name}]"
                    for p in command.parameters)
    name = f"/{command.qualified_name} {args}".strip()
    return f"`{name}`\n{command.description}"


class HelpMenu(discord.ui.Select):
    def __init__(self, groups, singles):
        self.pages = {"home": self._home(groups, singles)}
        options = [discord.SelectOption(label="Overview", value="home", emoji="🏠")]
        if singles:
            self.pages["general"] = self._page("General", singles)
            options.append(discord.SelectOption(label="General", value="general", emoji="⭐"))
        for group in groups[:23]:  # a dropdown holds 25 options
            self.pages[group.name] = self._page(f"/{group.name}", group.commands)
            options.append(discord.SelectOption(
                label=f"/{group.name}", value=group.name,
                description=group.description[:100],
                emoji="🛡️" if group.default_permissions else "📁"))
        super().__init__(placeholder="Choose a category...", options=options)

    @staticmethod
    def _page(title, commands_):
        return discord.Embed(title=title, color=COLOR,
                             description="\n\n".join(_line(c) for c in commands_)[:4096])

    @staticmethod
    def _home(groups, singles):
        embed = discord.Embed(title="RaDS Help", color=COLOR,
                              description=f"Pick a category below.\n\n{CHAT_TIP}")
        for label, staff in (("Members", False), ("Staff", True)):
            names = [f"`/{g.name}` {g.description}" for g in groups
                     if bool(g.default_permissions) == staff]
            if not staff:
                names = [f"`/{c.name}` {c.description}" for c in singles
                         if not c.default_permissions] + names
            elif any(c.default_permissions for c in singles):
                names = [f"`/{c.name}` {c.description}" for c in singles
                         if c.default_permissions] + names
            if names:
                value = "\n".join(names)
                if len(value) > 1024:
                    value = value[:1021] + "..."
                embed.add_field(name=label, value=value, inline=False)
        return embed

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=self.pages[self.values[0]], view=self.view)


class HelpView(discord.ui.View):
    def __init__(self, menu: HelpMenu):
        super().__init__(timeout=600)
        self.add_item(menu)


async def send_help(interaction: discord.Interaction):
    commands_ = _visible(interaction)
    groups = [c for c in commands_ if isinstance(c, app_commands.Group)]
    singles = [c for c in commands_ if not isinstance(c, app_commands.Group)]
    menu = HelpMenu(groups, singles)
    # Ephemeral, so only the person who ran /help can use the menu.
    await interaction.response.send_message(embed=menu.pages["home"], view=HelpView(menu), ephemeral=True)
