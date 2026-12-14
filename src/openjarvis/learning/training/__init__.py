"""Training data extraction and fine-tuning pipelines for trace-driven learning."""

from openjarvis.learning.training.data import TrainingDataMiner


def __getattr__(name):
    # Routing and data mining do not require the fine-tuning stack.
    if name not in {"HAS_TORCH", "LoRATrainer", "LoRATrainingConfig"}:
        raise AttributeError(name)
    from openjarvis.learning.training import lora

    value = getattr(lora, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))

__all__ = [
    "HAS_TORCH",
    "LoRATrainer",
    "LoRATrainingConfig",
    "TrainingDataMiner",
]
