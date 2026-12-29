"""Typed styles shared by interactive tools and FigureSpec."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from ..utils.runtime import StrictModel
from .palettes import palette_catalog

Color = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]
Text = Annotated[str, Field(min_length=1, max_length=140, pattern=r"^[^\r\n\x00]+$")]
Number = Annotated[float, Field(allow_inf_nan=False)]


class AxisStyle(StrictModel):
    title: Text | None = None
    unit: Text | None = None
    scale: Literal["linear", "log10"] | None = None
    limits: tuple[Number, Number] | None = None
    step: Number | None = Field(default=None, gt=0)
    include_zero: bool = False
    ticks: int = Field(default=6, ge=3, le=12)
    padding: Number = Field(default=0.05, ge=0, le=0.5)

    @model_validator(mode="after")
    def check_axis(self):
        if self.limits and self.limits[0] >= self.limits[1]:
            raise ValueError("axis limits must increase")
        if self.scale == "log10" and (self.include_zero or (self.limits and self.limits[0] <= 0)):
            raise ValueError("log10 requires positive limits and excludes zero")
        return self


class GraphStyle(StrictModel):
    theme: Literal["paper", "slides", "compact"] = "paper"
    palette: str | list[Color] = "colorblind_safe"
    x: AxisStyle = Field(default_factory=AxisStyle)
    y: AxisStyle = Field(default_factory=AxisStyle)
    legend: Literal[
        "auto", "hide", "keep", "top_left", "top_right", "bottom_left", "bottom_right"
    ] = "auto"
    series_labels: list[Text] | None = None
    line_width: Number | None = Field(default=None, ge=0.2, le=10)
    marker_size: Number | None = Field(default=None, ge=1, le=40)
    tick_size: Number | None = Field(default=None, ge=6, le=60)
    title_size: Number | None = Field(default=None, ge=6, le=72)
    legend_size: Number | None = Field(default=None, ge=6, le=60)
    font: str = Field(default="Arial", pattern=r"^[\w -]{1,60}$")
    frame: bool = False
    preserve_series: bool = False
    # Recompute axes and legend from the data of an existing layer on request.
    auto_layout: bool = False

    @model_validator(mode="after")
    def check_style(self):
        if (
            not self.palette
            or isinstance(self.palette, str)
            and self.palette not in palette_catalog()
        ):
            raise ValueError("Use a catalog palette or a nonempty array of #RRGGBB colors")
        if self.series_labels is not None and self.legend in ("keep", "hide"):
            raise ValueError("series_labels requires a visible, generated legend")
        return self

    def colors(self, count: int | None = None) -> list[str]:
        if isinstance(self.palette, list):
            return self.palette
        colors = palette_catalog()[self.palette]["colors"]
        if count and count > 1 and self.palette.startswith(("sequential_", "diverging_")):
            # Sample the entire scale, including both endpoints for small groups.
            output = []
            for i in range(count):
                position = i * (len(colors) - 1) / (count - 1)
                left = int(position)
                frac = position - left
                a, b = colors[left], colors[min(left + 1, len(colors) - 1)]
                rgb = [
                    round(int(a[k : k + 2], 16) * (1 - frac) + int(b[k : k + 2], 16) * frac)
                    for k in (1, 3, 5)
                ]
                output.append("#" + "".join(f"{c:02X}" for c in rgb))
            return output
        return colors

    def check_count(self, count: int) -> None:
        if count < 1 or self.series_labels is not None and len(self.series_labels) != count:
            raise ValueError("Provide one series label per Y column")

    def sizes(self) -> tuple[float, ...]:
        defaults = {
            "paper": (22, 27, 20, 1.8, 7),
            "slides": (26, 32, 23, 2.6, 9),
            "compact": (19, 23, 17, 1.5, 6),
        }
        fields = (
            self.tick_size,
            self.title_size,
            self.legend_size,
            self.line_width,
            self.marker_size,
        )
        return tuple(
            value or base for value, base in zip(fields, defaults[self.theme], strict=True)
        )
