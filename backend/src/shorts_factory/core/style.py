"""Validated Core presentation controls shared by the API and renderer."""

from typing import Literal

from pydantic import BaseModel, Field


class CoreStyle(BaseModel):
    voice: Literal["original", "dub", "caleb"] = "original"
    output_language: str = Field(default="hi", min_length=2, max_length=10)
    tts_voice: str = Field(default="", max_length=200)
    resolution: Literal["720x1280", "1080x1920"] = "1080x1920"
    layout: Literal["centered_blur", "window_60", "full_bleed", "centered_black"] = "centered_black"
    label_x: float = Field(default=50, ge=0, le=100)
    label_y: float = Field(default=60, ge=0, le=100)
    label_size: int = Field(default=32, ge=16, le=96)
    title_enabled: bool = False
    title_text: str = Field(default="", max_length=100)
    title_x: float = Field(default=50, ge=0, le=100)
    title_y: float = Field(default=18, ge=0, le=100)
    title_size: int = Field(default=36, ge=16, le=96)
    logo_enabled: bool = False
    logo_x: float = Field(default=5, ge=0, le=100)
    logo_y: float = Field(default=8, ge=0, le=100)
    logo_width: float = Field(default=14, ge=2, le=50)
    logo_opacity: float = Field(default=0.6, ge=0.05, le=1)
    bgm_track: str = Field(default="none", max_length=200)
    bgm_volume: float = Field(default=0.12, ge=0.0, le=1.0)
    ai_label: bool = False
