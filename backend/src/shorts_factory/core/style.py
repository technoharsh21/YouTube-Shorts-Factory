"""Validated Core presentation controls shared by the API and renderer."""

from typing import Literal

from pydantic import BaseModel, Field


class CoreStyle(BaseModel):
    voice: Literal["caleb", "original"] = "caleb"
    resolution: Literal["720x1280", "1080x1920"] = "720x1280"
    layout: Literal["centered_blur", "window_60", "full_bleed", "centered_black"] = "centered_blur"
    label_x: float = Field(default=50, ge=0, le=100)
    label_y: float = Field(default=60, ge=0, le=100)
    logo_enabled: bool = False
    logo_x: float = Field(default=5, ge=0, le=100)
    logo_y: float = Field(default=8, ge=0, le=100)
    logo_width: float = Field(default=14, ge=2, le=50)
    logo_opacity: float = Field(default=0.6, ge=0.05, le=1)
