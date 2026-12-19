# extensions/rtfm/linter/__init__.py

from __future__ import annotations

from typing import TYPE_CHECKING

from discord.ext import commands

from .utils import BanditConverter, Flake8Converter, LintCode, MypyConverter, PyLintConverter, PyrightConverter, RuffConverter

if TYPE_CHECKING:
    from core import Bot


class Linter(commands.Cog):
    """Bot gives you some linting tools. Like flake8, pylint, mypy, bandit, pyright."""

    help_category = "Developer"

    def __init__(self, bot: Bot) -> None:
        self.bot = bot

    @commands.group(
        name="lintcode",
        aliases=["lint"],
        invoke_without_command=True,
        extras={
            "examples": [
                "lintcode flake8 --code print(1)",
                "lintcode ruff --code print(1)",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    @commands.max_concurrency(1, commands.BucketType.user)
    async def lintcode(self, ctx: commands.Context[Bot]) -> None:
        """To lint your codes."""
        if ctx.invoked_subcommand is None:
            await ctx.send_help(ctx.command)

    @lintcode.command(
        name="flake8",
        aliases=["f8", "flake"],
        extras={"examples": ["lintcode flake8 --code print(1)"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def lintcode_flake8(
        self,
        ctx: commands.Context[Bot],
        *,
        flag: Flake8Converter = commands.parameter(description="The code or flags to lint with flake8."),  # noqa: B008
    ) -> None:
        """Lint code with flake8."""
        linter = LintCode(flag).configure_lint_type("flake8")
        await linter.lint(ctx)

    @commands.command(
        name="flake8",
        aliases=["f8", "flake"],
        extras={"examples": ["flake8 print(1)"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def lintcode_flake8_shortcut(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to lint with flake8."),
    ) -> None:
        """Shortcut for `lintcode flake8` with no flags, just the code."""
        linter = LintCode(code).configure_lint_type("flake8")
        await linter.lint_with_flake8(ctx)

    @lintcode.command(
        name="pylint",
        aliases=["pyl"],
        extras={"examples": ["lintcode pylint --code print(1)"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def lintcode_pylint(
        self,
        ctx: commands.Context[Bot],
        *,
        flag: PyLintConverter = commands.parameter(description="The code or flags to lint with pylint."),  # noqa: B008
    ) -> None:
        """Lint code with pylint."""
        linter = LintCode(flag).configure_lint_type("pylint")
        await linter.lint(ctx)

    @commands.command(name="pylint", aliases=["pyl"], extras={"examples": ["pylint print(1)"]})
    @commands.max_concurrency(1, commands.BucketType.user)
    async def lintcode_pylint_shortcut(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to lint with pylint."),
    ) -> None:
        """Shortcut for `lintcode pylint` with no flags, just the code."""
        linter = LintCode(code).configure_lint_type("pylint")
        await linter.lint_with_pylint(ctx)

    @lintcode.command(
        name="mypy",
        aliases=["mp"],
        extras={"examples": ["lintcode mypy --code x=1"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def lintcode_mypy(
        self,
        ctx: commands.Context[Bot],
        *,
        flag: MypyConverter = commands.parameter(description="The code or flags to lint with mypy."),  # noqa: B008
    ) -> None:
        """Lint code with mypy."""
        linter = LintCode(flag).configure_lint_type("mypy")
        await linter.lint(ctx)

    @lintcode.command(
        name="bandit",
        aliases=["bd"],
        extras={"examples": ["lintcode bandit --code print(1)"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def lintcode_bandit(
        self,
        ctx: commands.Context[Bot],
        *,
        flag: BanditConverter = commands.parameter(description="The code or flags to lint with bandit."),  # noqa: B008
    ) -> None:
        """Lint code with bandit."""
        linter = LintCode(flag).configure_lint_type("bandit")
        await linter.lint(ctx)

    @commands.command(name="bandit", aliases=["bd"], extras={"examples": ["bandit print(1)"]})
    @commands.max_concurrency(1, commands.BucketType.user)
    async def lintcode_bandit_shortcut(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to lint with bandit."),
    ) -> None:
        """Shortcut for `lintcode bandit` with no flags, just the code."""
        linter = LintCode(code).configure_lint_type("bandit")
        await linter.lint_with_bandit(ctx)

    @lintcode.command(
        name="black",
        aliases=["fmt"],
        extras={"examples": ["lintcode black x=1"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def black(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to format with black."),
    ) -> None:
        """Format code with black."""
        linter = LintCode(code)
        await linter.run_black(ctx)

    @lintcode.command(
        name="black_isort",
        aliases=["fmt_isort"],
        extras={"examples": ["lintcode black_isort import sys"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def black_isort(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to format with black and isort."),
    ) -> None:
        """Format code with black and isort."""
        linter = LintCode(code)
        await linter.run_isort_with_black(ctx)

    @lintcode.command(
        name="isort",
        aliases=["is"],
        extras={"examples": ["lintcode isort import sys"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def isort(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to format with isort."),
    ) -> None:
        """Format code with isort."""
        linter = LintCode(code)
        await linter.run_isort(ctx)

    @lintcode.command(name="yapf", aliases=["yf"], extras={"examples": ["lintcode yapf x=1"]})
    @commands.max_concurrency(1, commands.BucketType.user)
    async def yapf(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to format with yapf."),
    ) -> None:
        """Format code with yapf."""
        linter = LintCode(code)
        await linter.run_yapf(ctx)

    @lintcode.command(
        name="autopep8",
        aliases=["ap8"],
        extras={"examples": ["lintcode autopep8 x=1"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def autopep8(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to format with autopep8."),
    ) -> None:
        """Format code with autopep8."""
        linter = LintCode(code)
        await linter.run_autopep8(ctx)

    @lintcode.command(
        name="pyright",
        aliases=["pyr"],
        extras={"examples": ["lintcode pyright x = 1"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def pyright(
        self,
        ctx: commands.Context[Bot],
        *,
        code: PyrightConverter = commands.parameter(description="The code or flags to lint with pyright."),  # noqa: B008
    ) -> None:
        """Lint code with pyright."""
        linter = LintCode(code).configure_lint_type("pyright")
        await linter.lint(ctx)

    @commands.command(name="pyright", aliases=["pyr"], extras={"examples": ["pyright x = 1"]})
    @commands.max_concurrency(1, commands.BucketType.user)
    async def pyright_shortcut(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to lint with pyright."),
    ) -> None:
        """Shortcut for `lintcode pyright` with no flags, just the code."""
        linter = LintCode(code).configure_lint_type("pyright")
        await linter.lint_with_pyright(ctx)

    @lintcode.command(
        name="ruff",
        aliases=["rf"],
        extras={"examples": ["lintcode ruff --code print(1)"]},
    )
    @commands.max_concurrency(1, commands.BucketType.user)
    async def ruff(
        self,
        ctx: commands.Context[Bot],
        *,
        flag: RuffConverter = commands.parameter(description="The code or flags to lint with ruff."),  # noqa: B008
    ) -> None:
        """Lint code with ruff."""
        linter = LintCode(flag).configure_lint_type("ruff")
        await linter.lint(ctx)

    @commands.command(name="ruff", aliases=["rf"], extras={"examples": ["ruff print(1)"]})
    @commands.max_concurrency(1, commands.BucketType.user)
    async def ruff_shortcut(
        self,
        ctx: commands.Context[Bot],
        *,
        code: str = commands.parameter(description="The code to lint with ruff."),
    ) -> None:
        """Shortcut for `lintcode ruff` with no flags, just the code."""
        linter = LintCode(code).configure_lint_type("ruff")
        await linter.lint_with_ruff(ctx)


async def setup(bot: Bot) -> None:
    await bot.add_cog(Linter(bot))
