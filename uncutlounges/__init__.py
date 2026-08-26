"""Uncut Private Lounges — temporary private voice channels with a button control panel."""

from .uncutlounges import UncutLounges

__all__ = ("UncutLounges",)
__version__ = "1.0.0"


async def setup(bot):
    await bot.add_cog(UncutLounges(bot))
