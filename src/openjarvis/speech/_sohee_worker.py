"""Private stdin/stdout PCM worker run by the separate CUDA environment."""

import gc
import json
import os
import sys
import threading

_STYLE = (
    "Speak Korean in a warm, friendly and calm conversational tone. "
    "Use a natural everyday pace with short pauses and gentle intonation."
)


def main():
    # Keep progress output from model libraries out of the binary response.
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    import numpy as np
    import torch
    from faster_qwen3_tts import FasterQwen3TTS

    torch.set_num_threads(4)
    model = None
    for line in sys.stdin.buffer:
        text = json.loads(line)
        # null drops the weights. An empty string only warms the next reply.
        # Neither control message writes anything to the response pipe.
        if text is None:
            model = None
            gc.collect()
            torch.cuda.empty_cache()
            continue
        # Limit a stalled decoder to this worker. The next call can start afresh.
        timeout = threading.Timer(120, os._exit, args=(2,))
        timeout.daemon = True
        timeout.start()
        try:
            if model is None:
                model = FasterQwen3TTS.from_pretrained(
                    os.environ["OPENJARVIS_SOHEE_MODEL"], device="cuda", dtype=torch.bfloat16,
                    attn_implementation="sdpa", cache_dir=os.environ["HF_HUB_CACHE"],
                    local_files_only=True,
                )
                model.warmup()
            if not text:
                continue
            torch.manual_seed(42)
            audio, rate = model.generate_custom_voice(
                text=text, speaker="Sohee", language="Korean", instruct=_STYLE,
                temperature=0.65, top_k=30, repetition_penalty=1.06,
                max_new_tokens=min(900, max(90, len(text) * 7 + 40)),
            )
            samples = np.asarray(audio[0], dtype=np.float32).reshape(-1)
            if rate != 24000 or not np.isfinite(samples).all():
                raise RuntimeError("Invalid Sohee output")
            voiced = np.flatnonzero(np.abs(samples) > 0.004)
            if not len(voiced):
                raise RuntimeError("Empty Sohee output")
            # Keep quiet consonants and breaths, trimming only excess edge pauses.
            samples = samples[max(0, voiced[0] - 2400):voiced[-1] + 3360]
            data = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
            output.write(f"PCM {len(data)}\n".encode("ascii"))
            output.write(data)
            output.flush()
        finally:
            timeout.cancel()


if __name__ == "__main__":
    main()
