"""Render with the local Diffusers pipeline; all model files must already be on disk."""

from __future__ import annotations

import threading
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from openjarvis.core.paths import get_config_dir

_render_lock = threading.Lock()


@lru_cache(maxsize=1)
def _load_pipeline(model_dir: str):
    import torch
    from diffusers import StableDiffusionPipeline

    gpu = torch.cuda.is_available()
    pipeline = StableDiffusionPipeline.from_pretrained(
        model_dir,
        local_files_only=True,
        use_safetensors=True,
        variant="fp16",
        torch_dtype=torch.float16 if gpu else torch.float32,
    )
    return pipeline.to("cuda" if gpu else "cpu")


def generate_image(prompt, size, model_dir, *, output_path=None, output_dir=""):
    if not model_dir or not (Path(model_dir) / "model_index.json").is_file():
        raise ValueError(
            "Configure tools.media.image_model_path with an installed model."
        )
    target = (
        Path(output_path)
        if output_path
        else Path(output_dir or get_config_dir() / "generated") / f"{uuid4().hex}.png"
    )
    if target.suffix.lower() != ".png":
        raise ValueError("Use a .png output path.")
    w, h = (int(v) for v in size.split("x"))
    with _render_lock:
        pipeline = _load_pipeline(model_dir)
        result = pipeline(
            str(prompt),
            width=min(w, 512),
            height=min(h, 512),
            num_inference_steps=18,
            guidance_scale=7.5,
        )
    if (
        getattr(result, "nsfw_content_detected", None)
        and result.nsfw_content_detected[0]
    ):
        raise ValueError("The model's safety checker filtered this image.")
    image = result.images[0]
    if image.size != (w, h):
        from PIL import Image

        image = image.resize((w, h), Image.Resampling.LANCZOS)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.parent / f".{uuid4().hex}.png"
    try:
        image.save(temp, format="PNG")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    return target.resolve()
