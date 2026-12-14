"""Generate images using a configured local diffusion model or OpenAI."""

from __future__ import annotations

import os
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

_VALID_SIZES = {"256x256", "512x512", "1024x1024"}


@ToolRegistry.register("image_generate")
class ImageGenerateTool(BaseTool):
    """Generate images from text descriptions via OpenAI DALL-E."""

    tool_id = "image_generate"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        from pathlib import Path

        from openjarvis.core.config import load_config

        model_dir = load_config().tools.media.image_model_path
        installed = bool(model_dir and (Path(model_dir) / "model_index.json").is_file())
        return ToolSpec(
            name="image_generate",
            description=(
                "Generate an image from a text description. Returns the image URL."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "Text description of the image to generate.",
                    },
                    "size": {
                        "type": "string",
                        "description": (
                            "Image size: '256x256', '512x512', or '1024x1024'."
                            " Default '1024x1024'."
                        ),
                    },
                    "output_path": {
                        "type": "string",
                        "description": "Optional file path to save the image to.",
                    },
                    "provider": {
                        "type": "string",
                        "description": "Image provider: 'local' or 'openai'. Defaults to the configured backend.",
                    },
                },
                "required": ["prompt"],
            },
            category="media",
            timeout_seconds=240.0 if installed else 30.0,
            required_capabilities=["network:fetch"],
            metadata={"fallback": "local" if installed else None},
        )

    def execute(self, **params: Any) -> ToolResult:
        prompt = params.get("prompt", "")
        if not prompt:
            return ToolResult(
                tool_name="image_generate",
                content="No prompt provided.",
                success=False,
            )

        size = params.get("size", "1024x1024")
        if size not in _VALID_SIZES:
            return ToolResult(
                tool_name="image_generate",
                content=(
                    f"Invalid size '{size}'."
                    f" Must be one of: {', '.join(sorted(_VALID_SIZES))}."
                ),
                success=False,
            )

        from openjarvis.core.config import load_config

        media = load_config().tools.media
        provider = params.get("provider", "local" if media.image_model_path else "openai")
        output_path = params.get("output_path")

        if provider == "local":
            from openjarvis.tools.local_image import generate_image

            try:
                saved = generate_image(prompt, size, media.image_model_path,
                                       output_path=output_path, output_dir=media.image_output_dir)
            except Exception as exc:
                return ToolResult(tool_name=self.tool_id, content=f"Local image generation failed: {exc}", success=False)
            return ToolResult(tool_name=self.tool_id, content=str(saved), success=True,
                              metadata={"provider": "local", "path": str(saved)})

        if provider != "openai":
            return ToolResult(
                tool_name="image_generate",
                content=(
                    f"Unsupported provider '{provider}'. Use 'local' or 'openai'."
                ),
                success=False,
            )

        try:
            import openai
        except ImportError:
            return ToolResult(
                tool_name="image_generate",
                content=(
                    "openai package not installed. Install with: pip install openai"
                ),
                success=False,
            )

        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            return ToolResult(
                tool_name="image_generate",
                content="No API key configured. Set OPENAI_API_KEY.",
                success=False,
            )

        try:
            client = openai.OpenAI()
            response = client.images.generate(
                model="dall-e-3",
                prompt=prompt,
                size=size,
                n=1,
            )
            url = response.data[0].url
        except Exception as exc:
            return ToolResult(
                tool_name="image_generate",
                content=f"Image generation error: {exc}",
                success=False,
            )

        # Optionally save to file
        if output_path:
            try:
                import httpx

                resp = httpx.get(url, follow_redirects=True, timeout=60.0)
                resp.raise_for_status()
                from pathlib import Path

                Path(output_path).write_bytes(resp.content)
            except Exception as exc:
                return ToolResult(
                    tool_name="image_generate",
                    content=(f"Image generated but failed to save: {exc}. URL: {url}"),
                    success=False,
                    metadata={"url": url, "size": size, "provider": provider},
                )

        return ToolResult(
            tool_name="image_generate",
            content=url,
            success=True,
            metadata={"url": url, "size": size, "provider": provider},
        )


__all__ = ["ImageGenerateTool"]
